# OrpycaMCP — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
# Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
# Contacto: aurigadl@gmail.com
#
# Software libre: este archivo se distribuye bajo la Licencia Pública General
# Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
# conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
# SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.

"""AREA-07-10 / ADR-050: el sello de archivo de la CONSTANCIA de «firma inobtenible», de su
revocación y de cada firma personal del acta.

UN sello por acto firmado (`transfer_exception`, dueño `acto`/`{excepcion_id}` o
`acto`/`revocacion:{revocacion_id}`; `transfer_signature`, dueño
`transferencia`/`{transferencia_id}:{rol}`), con todos sus XML como objetos (el sellado `acta`,
la firma personal `signature` y el sobre `envelope`). La petición nace en la MISMA tx que el acto
(`transferencia_seal_request`), se dispara best-effort post-commit y la barrida
`run_once_transfer_seal_request` la reintenta con backoff. La forma real del SQL está en las
pruebas de integración del archivo.
"""

from __future__ import annotations

import uuid
from contextlib import asynccontextmanager
from datetime import UTC, date, datetime
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from archive.core.constants import SYSTEM_RECONCILER_ID
from archive.jobs import indice_reconciliation
from archive.repositories.transferencia_repository import TransferenciaRepository
from archive.services.transferencia_service import TransferenciaService
from docuboto.config import archive as settings
from storage.api import SealArtifactInput, SealInvalidError, SealRequestOutcome
from tests.archive.conftest import SELLAR_FIRMA_PERSONAL_REAL

TENANT = "demo"


def _conn() -> AsyncMock:
    conn = AsyncMock()
    conn.execute.return_value = None
    conn.fetch.return_value = []
    conn.fetchrow.return_value = None
    conn.fetchval.return_value = None
    conn.transaction = MagicMock(return_value=AsyncMock())
    return conn


def _clave() -> uuid.UUID:
    return uuid.uuid4()


def _owner_id(acto: str, acto_id: uuid.UUID) -> str:
    return str(acto_id) if acto == "excepcion" else f"revocacion:{acto_id}"


def _fila(acto: str = "excepcion", **kw) -> dict:
    """Una fila de `get_seal_request` (la petición con el expediente y el instante del acto)."""
    acto_id = kw.pop("acto_id", uuid.uuid4())
    base = {
        "event": "transfer_exception",
        "owner_type": "acto",
        "owner_id": _owner_id(acto, acto_id),
        "transferencia_id": uuid.uuid4(),
        "firma_personal_id": None,
        "excepcion_id": acto_id if acto == "excepcion" else None,
        "revocacion_id": acto_id if acto == "revocacion" else None,
        "seal_requested_at": None,
        "seal_id": None,
        "seal_request_intentos": 0,
        "expediente_id": uuid.uuid4(),
        "actuada_en": datetime(2026, 10, 1, tzinfo=UTC),
        "rol": "recibe",
    }
    base.update(kw)
    return base


def _archivos(acto: str = "constancia", *, personal: bool = True, sobre: bool = True) -> list:
    out = [(_clave(), "acta", f"{acto}.xml")]
    if personal:
        out.append((_clave(), "signature", f"{acto}-firma-personal.xml"))
    if sobre:
        out.append((_clave(), "envelope", f"{acto}-sobre.xml"))
    return out


def _svc(
    conn: AsyncMock | None = None,
    *,
    fila: dict | None = None,
    archivos: list | None = None,
    retencion: tuple[int, date] | None = (25, date(2026, 10, 1)),
    ancla: datetime | None = None,
    acta_firmado_at: datetime | None = None,
    cadena: list | None = None,
    afectadas: int = 1,
):
    """El servicio con su repositorio simulado: la forma del SQL se prueba aparte."""
    conn = conn or _conn()
    svc = TransferenciaService(conn, TENANT)
    repo = MagicMock()
    repo.get_seal_request = AsyncMock(return_value=fila)
    repo.seal_request_files = AsyncMock(return_value=archivos if archivos is not None else _archivos())
    repo.get_ancla_cadena = AsyncMock(return_value=ancla)
    repo.get_acta_firma_seal = AsyncMock(
        return_value={"firmado_at": acta_firmado_at} if acta_firmado_at else None
    )
    repo.list_cadena_seals = AsyncMock(return_value=cadena or [])
    repo.mark_seal_requested = AsyncMock(return_value=afectadas)
    repo.bump_seal_request = AsyncMock()
    svc._repo = repo
    svc._resolve_seal_retention_acta = AsyncMock(return_value=retencion)  # type: ignore[method-assign]
    return svc


