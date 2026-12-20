# OrpycaMCP — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
# Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
# Contacto: aurigadl@gmail.com
#
# Software libre: este archivo se distribuye bajo la Licencia Pública General
# Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
# conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
# SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.

"""Tests del PINAR (RF-ADM-08, E14). Mockean get_tenant_conn (sin BD real).

Los invariantes de motor (índice único de un plan en ejecución, trigger append-only
de pinar_seguimiento, CHECK de impacto/avance) se validan contra Postgres REAL en la
migración 007 y no pueden probarse con mocks; aquí se cubren el ruteo, la máquina de
estados / editabilidad, la extracción del actor y el mapeo excepción→HTTP.
"""

import uuid
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from datetime import UTC, date, datetime
from unittest.mock import AsyncMock, MagicMock, patch

import asyncpg
import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from orpycamcp_common.database import get_tenant_conn

from tests.tenant.app import app

# El actor imputable llega en X-User-Id; los actos de ciclo de vida lo exigen.
_HDRS = {"X-User-Id": str(uuid.uuid4()), "X-Tenant-Slug": "demo"}


def _plan_row(*, estado: str = "borrador", version: int = 1, plan_id: uuid.UUID | None = None) -> dict:
    now = datetime.now(tz=UTC)
    return {
        "id": plan_id or uuid.uuid4(),
        "version": version,
        "vigencia_desde": None,
        "vigencia_hasta": None,
        "vision": "Modernizar la gestión documental",
        "acto_administrativo": None,
        "estado": estado,
        "aprobado_por": None,
        "aprobado_at": None,
        "created_at": now,
    }


@asynccontextmanager
async def _noop_tx() -> AsyncGenerator[None, None]:
    yield


@pytest_asyncio.fixture(scope="function")
async def client_conn() -> AsyncGenerator[tuple[AsyncClient, AsyncMock], None]:
    conn = AsyncMock()
    conn.fetch.return_value = []
    conn.fetchrow.return_value = None
    # TODO el PINAR —escrituras y lecturas (2026-08-28)— exige USUA_PERM_ADMIN
    # (tenant/core/authz.py, gate en el propio APIRouter),
    # gate resuelto vía conn.fetchval — truthy por defecto (permiso concedido) para
    # no romper las aserciones de negocio de los tests existentes; los tests que SÍ
    # ejercen fetchval con fines de negocio (p. ej. max_version) lo sobreescriben.
    conn.fetchval.return_value = True
    conn.execute.return_value = None
    # `async with conn.transaction()` debe ser un CM async REENTRANTE (lección E21).
    conn.transaction = MagicMock(side_effect=lambda *a, **k: _noop_tx())

    async def override() -> AsyncGenerator[AsyncMock, None]:
        yield conn

    app.dependency_overrides[get_tenant_conn] = override
    # La cadena hash de audit_log (E08) se prueba en orpycamcp_common; aquí basta
    # verificar QUE se llama al asiento inmutable, sin ejercer el hash real.
    with patch(
        "tenant.services.pinar_service.audit.append", new=AsyncMock(return_value="h")
    ) as audit_append:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
            ac.pinar_audit = audit_append  # type: ignore[attr-defined]
            yield ac, conn
    app.dependency_overrides.clear()


# ── Ejes ──────────────────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_list_ejes(client_conn: tuple[AsyncClient, AsyncMock]) -> None:
    client, conn = client_conn
    conn.fetch.return_value = [
        {"code": 1, "nombre": "Administración de archivos"},
        {"code": 3, "nombre": "Preservación de la información"},
    ]
    resp = await client.get("/api/v1/pinar/ejes", headers=_HDRS)
    assert resp.status_code == 200
    assert {e["code"] for e in resp.json()} == {1, 3}


# ── Plan: creación y versionado ───────────────────────────────────────────────


@pytest.mark.asyncio
async def test_create_plan_bumps_version_and_audits(
    client_conn: tuple[AsyncClient, AsyncMock],
) -> None:
    client, conn = client_conn
    conn.fetchval.return_value = 4  # max_version existente
    conn.fetchrow.return_value = _plan_row(version=5)
    resp = await client.post(
        "/api/v1/pinar/planes",
        json={"vision": "Modernizar"},
        headers=_HDRS,
    )
    assert resp.status_code == 201
    assert resp.json()["version"] == 5
    assert resp.json()["estado"] == "borrador"
    # se emitió el asiento en la audit_log INMUTABLE (E08), no en admin_audit
    client.pinar_audit.assert_awaited()
    assert client.pinar_audit.await_args.kwargs["action"] == "pinar.plan_creado"


