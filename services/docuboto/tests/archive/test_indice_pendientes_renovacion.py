# OrpycaMCP — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
# Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
# Contacto: aurigadl@gmail.com
#
# Software libre: este archivo se distribuye bajo la Licencia Pública General
# Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
# conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
# SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.

"""`GET /expedientes/indices/pendientes-renovacion` (visibilidad operacional de
artefactos WORM de series CT en riesgo/agotados de renovación, E10 debt) -- gemela de
`GET /expedientes/indices/pendientes-firma` para el eje de RENOVACIÓN.

Desde ADR-050 lista solo lo que sigue bajo WORM (el acta, sus firmas personales y las
constancias de «firma inobtenible»): el índice se sella con el cierre y su sello lo
renueva `run_once_seal_renovacion`.

Pure-unit (conexión y repositorios mockeados): delegación con el MISMO clearance,
combinación + orden (agotados primero, luego vencimiento más próximo) + paginación en
MEMORIA, y el gate RBAC (D-08). El no-read-up en el SQL de cada repositorio se prueba
contra Postgres real en `tests/archive/integration/test_worm_renovacion_visibilidad.py`."""

from __future__ import annotations

import uuid
from contextlib import ExitStack
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from archive.core.disposition import CT_DISPOSITION_CODES
from archive.repositories.index_repository import IndexRepository
from archive.repositories.transferencia_repository import TransferenciaRepository
from archive.services.index_service import IndexService
from tests.archive.conftest import TENANT_HEADERS

TENANT = "demo"
_CT_CODES = list(CT_DISPOSITION_CODES)
_URL = "/api/v1/expedientes/indices/pendientes-renovacion"


def _mock_conn() -> AsyncMock:
    conn = AsyncMock()
    conn.execute.return_value = None
    conn.fetch.return_value = []
    conn.fetchrow.return_value = None
    conn.fetchval.return_value = None
    conn.transaction = MagicMock(return_value=AsyncMock())
    return conn


def _row(**overrides) -> dict:
    base = {
        "expediente_id": uuid.uuid4(),
        "expediente_code": "EXP-CT-0001",
        "worm_retain_until": datetime.now(tz=UTC) + timedelta(days=30),
        "worm_renovacion_intentos": 1,
        "worm_renovacion_agotado": False,
        "worm_renovacion_ultimo_error": None,
    }
    base.update(overrides)
    return base


def _repos(*, actas=(), firmas=(), excepciones=()):
    """Parchea los listados de visibilidad. `list_firma_excepcion_renovacion_visibilidad`
    se llama dos veces (constancias y revocaciones): las `excepciones` van en la primera."""
    stack = ExitStack()
    mocks = {
        "acta": stack.enter_context(
            patch.object(
                TransferenciaRepository,
                "list_worm_renovacion_visibilidad",
                new=AsyncMock(return_value=list(actas)),
            )
        ),
        "firma": stack.enter_context(
            patch.object(
                TransferenciaRepository,
                "list_firma_personal_renovacion_visibilidad",
                new=AsyncMock(return_value=list(firmas)),
            )
        ),
        "excepcion": stack.enter_context(
            patch.object(
                TransferenciaRepository,
                "list_firma_excepcion_renovacion_visibilidad",
                new=AsyncMock(side_effect=[list(excepciones), []]),
            )
        ),
    }
    return stack, mocks


@pytest.mark.asyncio
async def test_list_pendientes_renovacion_resolves_clearance_once_and_delegates_to_each_repo() -> None:
    conn = _mock_conn()
    svc = IndexService(conn, TENANT)
    user_id = uuid.uuid4()
    stack, m = _repos()

    with stack, patch.object(svc._archive, "caller_clearance", new=AsyncMock(return_value=2)) as clearance:
        items, total = await svc.list_pendientes_renovacion(page=1, size=20, user_id=user_id)

    assert items == [] and total == 0
    clearance.assert_awaited_once_with(user_id)
    # Todos reciben el MISMO clearance (no re-resuelto por rama) y la MISMA ventana/CT.
    m["acta"].assert_awaited_once_with(max_clearance=2, ct_codes=_CT_CODES, ventana_dias=400)
    m["firma"].assert_awaited_once_with(max_clearance=2, ct_codes=_CT_CODES, ventana_dias=400)
    assert m["excepcion"].await_count == 2
    assert m["excepcion"].await_args_list[1].kwargs["acto"] == "revocacion"


@pytest.mark.asyncio
async def test_list_pendientes_renovacion_ya_no_consulta_el_indice() -> None:
    """ADR-050: el índice no es un objeto WORM; su sello se renueva aparte."""
    conn = _mock_conn()
    svc = IndexService(conn, TENANT)
    stack, _m = _repos()

    with stack, patch.object(svc._archive, "caller_clearance", new=AsyncMock(return_value=1)):
        await svc.list_pendientes_renovacion(page=1, size=20, user_id=uuid.uuid4())

    assert not hasattr(IndexRepository, "list_worm_renovacion_visibilidad")
    assert not hasattr(IndexRepository, "list_worm_renovacion_pending")


@pytest.mark.asyncio
async def test_list_pendientes_renovacion_tags_tipo_of_each_artifact() -> None:
    conn = _mock_conn()
    svc = IndexService(conn, TENANT)
    stack, _m = _repos(
        actas=[_row(expediente_code="EXP-ACT")],
        firmas=[_row(expediente_code="EXP-FIR", rol="recibe")],
        excepciones=[_row(expediente_code="EXP-EXC", artefacto="personal", rol="elabora")],
    )

    with stack, patch.object(svc._archive, "caller_clearance", new=AsyncMock(return_value=3)):
        items, total = await svc.list_pendientes_renovacion(page=1, size=20, user_id=uuid.uuid4())

    assert total == 3
    assert {(i.expediente_code, i.tipo) for i in items} == {
        ("EXP-ACT", "acta_transferencia"),
        ("EXP-FIR", "acta_firma_recibe"),
        ("EXP-EXC", "acta_firma_excepcion_personal_elabora"),
    }


