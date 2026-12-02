# OrpycaMCP — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
# Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
# Contacto: aurigadl@gmail.com
#
# Software libre: este archivo se distribuye bajo la Licencia Pública General
# Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
# conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
# SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.

"""5ª fase de reconciliación -- renovación de retención WORM para series de
disposición Conservación Total (E10 debt): `run_once_worm_renovacion` y
`_reconciliar_worm_renovacion_acta`.

Desde ADR-050 la fase cubre solo los artefactos que siguen bajo WORM: el acta de
transferencia, las firmas personales del acta y las constancias de «firma
inobtenible». El índice ya no está aquí: se sella con el cierre y su sello lo renueva
`run_once_seal_renovacion` (ver `test_indice_reconciliation_seal.py`). Cada eje
tiene su propio advisory lock por tenant.

Pure-unit (pool/conexiones y repositorios mockeados); el filtro CT en SQL se prueba con
Postgres real en `tests/archive/integration/test_worm_renovacion_ct_filter.py`."""

from __future__ import annotations

import uuid
from contextlib import ExitStack, asynccontextmanager
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from archive.core.disposition import CT_DISPOSITION_CODES
from archive.jobs import indice_reconciliation
from docuboto.config import archive as settings

_REPO = "archive.jobs.indice_reconciliation.TransferenciaRepository"
_SVC = "archive.jobs.indice_reconciliation.TransferenciaService"


def _mock_conn() -> AsyncMock:
    conn = AsyncMock()
    conn.execute.return_value = None
    conn.fetch.return_value = []
    conn.fetchrow.return_value = None
    conn.fetchval.return_value = None
    conn.transaction = MagicMock(return_value=AsyncMock())
    return conn


def _acta_row(**overrides) -> dict:
    base = {
        "transferencia_id": uuid.uuid4(),
        "expediente_id": uuid.uuid4(),
        "worm_retain_until": None,
        "worm_renovacion_intentos": 0,
    }
    base.update(overrides)
    return base


def _firma_personal_row(**overrides) -> dict:
    base = {
        "firma_personal_id": uuid.uuid4(),
        "transferencia_id": uuid.uuid4(),
        "expediente_id": uuid.uuid4(),
        "rol": "entrega",
        "worm_retain_until": None,
        "worm_renovacion_intentos": 0,
    }
    base.update(overrides)
    return base


def _pool(slugs: list[str]) -> MagicMock:
    mock_pool = MagicMock()
    mock_global_conn = AsyncMock()
    mock_global_conn.fetch.return_value = [{"slug": s} for s in slugs]
    mock_pool.acquire.return_value.__aenter__ = AsyncMock(return_value=mock_global_conn)
    mock_pool.acquire.return_value.__aexit__ = AsyncMock(return_value=False)
    return mock_pool


def _barrer(conn, *, actas=(), firmas=(), renovar_acta=None, renovar_firma=None):
    """Instala pool, tenant y los tres listados (acta, firma personal, constancias)."""

    @asynccontextmanager
    async def fake_acquire_tenant(slug: str):
        yield conn

    stack = ExitStack()
    stack.enter_context(patch("archive.jobs.indice_reconciliation.get_pool", return_value=_pool(["tenant-a"])))
    stack.enter_context(patch("archive.jobs.indice_reconciliation.acquire_tenant", fake_acquire_tenant))
    mocks = {
        "list_acta": stack.enter_context(
            patch(f"{_REPO}.list_worm_renovacion_pending", new=AsyncMock(return_value=list(actas)))
        ),
        "list_firma": stack.enter_context(
            patch(f"{_REPO}.list_firma_personal_renovacion_pending", new=AsyncMock(return_value=list(firmas)))
        ),
        "list_exc": stack.enter_context(
            patch(f"{_REPO}.list_firma_excepcion_renovacion_pending", new=AsyncMock(return_value=[]))
        ),
        "renovar_acta": stack.enter_context(
            patch(f"{_SVC}.renovar_worm_acta", new=renovar_acta or AsyncMock(return_value="renovado"))
        ),
        "renovar_firma": stack.enter_context(
            patch(f"{_SVC}.renovar_worm_firma_personal", new=renovar_firma or AsyncMock(return_value="renovado"))
        ),
    }
    return stack, mocks