@pytest.mark.asyncio
async def test_create_plan_without_identity_is_forbidden(
    client_conn: tuple[AsyncClient, AsyncMock],
) -> None:
    """Sin X-User-Id el gate RBAC (USUA_PERM_ADMIN) rechaza con 403 ANTES de
    llegar al router — `_require_actor` (400 actor_requerido, defensa en
    profundidad para el acto imputable) queda así estructuralmente inalcanzable
    por esta vía: no hay forma de demostrar el permiso sin X-User-Id, así que
    la ausencia de actor nunca llega a la capa de negocio."""
    client, conn = client_conn
    conn.fetchrow.return_value = _plan_row()
    resp = await client.post("/api/v1/pinar/planes", json={"vision": "x"})
    assert resp.status_code == 403
    assert resp.json()["detail"]["error"] == "forbidden"


@pytest.mark.asyncio
async def test_create_plan_forbidden_without_permission(
    client_conn: tuple[AsyncClient, AsyncMock],
) -> None:
    """403 con identidad presente pero sin USUA_PERM_ADMIN (gate denegado)."""
    client, conn = client_conn
    conn.fetchval.return_value = False  # permiso denegado
    conn.fetchrow.return_value = _plan_row()
    resp = await client.post("/api/v1/pinar/planes", json={"vision": "x"}, headers=_HDRS)
    assert resp.status_code == 403
    assert resp.json()["detail"]["error"] == "forbidden"


@pytest.mark.asyncio
async def test_get_plan_not_found(client_conn: tuple[AsyncClient, AsyncMock]) -> None:
    client, conn = client_conn
    conn.fetchrow.return_value = None
    resp = await client.get(f"/api/v1/pinar/planes/{uuid.uuid4()}", headers=_HDRS)
    assert resp.status_code == 404
    assert resp.json()["detail"]["error"] == "not_found"


# ── Plan: máquina de estados ──────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_update_plan_only_in_borrador(client_conn: tuple[AsyncClient, AsyncMock]) -> None:
    client, conn = client_conn
    conn.fetchrow.return_value = _plan_row(estado="aprobado")
    resp = await client.patch(
        f"/api/v1/pinar/planes/{uuid.uuid4()}", json={"vision": "x"}, headers=_HDRS
    )
    assert resp.status_code == 409
    assert resp.json()["detail"]["error"] == "plan_no_borrador"


@pytest.mark.asyncio
async def test_aprobar_requires_acto(client_conn: tuple[AsyncClient, AsyncMock]) -> None:
    client, _ = client_conn
    # acto_administrativo vacío → 422 del schema (con permiso concedido, para
    # llegar hasta la validación de negocio en vez de quedarse en el gate).
    resp = await client.post(
        f"/api/v1/pinar/planes/{uuid.uuid4()}/aprobar",
        json={"acto_administrativo": ""},
        headers=_HDRS,
    )
    assert resp.status_code == 422


@pytest.mark.asyncio
async def test_aprobar_ok(client_conn: tuple[AsyncClient, AsyncMock]) -> None:
    client, conn = client_conn
    pid = uuid.uuid4()
    # get_plan (existe borrador) → set_estado (devuelve aprobado)
    conn.fetchrow.side_effect = [
        _plan_row(estado="borrador", plan_id=pid),
        _plan_row(estado="aprobado", plan_id=pid),
    ]
    resp = await client.post(
        f"/api/v1/pinar/planes/{pid}/aprobar",
        json={"acto_administrativo": "Resolución 123 de 2026"},
        headers=_HDRS,
    )
    assert resp.status_code == 200
    assert resp.json()["estado"] == "aprobado"
    assert client.pinar_audit.await_args.kwargs["action"] == "pinar.plan_aprobado"


@pytest.mark.asyncio
async def test_aprobar_no_borrador_conflict(client_conn: tuple[AsyncClient, AsyncMock]) -> None:
    client, conn = client_conn
    pid = uuid.uuid4()
    # get_plan (existe) → set_estado devuelve None (no estaba en borrador)
    conn.fetchrow.side_effect = [_plan_row(estado="aprobado", plan_id=pid), None]
    resp = await client.post(
        f"/api/v1/pinar/planes/{pid}/aprobar",
        json={"acto_administrativo": "Resolución 123"},
        headers=_HDRS,
    )
    assert resp.status_code == 409
    assert resp.json()["detail"]["error"] == "transicion_invalida"