def _sello(seal_id: uuid.UUID | None = None) -> AsyncMock:
    return AsyncMock(
        return_value=SealRequestOutcome(seal_id=seal_id or uuid.uuid4(), status="pending", created=True)
    )


def _audit() -> AsyncMock:
    return AsyncMock()


# --- petición inicial ------------------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize("acto", ["excepcion", "revocacion"])
@pytest.mark.parametrize("rol", ["elabora", "entrega", "recibe"])
@pytest.mark.parametrize(("personal", "sobre"), [(True, True), (False, True), (False, False)])
async def test_pide_un_sello_por_acto_con_todos_sus_xml_y_el_dueno_del_acto(
    acto: str, rol: str, personal: bool, sobre: bool
) -> None:
    acto_id = uuid.uuid4()
    fila = _fila(acto, acto_id=acto_id, rol=rol)
    nombre = "constancia" if acto == "excepcion" else "revocacion"
    archivos = _archivos(nombre, personal=personal, sobre=sobre)
    svc = _svc(fila=fila, archivos=archivos)
    seal_id = uuid.uuid4()
    with (
        patch("storage.api.seal", new=_sello(seal_id)) as st,
        patch("archive.services.transferencia_service.audit.append", new=_audit()) as au,
    ):
        res = await svc.sellar_acto(acto, acto_id, actor_id=None, origen="reconciliation")

    assert res == "pedido"
    owner_id = _owner_id(acto, acto_id)
    # cada acto busca SU petición: una revocación no puede marcar la constancia
    svc._repo.get_seal_request.assert_awaited_once_with("transfer_exception", "acto", owner_id)
    kw = st.await_args.kwargs
    assert (kw["event"], kw["owner_type"], kw["owner_id"]) == ("transfer_exception", "acto", owner_id)
    # los objetos salen de la base (los file_id del acto), nunca de una entrada externa
    assert kw["artifacts"] == [SealArtifactInput(f, r, n) for f, r, n in archivos]
    assert [a.role for a in kw["artifacts"]] == (
        ["acta"] + (["signature"] if personal else []) + (["envelope"] if sobre else [])
    )
    assert kw["expediente_id"] == str(fila["expediente_id"])  # el hold del expediente lo alcanza
    assert kw["retencion_anios"] == 25 and kw["fecha_inicio"] == date(2026, 10, 1)
    assert kw["metadata"]["transferencia_id"] == str(fila["transferencia_id"])
    assert kw["metadata"]["rol"] == rol
    svc._repo.mark_seal_requested.assert_awaited_once_with(
        "transfer_exception", "acto", owner_id, seal_id
    )
    au.assert_awaited_once()
    asiento = au.await_args.kwargs
    assert asiento["action"] == "archive.transferencia_seal_requested"
    assert asiento["object_type"] == "transferencia"
    assert asiento["object_ref"] == str(fila["transferencia_id"])
    assert asiento["payload"]["seal_id"] == str(seal_id)
    assert asiento["payload"]["owner_id"] == owner_id
    assert asiento["payload"]["objects"] == len(archivos)