@pytest.mark.asyncio
async def test_list_pendientes_renovacion_orders_agotados_first_then_soonest() -> None:
    conn = _mock_conn()
    svc = IndexService(conn, TENANT)
    now = datetime.now(tz=UTC)
    lejana = _row(expediente_code="LEJANA", worm_retain_until=now + timedelta(days=300))
    proxima = _row(expediente_code="PROXIMA", worm_retain_until=now + timedelta(days=5))
    agotada = _row(
        expediente_code="AGOTADA", worm_retain_until=now + timedelta(days=200), worm_renovacion_agotado=True
    )
    agotada_sin_fecha = _row(expediente_code="AGOTADA-NULL", worm_retain_until=None, worm_renovacion_agotado=True)
    firma = _row(expediente_code="FIRMA", worm_retain_until=now + timedelta(days=50), rol="entrega")
    stack, _m = _repos(actas=[lejana, proxima, agotada_sin_fecha, agotada], firmas=[firma])

    with stack, patch.object(svc._archive, "caller_clearance", new=AsyncMock(return_value=3)):
        items, _total = await svc.list_pendientes_renovacion(page=1, size=20, user_id=uuid.uuid4())

    # Un `None` legado en una agotada no rompe el orden ni se cuela al frente.
    assert [i.expediente_code for i in items] == ["AGOTADA", "AGOTADA-NULL", "PROXIMA", "FIRMA", "LEJANA"]


@pytest.mark.asyncio
async def test_list_pendientes_renovacion_paginates_in_memory_after_merge() -> None:
    conn = _mock_conn()
    svc = IndexService(conn, TENANT)
    now = datetime.now(tz=UTC)
    actas = [_row(expediente_code=f"ACT-{i}", worm_retain_until=now + timedelta(days=i)) for i in range(3)]
    firmas = [
        _row(expediente_code=f"FIR-{i}", worm_retain_until=now + timedelta(days=10 + i), rol="elabora")
        for i in range(2)
    ]

    with patch.object(svc._archive, "caller_clearance", new=AsyncMock(return_value=3)):
        stack, _m = _repos(actas=actas, firmas=firmas)
        with stack:
            page1, total1 = await svc.list_pendientes_renovacion(page=1, size=2, user_id=uuid.uuid4())
        stack, _m = _repos(actas=actas, firmas=firmas)
        with stack:
            page3, total3 = await svc.list_pendientes_renovacion(page=3, size=2, user_id=uuid.uuid4())

    assert total1 == total3 == 5
    assert len(page1) == 2 and len(page3) == 1


# ---------------------------------------------------------------------------
# Router: gate RBAC (D-08), X-Total-Count, shape de respuesta.
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_get_indices_pendientes_renovacion_endpoint_sets_total_count_header(client_with_conn) -> None:
    client, mock_conn = client_with_conn
    mock_conn.fetchval.return_value = True  # D-08: USUA_PERM_EXPEDIENTE granted
    mock_conn.fetchrow.return_value = {"is_root": False, "max_level": 1}
    stack, _m = _repos()

    with stack:
        resp = await client.get(_URL, headers=TENANT_HEADERS)

    assert resp.status_code == 200
    assert resp.json() == []
    assert resp.headers["X-Total-Count"] == "0"


@pytest.mark.asyncio
async def test_get_indices_pendientes_renovacion_endpoint_returns_expected_shape(client_with_conn) -> None:
    client, mock_conn = client_with_conn
    exp_id = uuid.uuid4()
    mock_conn.fetchval.return_value = True
    mock_conn.fetchrow.return_value = {"is_root": False, "max_level": 3}
    stack, _m = _repos(
        actas=[_row(expediente_id=exp_id, expediente_code="EXP-CT-9999", worm_renovacion_agotado=True)]
    )

    with stack:
        resp = await client.get(_URL, headers=TENANT_HEADERS)

    assert resp.status_code == 200
    assert resp.headers["X-Total-Count"] == "1"
    (item,) = resp.json()
    assert item["expediente_id"] == str(exp_id)
    assert item["expediente_code"] == "EXP-CT-9999"
    assert item["tipo"] == "acta_transferencia"
    assert item["worm_renovacion_agotado"] is True


@pytest.mark.asyncio
async def test_pendientes_renovacion_sin_user_id_es_rechazado_por_el_gate_rbac(client_with_conn) -> None:
    """Sin X-User-Id, `require_permission` (D-08) responde 403 fail-closed ANTES de
    resolver clearance/consultar los repositorios."""
    client, mock_conn = client_with_conn

    resp = await client.get(_URL, headers={"X-Tenant-Slug": TENANT})

    assert resp.status_code == 403
    assert resp.json()["detail"]["error"] == "forbidden"
    mock_conn.fetchrow.assert_not_called()


@pytest.mark.asyncio
async def test_pendientes_renovacion_permiso_insuficiente_es_rechazado_por_el_gate_rbac(client_with_conn) -> None:
    client, mock_conn = client_with_conn
    mock_conn.fetchval.return_value = False  # D-08: permiso denegado
    stack, m = _repos()

    with stack:
        resp = await client.get(_URL, headers=TENANT_HEADERS)

    assert resp.status_code == 403
    m["acta"].assert_not_called()
    m["firma"].assert_not_called()