@pytest.mark.asyncio
async def test_ejecutar_unico_en_ejecucion(client_conn: tuple[AsyncClient, AsyncMock]) -> None:
    """Invariante 1: si el índice único rechaza el 2o en_ejecucion → 409 traducido."""
    client, conn = client_conn
    pid = uuid.uuid4()
    # get_plan usa fetchrow; set_estado también → el 2o fetchrow (set_estado) lanza
    # la violación de unicidad del índice parcial (ya hay un plan en_ejecucion).
    conn.fetchrow.side_effect = [
        _plan_row(estado="aprobado", plan_id=pid),
        asyncpg.UniqueViolationError("dup en_ejecucion"),
    ]
    resp = await client.post(f"/api/v1/pinar/planes/{pid}/ejecutar", headers=_HDRS)
    assert resp.status_code == 409
    assert resp.json()["detail"]["error"] == "plan_en_ejecucion_existe"


# ── Editabilidad estructural por estado ───────────────────────────────────────


@pytest.mark.asyncio
async def test_create_aspecto_blocked_when_en_ejecucion(
    client_conn: tuple[AsyncClient, AsyncMock],
) -> None:
    client, conn = client_conn
    conn.fetchrow.return_value = _plan_row(estado="en_ejecucion")
    resp = await client.post(
        f"/api/v1/pinar/planes/{uuid.uuid4()}/aspectos",
        json={"descripcion": "Sin política de preservación"},
        headers=_HDRS,
    )
    assert resp.status_code == 409
    assert resp.json()["detail"]["error"] == "plan_no_editable"


@pytest.mark.asyncio
async def test_create_aspecto_blocked_when_aprobado(
    client_conn: tuple[AsyncClient, AsyncMock],
) -> None:
    """#10: tras aprobar por acto administrativo, el contenido se CONGELA — no se
    editan aspectos/objetivos/proyectos (correspondencia acto↔contenido)."""
    client, conn = client_conn
    conn.fetchrow.return_value = _plan_row(estado="aprobado")
    resp = await client.post(
        f"/api/v1/pinar/planes/{uuid.uuid4()}/aspectos",
        json={"descripcion": "tardío"},
        headers=_HDRS,
    )
    assert resp.status_code == 409
    assert resp.json()["detail"]["error"] == "plan_no_editable"


@pytest.mark.asyncio
async def test_create_aspecto_ok_in_borrador(client_conn: tuple[AsyncClient, AsyncMock]) -> None:
    client, conn = client_conn
    pid = uuid.uuid4()
    aid = uuid.uuid4()
    conn.fetchrow.side_effect = [
        _plan_row(estado="borrador", plan_id=pid),  # _plan_or_404
        {"id": aid, "plan_id": pid, "descripcion": "x", "riesgo": None, "orden": 0},  # insert
    ]
    resp = await client.post(
        f"/api/v1/pinar/planes/{pid}/aspectos", json={"descripcion": "x"}, headers=_HDRS
    )
    assert resp.status_code == 201
    assert resp.json()["id"] == str(aid)


# ── Seguimiento: trackable solo en aprobado/en_ejecucion ──────────────────────


@pytest.mark.asyncio
async def test_seguimiento_blocked_in_borrador(client_conn: tuple[AsyncClient, AsyncMock]) -> None:
    client, conn = client_conn
    pid = uuid.uuid4()
    prid = uuid.uuid4()
    proy = {
        "id": prid, "plan_id": pid, "objetivo_id": None, "nombre": "p", "meta": None,
        "indicador": None, "responsable": None, "recurso": None, "fecha_inicio": None,
        "fecha_fin": None, "estado": "planeado", "avance_pct": 0,
    }
    # get_proyecto → get_plan(borrador)
    conn.fetchrow.side_effect = [proy, _plan_row(estado="borrador", plan_id=pid)]
    resp = await client.post(
        f"/api/v1/pinar/proyectos/{prid}/seguimiento",
        json={"fecha": "2026-07-21", "avance_pct": 30},
        headers=_HDRS,
    )
    assert resp.status_code == 409
    assert resp.json()["detail"]["error"] == "plan_no_seguible"