@pytest.mark.asyncio
async def test_en_el_cierre_pide_con_el_usuario_y_en_la_barrida_con_el_sistema() -> None:
    fila = _fila()
    acto_id = fila["excepcion_id"]
    with (
        patch("storage.api.seal", new=_sello()) as st,
        patch("archive.services.transferencia_service.audit.append", new=_audit()) as au,
    ):
        await _svc(fila=fila).sellar_acto("excepcion", acto_id, actor_id="u-1", origen="close")
        assert st.await_args.kwargs["requested_by"] == "u-1"
        assert au.await_args.kwargs["actor"] == "u-1" and au.await_args.kwargs["canal"] == "api"
        await _svc(fila=_fila(acto_id=acto_id)).sellar_acto(
            "excepcion", acto_id, actor_id=None, origen="reconciliation"
        )
        assert st.await_args.kwargs["requested_by"] == str(SYSTEM_RECONCILER_ID)
        assert au.await_args.kwargs["actor"] == str(SYSTEM_RECONCILER_ID)
        assert au.await_args.kwargs["canal"] == "system"


@pytest.mark.asyncio
async def test_ya_pedido_sin_fila_o_sin_xml_se_omite_y_nunca_lanza() -> None:
    acto_id = uuid.uuid4()
    with patch("storage.api.seal", new=_sello()) as st:
        svc = _svc(fila=_fila(seal_requested_at=datetime.now(tz=UTC)))
        assert await svc.sellar_acto("excepcion", acto_id, actor_id="x", origen="close") == "omitido"
        svc = _svc(fila=_fila(), archivos=[])
        assert await svc.sellar_acto("excepcion", acto_id, actor_id="x", origen="close") == "omitido"
        svc = _svc(fila=None)
        assert await svc.sellar_acto("excepcion", acto_id, actor_id="x", origen="close") == "omitido"
        svc = _svc(fila=_fila())
        svc._repo.get_seal_request.side_effect = RuntimeError("la base se cayó")
        assert await svc.sellar_acto("excepcion", acto_id, actor_id="x", origen="close") == "pendiente"
    st.assert_not_awaited()


@pytest.mark.asyncio
async def test_un_rechazo_de_storage_programa_backoff_y_la_retencion_sin_resolver_tambien() -> None:
    fila = _fila()
    svc = _svc(fila=fila)
    with patch("storage.api.seal", new=AsyncMock(side_effect=SealInvalidError("archivo inexistente"))):
        res = await svc.sellar_acto("excepcion", fila["excepcion_id"], actor_id=None, origen="reconciliation")
    assert res == "pendiente"
    svc._repo.bump_seal_request.assert_awaited_once()
    args, kw = svc._repo.bump_seal_request.await_args.args, svc._repo.bump_seal_request.await_args.kwargs
    assert args == ("transfer_exception", "acto", fila["owner_id"])
    assert kw["ultimo_error"] == "sello_invalido" and kw["agotado"] is False
    assert kw["proximo_at"] is not None and kw["proximo_at"] > datetime.now(tz=UTC)
    svc._repo.mark_seal_requested.assert_not_awaited()

    fila = _fila()
    svc = _svc(fila=fila, retencion=None)
    with patch("storage.api.seal", new=_sello()) as st:
        res = await svc.sellar_acto("excepcion", fila["excepcion_id"], actor_id=None, origen="reconciliation")
    assert res == "pendiente"
    assert svc._repo.bump_seal_request.await_args.kwargs["ultimo_error"] == "trd_sin_retencion"
    st.assert_not_awaited()


@pytest.mark.asyncio
async def test_un_fallo_inesperado_de_storage_cuenta_como_intento_sin_marcar() -> None:
    """Un fallo transitorio del almacén entra al MISMO backoff (motivo `storage_error`):
    nunca se reintenta sin límite."""
    fila = _fila()
    svc = _svc(fila=fila)
    with patch("storage.api.seal", new=AsyncMock(side_effect=RuntimeError("almacén caído"))):
        res = await svc.sellar_acto("excepcion", fila["excepcion_id"], actor_id=None, origen="close")
    assert res == "pendiente"
    svc._repo.mark_seal_requested.assert_not_awaited()
    kw = svc._repo.bump_seal_request.await_args.kwargs
    assert kw["ultimo_error"] == "storage_error" and kw["agotado"] is False
    assert kw["proximo_at"] is not None