@pytest.mark.asyncio
async def test_reconciliar_worm_renovacion_acta_delegates_to_transferencia_service() -> None:
    conn = _mock_conn()
    row = _acta_row(worm_renovacion_intentos=2)

    with patch(f"{_SVC}.renovar_worm_acta", new=AsyncMock(return_value="renovado")) as mock_renovar:
        resultado = await indice_reconciliation._reconciliar_worm_renovacion_acta(conn, "demo", row)

    assert resultado == "renovado"
    mock_renovar.assert_awaited_once_with(
        row["transferencia_id"], row["expediente_id"], intentos_previos=2
    )


@pytest.mark.asyncio
async def test_run_once_worm_renovacion_passes_ct_codes_and_ventana_to_each_repo() -> None:
    conn = _mock_conn()
    conn.fetchval.return_value = True  # todos los locks adquiridos
    stack, m = _barrer(conn)
    with stack:
        await indice_reconciliation.run_once_worm_renovacion()

    esperado = {
        "ventana_dias": settings.worm_renovacion_ventana_dias,
        "ct_codes": list(CT_DISPOSITION_CODES),
        "limit": settings.indice_reconciliation_batch_size,
    }
    m["list_acta"].assert_awaited_once_with(**esperado)
    m["list_firma"].assert_awaited_once_with(**esperado)
    assert m["list_exc"].await_count == 2  # constancias y revocaciones
    # El índice ya no se renueva aquí (ADR-050): ninguna consulta toca `expediente_indice`.
    assert not any("expediente_indice" in str(c.args) for c in conn.fetch.call_args_list)


@pytest.mark.asyncio
async def test_run_once_worm_renovacion_aggregates_acta_and_firma_personal() -> None:
    conn = _mock_conn()
    conn.fetchval.return_value = True
    stack, m = _barrer(conn, actas=[_acta_row()], firmas=[_firma_personal_row()])
    with stack:
        summary = await indice_reconciliation.run_once_worm_renovacion()

    assert summary == {"pendientes_vistos": 2, "renovados": 2, "fallidos": 0, "agotados": 0}
    m["renovar_acta"].assert_awaited_once()
    m["renovar_firma"].assert_awaited_once()


@pytest.mark.asyncio
async def test_run_once_worm_renovacion_isolates_per_item_failure_and_counts_agotado() -> None:
    conn = _mock_conn()
    conn.fetchval.return_value = True
    boom, agotada = _acta_row(), _acta_row()

    async def _renovar(transferencia_id, expediente_id, *, intentos_previos):
        if transferencia_id == boom["transferencia_id"]:
            raise RuntimeError("boom (itest)")
        return "agotado"

    stack, _m = _barrer(
        conn,
        actas=[boom, agotada],
        firmas=[_firma_personal_row()],
        renovar_acta=AsyncMock(side_effect=_renovar),
    )
    with stack:
        summary = await indice_reconciliation.run_once_worm_renovacion()

    assert summary == {"pendientes_vistos": 3, "renovados": 1, "fallidos": 1, "agotados": 1}


@pytest.mark.asyncio
async def test_run_once_worm_renovacion_acta_lock_busy_does_not_block_firmas() -> None:
    """El lock del acta lo sostiene otra instancia: las firmas personales se renuevan igual."""
    conn = _mock_conn()

    async def _lock(sql: str, slug: str) -> bool:
        return "worm_renovacion_acta" not in sql

    conn.fetchval.side_effect = _lock
    stack, m = _barrer(conn, actas=[_acta_row()], firmas=[_firma_personal_row()])
    with stack:
        summary = await indice_reconciliation.run_once_worm_renovacion()

    m["list_acta"].assert_not_awaited()
    assert summary["pendientes_vistos"] == 1 and summary["renovados"] == 1
    unlock_acta = [
        c for c in conn.execute.call_args_list if "worm_renovacion_acta" in c.args[0] and "unlock" in c.args[0]
    ]
    assert unlock_acta == []  # no se libera un lock que no se tomó


@pytest.mark.asyncio
async def test_run_once_worm_renovacion_acquires_and_releases_each_lock() -> None:
    conn = _mock_conn()
    conn.fetchval.return_value = True
    stack, _m = _barrer(conn)
    with stack:
        await indice_reconciliation.run_once_worm_renovacion()

    for eje in ("worm_renovacion_acta", "worm_renovacion_firma_personal", "worm_renovacion_firma_excepcion"):
        unlocks = [c for c in conn.execute.call_args_list if eje + "'" in c.args[0] and "unlock" in c.args[0]]
        assert len(unlocks) == 1, eje
    assert not any("worm_renovacion_indice" in c.args[0] for c in conn.fetchval.call_args_list)