@pytest.mark.asyncio
async def test_seguimiento_ok_and_projects_avance(
    client_conn: tuple[AsyncClient, AsyncMock],
) -> None:
    client, conn = client_conn
    pid = uuid.uuid4()
    prid = uuid.uuid4()
    sid = uuid.uuid4()
    proy = {
        "id": prid, "plan_id": pid, "objetivo_id": None, "nombre": "p", "meta": None,
        "indicador": None, "responsable": None, "recurso": None, "fecha_inicio": None,
        "fecha_fin": None, "estado": "en_curso", "avance_pct": 0,
    }
    seg = {
        "id": sid, "proyecto_id": prid, "fecha": "2026-07-21", "avance_pct": 55,
        "observacion": None, "registrado_por": None, "created_at": datetime.now(tz=UTC),
    }
    conn.fetchrow.side_effect = [
        proy,  # get_proyecto
        _plan_row(estado="en_ejecucion", plan_id=pid),  # _plan_or_404
        seg,  # insert seguimiento
    ]
    resp = await client.post(
        f"/api/v1/pinar/proyectos/{prid}/seguimiento",
        json={"fecha": "2026-07-21", "avance_pct": 55},
        headers=_HDRS,
    )
    assert resp.status_code == 201
    assert resp.json()["avance_pct"] == 55
    # se proyectó el avance del proyecto (UPDATE pinar_proyecto SET avance_pct)
    assert any(
        "UPDATE pinar_proyecto SET avance_pct" in str(c.args[0])
        for c in conn.execute.call_args_list
    )


# ── Priorización: parsing del resultado agregado ──────────────────────────────


@pytest.mark.asyncio
async def test_get_priorizacion_parses_impactos(
    client_conn: tuple[AsyncClient, AsyncMock],
) -> None:
    client, conn = client_conn
    pid = uuid.uuid4()
    aid = uuid.uuid4()
    conn.fetchrow.return_value = _plan_row(estado="aprobado", plan_id=pid)  # _plan_or_404
    conn.fetch.return_value = [
        {
            "aspecto_id": aid,
            "descripcion": "Sin backup",
            "prioridad": 17,
            "impactos": '{"3": 9, "4": 8}',  # jsonb como str (asyncpg puede devolver texto)
        }
    ]
    resp = await client.get(f"/api/v1/pinar/planes/{pid}/priorizacion", headers=_HDRS)
    assert resp.status_code == 200
    body = resp.json()[0]
    assert body["prioridad"] == 17
    assert body["impactos"] == {"3": 9, "4": 8}


# ── Articulación: validación de tipo de instrumento ───────────────────────────


@pytest.mark.asyncio
async def test_instrumento_tipo_invalido_422(client_conn: tuple[AsyncClient, AsyncMock]) -> None:
    client, _ = client_conn
    resp = await client.post(
        f"/api/v1/pinar/planes/{uuid.uuid4()}/instrumentos",
        json={"tipo": "inventado", "ref": "TRD-2026"},
        headers=_HDRS,
    )
    assert resp.status_code == 422


# ── Reglas que antes solo ponía el proxy del frontend (ADR-056) ───────────────


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("ruta", "cuerpo"),
    [
        ("/planes/{id}/aprobar", {"acto_administrativo": "   "}),
        ("/planes/{id}/aspectos", {"descripcion": "  "}),
        ("/aspectos/{id}", {"descripcion": "  "}),
        ("/planes/{id}/objetivos", {"descripcion": "\t"}),
        ("/objetivos/{id}", {"descripcion": " "}),
        ("/planes/{id}/proyectos", {"nombre": "   "}),
        ("/proyectos/{id}", {"nombre": "   "}),
        ("/planes/{id}/instrumentos", {"tipo": "trd", "ref": "  "}),
    ],
)
async def test_texto_obligatorio_hecho_de_espacios_es_422(
    client_conn: tuple[AsyncClient, AsyncMock], ruta: str, cuerpo: dict
) -> None:
    """Un texto obligatorio que solo tiene espacios no dice nada: se recorta antes
    de medir. Si pasara, el plan tendría un acto, un aspecto o un proyecto en blanco."""
    client, conn = client_conn
    es_patch = ruta in ("/aspectos/{id}", "/objetivos/{id}", "/proyectos/{id}")
    resp = await (client.patch if es_patch else client.post)(
        "/api/v1/pinar" + ruta.format(id=uuid.uuid4()), json=cuerpo, headers=_HDRS
    )
    assert resp.status_code == 422
    conn.fetchrow.assert_not_called()