@pytest.mark.asyncio
async def test_al_agotar_los_reintentos_deja_asiento_de_sistema() -> None:
    fila = _fila(seal_request_intentos=settings.indice_reconciliation_max_intentos - 1)
    svc = _svc(fila=fila)
    with (
        patch("storage.api.seal", new=AsyncMock(side_effect=SealInvalidError("x"))),
        patch("archive.services.transferencia_service.audit.append", new=_audit()) as au,
    ):
        res = await svc.sellar_acto("excepcion", fila["excepcion_id"], actor_id=None, origen="reconciliation")
    assert res == "agotado"
    kw = svc._repo.bump_seal_request.await_args.kwargs
    assert kw["agotado"] is True and kw["proximo_at"] is None
    asiento = au.await_args.kwargs
    assert asiento["action"] == "archive.transferencia_seal_request_agotado"
    assert asiento["actor"] == str(SYSTEM_RECONCILER_ID) and asiento["canal"] == "system"
    assert asiento["payload"]["owner_id"] == fila["owner_id"]
    assert asiento["payload"]["seal_request_intentos"] == settings.indice_reconciliation_max_intentos


@pytest.mark.asyncio
async def test_la_carrera_perdida_no_deja_asiento_fantasma_ni_alinea() -> None:
    """El disparo post-commit y una barrida concurrentes: storage es idempotente por dueño y
    solo quien marca (`affected == 1`) asienta."""
    fila = _fila()
    svc = _svc(fila=fila, afectadas=0, cadena=[{"owner_id": "otro", "seal_id": uuid.uuid4()}])
    with (
        patch("storage.api.seal", new=_sello()),
        patch("storage.api.renew_seal", new=AsyncMock()) as renovar,
        patch("archive.services.transferencia_service.audit.append", new=_audit()) as au,
    ):
        res = await svc.sellar_acto("excepcion", fila["excepcion_id"], actor_id="u", origen="close")
    assert res == "omitido"
    au.assert_not_awaited()
    renovar.assert_not_awaited()


# --- firma personal del acta -----------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize("rol", ["elabora", "entrega", "recibe"])
async def test_la_firma_personal_se_sella_por_rol_sin_ancla_de_cadena(rol: str) -> None:
    tid, fp = uuid.uuid4(), uuid.uuid4()
    clave = _clave()
    fila = _fila(
        event="transfer_signature", owner_type="transferencia", owner_id=f"{tid}:{rol}",
        transferencia_id=tid, excepcion_id=None, firma_personal_id=fp, rol=rol,
    )
    svc = _svc(
        fila=fila, archivos=[(clave, "signature", f"firma-personal-{rol}.xml")],
        ancla=datetime(2030, 1, 1, tzinfo=UTC),
    )
    with (
        patch("storage.api.seal", new=_sello()) as st,
        patch("archive.services.transferencia_service.audit.append", new=_audit()),
    ):
        # el conftest pone un doble autouse en `sellar_firma_personal`: aquí, el método real
        res = await SELLAR_FIRMA_PERSONAL_REAL(svc, tid, rol, actor_id=None, origen="reconciliation")
    assert res == "pedido"
    svc._repo.get_seal_request.assert_awaited_once_with("transfer_signature", "transferencia", f"{tid}:{rol}")
    kw = st.await_args.kwargs
    assert kw["event"] == "transfer_signature" and kw["owner_id"] == f"{tid}:{rol}"
    assert kw["artifacts"] == [SealArtifactInput(clave, "signature", f"firma-personal-{rol}.xml")]
    # la retención de la firma personal se ancla a SU instante, no a la cadena de excepciones
    svc._repo.get_ancla_cadena.assert_not_awaited()
    assert svc._resolve_seal_retention_acta.await_args.kwargs["firmado_at"] == fila["actuada_en"]