@pytest.mark.asyncio
async def test_aprobar_recorta_el_acto(client_conn: tuple[AsyncClient, AsyncMock]) -> None:
    client, _ = client_conn
    pid = uuid.uuid4()
    with patch(
        "tenant.services.pinar_service.PinarService.aprobar",
        new=AsyncMock(return_value=_plan_row(estado="aprobado", plan_id=pid)),
    ) as aprobar:
        resp = await client.post(
            f"/api/v1/pinar/planes/{pid}/aprobar",
            json={"acto_administrativo": "  Resolución 123  "},
            headers=_HDRS,
        )
    assert resp.status_code == 200
    assert aprobar.await_args.args[1] == "Resolución 123"


@pytest.mark.asyncio
@pytest.mark.parametrize("metodo", ["post", "patch"])
async def test_proyecto_con_fin_antes_del_inicio_es_422(
    client_conn: tuple[AsyncClient, AsyncMock], metodo: str
) -> None:
    """El CHECK de la tabla, dicho como 422 con su motivo y no como un 500."""
    client, conn = client_conn
    ruta = (
        f"/api/v1/pinar/planes/{uuid.uuid4()}/proyectos"
        if metodo == "post"
        else f"/api/v1/pinar/proyectos/{uuid.uuid4()}"
    )
    resp = await getattr(client, metodo)(
        ruta,
        json={"nombre": "Digitalizar", "fecha_inicio": "2026-06-01", "fecha_fin": "2026-05-31"},
        headers=_HDRS,
    )
    assert resp.status_code == 422
    assert "anterior a la de inicio" in resp.text
    conn.fetchrow.assert_not_called()
    assert resp.json()["detail"][0]["msg"] == (
        "Value error, La fecha de fin no puede ser anterior a la de inicio."
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("metodo", ["post", "patch"])
async def test_plan_con_vigencia_invertida_es_422(
    client_conn: tuple[AsyncClient, AsyncMock], metodo: str
) -> None:
    """La vigencia del plan tiene el mismo CHECK (`pinar_plan_check`): 422 con código,
    sin tocar la base."""
    client, conn = client_conn
    ruta = "/api/v1/pinar/planes" if metodo == "post" else f"/api/v1/pinar/planes/{uuid.uuid4()}"
    resp = await getattr(client, metodo)(
        ruta,
        json={"vigencia_desde": "2027-01-01", "vigencia_hasta": "2026-12-31"},
        headers=_HDRS,
    )
    assert resp.status_code == 422
    assert resp.json()["detail"][0]["msg"] == (
        "Value error, La fecha de fin no puede ser anterior a la de inicio."
    )
    conn.fetchrow.assert_not_called()


@pytest.mark.asyncio
async def test_plan_patch_con_una_fecha_se_compara_con_la_guardada(
    client_conn: tuple[AsyncClient, AsyncMock],
) -> None:
    """Solo `vigencia_hasta` en el cuerpo, antes de la `vigencia_desde` guardada: el
    schema no la ve, el servicio sí (antes salía el CHECK de la tabla como 500)."""
    client, conn = client_conn
    plan = _plan_row()
    plan["vigencia_desde"] = date(2027, 1, 1)
    conn.fetchrow.return_value = plan
    resp = await client.patch(
        f"/api/v1/pinar/planes/{plan['id']}",
        json={"vigencia_hasta": "2026-12-31"},
        headers=_HDRS,
    )
    assert resp.status_code == 422
    assert resp.json()["detail"]["error"] == "fechas_invertidas"
    conn.fetchrow.assert_called_once()  # solo la lectura del plan, ningún UPDATE


@pytest.mark.asyncio
async def test_proyecto_patch_con_una_fecha_se_compara_con_la_guardada(
    client_conn: tuple[AsyncClient, AsyncMock],
) -> None:
    client, conn = client_conn
    pid = uuid.uuid4()
    prid = uuid.uuid4()
    proy = {
        "id": prid, "plan_id": pid, "objetivo_id": None, "nombre": "p", "meta": None,
        "indicador": None, "responsable": None, "recurso": None,
        "fecha_inicio": date(2026, 6, 1), "fecha_fin": None, "estado": "planeado",
        "avance_pct": 0,
    }
    conn.fetchrow.side_effect = [proy, _plan_row(estado="borrador", plan_id=pid)]
    resp = await client.patch(
        f"/api/v1/pinar/proyectos/{prid}", json={"fecha_fin": "2026-05-31"}, headers=_HDRS
    )
    assert resp.status_code == 422
    assert resp.json()["detail"]["error"] == "fechas_invertidas"
    assert conn.fetchrow.call_count == 2  # proyecto + plan, ningún UPDATE


@pytest.mark.asyncio
async def test_priorizacion_sin_celdas_es_422(client_conn: tuple[AsyncClient, AsyncMock]) -> None:
    client, conn = client_conn
    resp = await client.put(
        f"/api/v1/pinar/planes/{uuid.uuid4()}/priorizacion",
        json=[{"aspecto_id": str(uuid.uuid4()), "celdas": []}],
        headers=_HDRS,
    )
    assert resp.status_code == 422
    conn.fetchrow.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("ruta", "lista", "objeto"),
    [
        (
            "/planes/{id}/priorizacion",
            [
                {
                    "aspecto_id": "00000000-0000-4000-8000-000000000001",
                    "celdas": [{"eje_code": 1, "impacto": 5}],
                }
            ],
            {
                "aspecto_id": "00000000-0000-4000-8000-000000000001",
                "celdas": [{"eje_code": 1, "impacto": 5}],
            },
        ),
        (
            "/proyectos/{id}/aspectos",
            ["00000000-0000-4000-8000-000000000001"],
            {"aspecto_ids": ["00000000-0000-4000-8000-000000000001"]},
        ),
    ],
)
async def test_los_put_de_matriz_y_articulacion_reciben_una_lista(
    client_conn: tuple[AsyncClient, AsyncMock], ruta: str, lista: list, objeto: dict
) -> None:
    """El cuerpo es la LISTA, no un objeto que la envuelva: el proxy del frontend
    mandaba el objeto y el backend lo rechazaba entero con 422."""
    client, _ = client_conn
    url = "/api/v1/pinar" + ruta.format(id=uuid.uuid4())
    assert (await client.put(url, json=objeto, headers=_HDRS)).status_code == 422
    # Con la lista pasa la validación y llega al servicio (que no encuentra el plan).
    assert (await client.put(url, json=lista, headers=_HDRS)).status_code == 404


def test_los_campos_que_no_declara_el_esquema_no_viajan() -> None:
    """Anti mass-assignment: el avance se mueve solo por seguimiento y el estado del
    plan solo por su ciclo de vida. Pydantic descarta lo que el esquema no declara."""
    from tenant.schemas.pinar import PlanCreate, PlanUpdate, ProyectoCreate, ProyectoUpdate

    extra = {"avance_pct": 100, "estado": "terminado", "id": str(uuid.uuid4())}
    assert (
        not {"avance_pct", "estado", "id"} & ProyectoCreate(nombre="x", **extra).model_dump().keys()
    )
    assert "avance_pct" not in ProyectoUpdate(**extra).model_dump()
    plan_extra = {"estado": "aprobado", "aprobado_por": str(uuid.uuid4())}
    assert not {"estado", "aprobado_por"} & PlanCreate(**plan_extra).model_dump().keys()
    assert (
        not {"estado", "aprobado_por", "acto_administrativo"}
        & PlanUpdate(acto_administrativo="Res. 1", **plan_extra).model_dump().keys()
    )


@pytest.mark.asyncio
async def test_el_proyecto_trae_los_aspectos_que_atiende(
    client_conn: tuple[AsyncClient, AsyncMock],
) -> None:
    """El diálogo de articulación parte de `aspecto_ids` y el PUT reemplaza la lista
    entera: si la lectura no los trae, guardar tras marcar uno borra los demás."""
    ac, conn = client_conn
    pid, aspecto = uuid.uuid4(), uuid.uuid4()
    conn.fetchrow.return_value = _plan_row(plan_id=pid)
    conn.fetch.return_value = [
        {
            "id": uuid.uuid4(),
            "plan_id": pid,
            "objetivo_id": None,
            "nombre": "Digitalizar el fondo acumulado",
            "meta": None,
            "indicador": None,
            "responsable": None,
            "recurso": None,
            "fecha_inicio": None,
            "fecha_fin": None,
            "estado": "planeado",
            "avance_pct": 0,
            "aspecto_ids": [aspecto],
        }
    ]
    r = await ac.get(f"/api/v1/pinar/planes/{pid}/proyectos", headers=_HDRS)
    assert r.status_code == 200
    assert r.json()[0]["aspecto_ids"] == [str(aspecto)]
    sql = str(conn.fetch.call_args.args[0])
    assert "pinar_proyecto_aspecto" in sql and "AS aspecto_ids" in sql