# --- ancla de la cadena (A3) ---------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("ancla", "acta", "esperado"),
    [
        (datetime(2027, 3, 1, tzinfo=UTC), None, datetime(2027, 3, 1, tzinfo=UTC)),
        (None, datetime(2028, 1, 1, tzinfo=UTC), datetime(2028, 1, 1, tzinfo=UTC)),
        (None, None, datetime(2026, 10, 1, tzinfo=UTC)),
    ],
)
async def test_la_retencion_del_acto_se_ancla_al_mayor_de_la_cadena_el_acta_y_el_propio(
    ancla, acta, esperado
) -> None:
    fila = _fila()
    svc = _svc(fila=fila, ancla=ancla, acta_firmado_at=acta)
    with (
        patch("storage.api.seal", new=_sello()),
        patch("archive.services.transferencia_service.audit.append", new=_audit()),
    ):
        await svc.sellar_acto("excepcion", fila["excepcion_id"], actor_id=None, origen="reconciliation")
    svc._repo.get_ancla_cadena.assert_awaited_once_with(fila["transferencia_id"], "recibe")
    assert svc._resolve_seal_retention_acta.await_args.kwargs["firmado_at"] == esperado


@pytest.mark.asyncio
async def test_al_pedir_un_eslabon_se_extienden_los_sellos_anteriores_de_la_cadena() -> None:
    fila = _fila("revocacion")
    previo, otro = uuid.uuid4(), uuid.uuid4()
    cadena = [
        {"owner_id": fila["owner_id"], "seal_id": uuid.uuid4()},  # el propio: no se renueva
        {"owner_id": str(uuid.uuid4()), "seal_id": previo},
        {"owner_id": f"revocacion:{uuid.uuid4()}", "seal_id": otro},
    ]
    svc = _svc(fila=fila, cadena=cadena, retencion=(25, date(2027, 3, 1)))
    with (
        patch("storage.api.seal", new=_sello()),
        patch("storage.api.renew_seal", new=AsyncMock()) as renovar,
        patch("archive.services.transferencia_service.audit.append", new=_audit()),
    ):
        res = await svc.sellar_acto("revocacion", fila["revocacion_id"], actor_id="u-1", origen="close")
    assert res == "pedido"
    svc._repo.list_cadena_seals.assert_awaited_once_with(fila["transferencia_id"], "recibe")
    assert [c.kwargs["seal_id"] for c in renovar.await_args_list] == [previo, otro]
    for c in renovar.await_args_list:
        assert c.kwargs["retencion_anios"] == 25 and c.kwargs["fecha_inicio"] == date(2027, 3, 1)


@pytest.mark.asyncio
async def test_un_fallo_al_alinear_la_cadena_no_deshace_la_peticion() -> None:
    fila = _fila()
    svc = _svc(fila=fila, cadena=[{"owner_id": "x", "seal_id": uuid.uuid4()}])
    with (
        patch("storage.api.seal", new=_sello()),
        patch("storage.api.renew_seal", new=AsyncMock(side_effect=RuntimeError("caído"))),
        patch("archive.services.transferencia_service.audit.append", new=_audit()),
    ):
        res = await svc.sellar_acto("excepcion", fila["excepcion_id"], actor_id="u", origen="close")
    assert res == "pedido"
    svc._repo.mark_seal_requested.assert_awaited_once()


# --- la forma del SQL de la petición --------------------------------------------------------


@pytest.mark.asyncio
async def test_marcar_solo_toca_una_peticion_aun_no_pedida_y_devuelve_las_filas() -> None:
    conn = _conn()
    conn.execute.return_value = "UPDATE 1"
    seal_id = uuid.uuid4()
    n = await TransferenciaRepository(conn, TENANT).mark_seal_requested(
        "transfer_exception", "acto", "revocacion:x", seal_id
    )
    assert n == 1
    sql, *args = conn.execute.await_args.args
    assert "UPDATE transferencia_seal_request" in sql and "seal_requested_at IS NULL" in sql
    assert args == ["transfer_exception", "acto", "revocacion:x", seal_id]
    conn.execute.return_value = "UPDATE 0"
    assert await TransferenciaRepository(conn, TENANT).mark_seal_requested(
        "transfer_exception", "acto", "revocacion:x", seal_id
    ) == 0


@pytest.mark.asyncio
async def test_la_peticion_se_inserta_idempotente_con_la_fk_de_su_acto() -> None:
    conn = _conn()
    tid, rid = uuid.uuid4(), uuid.uuid4()
    await TransferenciaRepository(conn, TENANT).insert_seal_request(
        event="transfer_exception", owner_type="acto", owner_id=f"revocacion:{rid}",
        transferencia_id=tid, revocacion_id=rid,
    )
    sql, *args = conn.execute.await_args.args
    assert "INSERT INTO transferencia_seal_request" in sql
    assert "ON CONFLICT (event, owner_type, owner_id) DO NOTHING" in sql
    assert args == ["transfer_exception", "acto", f"revocacion:{rid}", tid, None, None, rid]


@pytest.mark.asyncio
async def test_la_barrida_lista_solo_las_no_pedidas_no_agotadas_con_backoff_cumplido() -> None:
    conn = _conn()
    await TransferenciaRepository(conn, TENANT).list_seal_request_pending(7)
    sql, limite = conn.fetch.await_args.args
    assert "seal_requested_at IS NULL" in sql and "seal_request_agotado = FALSE" in sql
    assert "seal_request_proximo_at <= now()" in sql and limite == 7


# --- el job ---------------------------------------------------------------------------------


def _pool() -> MagicMock:
    pool = MagicMock()
    gc = AsyncMock()
    gc.fetch.return_value = [{"slug": "tenant-a"}]
    pool.acquire.return_value.__aenter__ = AsyncMock(return_value=gc)
    pool.acquire.return_value.__aexit__ = AsyncMock(return_value=False)
    return pool


@pytest.mark.asyncio
async def test_la_barrida_recoge_firmas_personales_constancias_y_revocaciones_y_libera_el_lock() -> None:
    """Sin esta barrida un acto cuyo disparo post-commit falló quedaría sin sello para siempre
    y la cadena no se podría continuar (el trigger exige la revocación con su sello pedido)."""
    conn = _conn()
    conn.fetchval.return_value = True
    tid, eid, rid = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    pendientes = [
        {"event": "transfer_signature", "owner_type": "transferencia", "owner_id": f"{tid}:recibe"},
        {"event": "transfer_exception", "owner_type": "acto", "owner_id": str(eid)},
        {"event": "transfer_exception", "owner_type": "acto", "owner_id": f"revocacion:{rid}"},
    ]

    @asynccontextmanager
    async def fake(slug: str):
        yield conn

    sellar = AsyncMock(side_effect=["pedido", "agotado", "pendiente"])
    with (
        patch("archive.jobs.indice_reconciliation.get_pool", return_value=_pool()),
        patch("archive.jobs.indice_reconciliation.acquire_tenant", fake),
        patch(
            "archive.jobs.indice_reconciliation.TransferenciaRepository.list_acta_seal_request_pending",
            new=AsyncMock(return_value=[]),
        ),
        patch(
            "archive.jobs.indice_reconciliation.TransferenciaRepository.list_seal_request_pending",
            new=AsyncMock(return_value=pendientes),
        ),
        patch(
            "archive.jobs.indice_reconciliation.TransferenciaService.sellar_acto_transferencia",
            new=sellar,
        ),
    ):
        resumen = await indice_reconciliation.run_once_transfer_seal_request()

    assert resumen == {"pendientes_vistos": 3, "pedidos": 1, "fallidos": 1, "agotados": 1}
    assert [c.args for c in sellar.await_args_list] == [
        (p["event"], p["owner_type"], p["owner_id"]) for p in pendientes
    ]
    assert all(c.kwargs == {"actor_id": None, "origen": "reconciliation"} for c in sellar.await_args_list)
    unlock = [
        c for c in conn.execute.call_args_list
        if c.args and "pg_advisory_unlock" in c.args[0] and "transfer_seal_request" in c.args[1]
    ]
    assert len(unlock) == 1
