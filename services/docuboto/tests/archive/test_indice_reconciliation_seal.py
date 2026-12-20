# OrpycaMCP — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
# Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
# Contacto: aurigadl@gmail.com
#
# Software libre: este archivo se distribuye bajo la Licencia Pública General
# Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
# conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
# SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.

"""Fases del sello del cierre (ADR-050) en la reconciliación:
`run_once_seal_request`/`_reconciliar_seal_request` (pide el sello de los índices
firmados que aún no lo tienen) y `run_once_seal_renovacion` (renueva solo los sellos
de series de Conservación Total).

Pure-unit (pool/conexiones mockeados, `IndexService.sellar_expediente`/`renovar_sello`
mockeados). La petición en sí está cubierta en `test_index_service_seal.py` (unit) y
`tests/archive/integration/test_indice_seal_atomicity.py` (Postgres real); aquí solo se
prueba que el job BARRE, aísla fallos, respeta el advisory lock y agrega el resumen.
"""

from __future__ import annotations

import uuid
from contextlib import asynccontextmanager
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from archive.jobs import indice_reconciliation


def _mock_conn() -> AsyncMock:
    conn = AsyncMock()
    conn.execute.return_value = None
    conn.fetch.return_value = []
    conn.fetchrow.return_value = None
    conn.fetchval.return_value = None
    conn.transaction = MagicMock(return_value=AsyncMock())
    return conn


def _seal_pending_row(**overrides) -> dict:
    base = {
        "id": uuid.uuid4(),
        "expediente_id": uuid.uuid4(),
        "firmado_file_id": uuid.uuid4(),
        "seal_request_intentos": 0,
        "seal_request_agotado": False,
        "seal_request_ultimo_error": None,
        "expediente_code": "EXP-A-0001",
    }
    base.update(overrides)
    return base


@pytest.mark.asyncio
async def test_reconciliar_seal_request_delegates_to_index_service() -> None:
    conn = _mock_conn()
    row = _seal_pending_row()

    with patch(
        "archive.jobs.indice_reconciliation.IndexService.sellar_expediente",
        new=AsyncMock(return_value="pedido"),
    ) as mock_sellar:
        resultado = await indice_reconciliation._reconciliar_seal_request(conn, "demo", row)

    assert resultado == "pedido"
    mock_sellar.assert_awaited_once_with(
        row["expediente_id"], row["id"], actor_id=None, origen="reconciliation"
    )


@pytest.mark.asyncio
async def test_run_once_seal_request_aggregates_across_tenants_and_respects_advisory_lock() -> None:
    mock_pool = MagicMock()
    mock_global_conn = AsyncMock()
    mock_global_conn.fetch.return_value = [{"slug": "tenant-a"}, {"slug": "tenant-b"}]
    mock_pool.acquire.return_value.__aenter__ = AsyncMock(return_value=mock_global_conn)
    mock_pool.acquire.return_value.__aexit__ = AsyncMock(return_value=False)

    conn_a = _mock_conn()
    conn_a.fetchval.return_value = True  # pg_try_advisory_lock -> adquirido
    row_a = _seal_pending_row()
    conn_a.fetch.return_value = [row_a]

    conn_b = _mock_conn()
    conn_b.fetchval.return_value = False  # otra instancia ya sostiene el lock

    conns = {"tenant-a": conn_a, "tenant-b": conn_b}

    @asynccontextmanager
    async def fake_acquire_tenant(slug: str):
        yield conns[slug]

    with (
        patch("archive.jobs.indice_reconciliation.get_pool", return_value=mock_pool),
        patch("archive.jobs.indice_reconciliation.acquire_tenant", fake_acquire_tenant),
        patch(
            "archive.jobs.indice_reconciliation.IndexService.sellar_expediente",
            new=AsyncMock(return_value="pedido"),
        ),
    ):
        summary = await indice_reconciliation.run_once_seal_request()

    assert summary["pendientes_vistos"] == 1
    assert summary["pedidos"] == 1
    assert summary["fallidos"] == 0
    assert summary["agotados"] == 0
    conn_b.fetch.assert_not_called()


@pytest.mark.asyncio
async def test_run_once_seal_request_isolates_per_index_failure() -> None:
    """Un índice que revienta con una excepción inesperada NO aborta la
    barrida del resto del batch de ese tenant."""
    mock_pool = MagicMock()
    mock_global_conn = AsyncMock()
    mock_global_conn.fetch.return_value = [{"slug": "tenant-a"}]
    mock_pool.acquire.return_value.__aenter__ = AsyncMock(return_value=mock_global_conn)
    mock_pool.acquire.return_value.__aexit__ = AsyncMock(return_value=False)

    conn_a = _mock_conn()
    conn_a.fetchval.return_value = True
    row_boom = _seal_pending_row(expediente_code="EXP-A-BOOM")
    row_ok = _seal_pending_row(expediente_code="EXP-A-OK")
    conn_a.fetch.return_value = [row_boom, row_ok]

    @asynccontextmanager
    async def fake_acquire_tenant(slug: str):
        yield conn_a

    async def _side_effect(expediente_id, indice_id, *, actor_id, origen):
        if indice_id == row_boom["id"]:
            raise RuntimeError("boom (itest)")
        return "pedido"

    with (
        patch("archive.jobs.indice_reconciliation.get_pool", return_value=mock_pool),
        patch("archive.jobs.indice_reconciliation.acquire_tenant", fake_acquire_tenant),
        patch(
            "archive.jobs.indice_reconciliation.IndexService.sellar_expediente",
            new=AsyncMock(side_effect=_side_effect),
        ),
    ):
        summary = await indice_reconciliation.run_once_seal_request()

    assert summary["pendientes_vistos"] == 2
    assert summary["pedidos"] == 1
    assert summary["fallidos"] == 1


@pytest.mark.asyncio
async def test_run_once_seal_request_counts_agotado_outcome() -> None:
    mock_pool = MagicMock()
    mock_global_conn = AsyncMock()
    mock_global_conn.fetch.return_value = [{"slug": "tenant-a"}]
    mock_pool.acquire.return_value.__aenter__ = AsyncMock(return_value=mock_global_conn)
    mock_pool.acquire.return_value.__aexit__ = AsyncMock(return_value=False)

    conn_a = _mock_conn()
    conn_a.fetchval.return_value = True
    row = _seal_pending_row(seal_request_intentos=7, seal_request_agotado=False)
    conn_a.fetch.return_value = [row]

    @asynccontextmanager
    async def fake_acquire_tenant(slug: str):
        yield conn_a

    with (
        patch("archive.jobs.indice_reconciliation.get_pool", return_value=mock_pool),
        patch("archive.jobs.indice_reconciliation.acquire_tenant", fake_acquire_tenant),
        patch(
            "archive.jobs.indice_reconciliation.IndexService.sellar_expediente",
            new=AsyncMock(return_value="agotado"),
        ),
    ):
        summary = await indice_reconciliation.run_once_seal_request()

    assert summary["agotados"] == 1
    assert summary["pedidos"] == 0
    assert summary["fallidos"] == 0


@pytest.mark.asyncio
async def test_run_once_seal_request_lists_only_eligible_rows_and_releases_the_lock() -> None:
    """La consulta es la de los índices 'firmado' sin sello pedido, no agotados y con el
    backoff cumplido; el lock propio se libera aunque la barrida termine bien."""
    mock_pool = MagicMock()
    mock_global_conn = AsyncMock()
    mock_global_conn.fetch.return_value = [{"slug": "tenant-a"}]
    mock_pool.acquire.return_value.__aenter__ = AsyncMock(return_value=mock_global_conn)
    mock_pool.acquire.return_value.__aexit__ = AsyncMock(return_value=False)

    conn_a = _mock_conn()
    conn_a.fetchval.return_value = True

    @asynccontextmanager
    async def fake_acquire_tenant(slug: str):
        yield conn_a

    with (
        patch("archive.jobs.indice_reconciliation.get_pool", return_value=mock_pool),
        patch("archive.jobs.indice_reconciliation.acquire_tenant", fake_acquire_tenant),
    ):
        summary = await indice_reconciliation.run_once_seal_request()

    assert summary["pendientes_vistos"] == 0
    sql = conn_a.fetch.await_args.args[0]
    assert "ei.estado = 'firmado'" in sql
    assert "ei.seal_requested_at IS NULL" in sql
    assert "ei.seal_request_agotado = FALSE" in sql
    assert "seal_request_proximo_at <= now()" in sql
    assert "seal_request" in conn_a.fetchval.await_args.args[0]
    unlocks = [c for c in conn_a.execute.call_args_list if "pg_advisory_unlock" in c.args[0]]
    assert len(unlocks) == 1 and "seal_request" in unlocks[0].args[0]


# ---------------------------------------------------------------------------
# run_once_seal_renovacion — solo series de Conservación Total
# ---------------------------------------------------------------------------


def _pool_con(slugs: list[str]) -> MagicMock:
    mock_pool = MagicMock()
    mock_global_conn = AsyncMock()
    mock_global_conn.fetch.return_value = [{"slug": s} for s in slugs]
    mock_pool.acquire.return_value.__aenter__ = AsyncMock(return_value=mock_global_conn)
    mock_pool.acquire.return_value.__aexit__ = AsyncMock(return_value=False)
    return mock_pool


@pytest.mark.asyncio
async def test_run_once_seal_renovacion_renews_only_ct_series_seals() -> None:
    exp_ct, exp_e = uuid.uuid4(), uuid.uuid4()
    # Cualquier sello con expediente: el cierre, el acta de su transferencia, una
    # renovación LTA. El filtro es la serie del expediente, no el evento.
    sello_ct = {"id": uuid.uuid4(), "event": "expediente_closed", "owner_type": "expediente",
                "owner_id": str(exp_ct), "expediente_id": str(exp_ct), "retain_until": None}
    sello_acta_ct = {"id": uuid.uuid4(), "event": "transfer_received", "owner_type": "transferencia",
                     "owner_id": str(uuid.uuid4()), "expediente_id": str(exp_ct), "retain_until": None}
    sello_e = {"id": uuid.uuid4(), "event": "expediente_closed", "owner_type": "expediente",
               "owner_id": str(exp_e), "expediente_id": str(exp_e), "retain_until": None}
    conn_a = _mock_conn()
    # `IndexRepository.ct_expedientes`: solo el primero es de serie CT.
    conn_a.fetch.return_value = [{"id": str(exp_ct)}]

    @asynccontextmanager
    async def fake_acquire_tenant(slug: str):
        yield conn_a

    with (
        patch("archive.jobs.indice_reconciliation.get_pool", return_value=_pool_con(["tenant-a"])),
        patch("archive.jobs.indice_reconciliation.acquire_tenant", fake_acquire_tenant),
        patch(
            "storage.api.list_seals_expiring",
            new=AsyncMock(return_value=[sello_ct, sello_acta_ct, sello_e]),
        ) as expiring,
        patch(
            "archive.jobs.indice_reconciliation.IndexService.renovar_sello",
            new=AsyncMock(return_value=True),
        ) as renovar,
    ):
        summary = await indice_reconciliation.run_once_seal_renovacion()

    assert summary == {"vistos": 2, "renovados": 2, "fallidos": 0}
    assert [c.args for c in renovar.await_args_list] == [
        (sello_ct["id"], exp_ct),
        (sello_acta_ct["id"], exp_ct),
    ]
    kw = expiring.await_args.kwargs
    assert "owner_type" not in kw
    assert kw["within_days"] == indice_reconciliation.settings.seal_renewal_window_days
    # El filtro CT se pide con los códigos de conservación total y los dueños listados.
    args = conn_a.fetch.await_args.args
    assert set(args[1]) == {str(exp_ct), str(exp_e)}
    assert set(args[2]) == set(indice_reconciliation.CT_DISPOSITION_CODES)


@pytest.mark.asyncio
async def test_run_once_seal_renovacion_without_expiring_seals_does_not_open_the_tenant() -> None:
    abiertos: list[str] = []

    @asynccontextmanager
    async def fake_acquire_tenant(slug: str):
        abiertos.append(slug)
        yield _mock_conn()

    with (
        patch("archive.jobs.indice_reconciliation.get_pool", return_value=_pool_con(["tenant-a"])),
        patch("archive.jobs.indice_reconciliation.acquire_tenant", fake_acquire_tenant),
        patch("storage.api.list_seals_expiring", new=AsyncMock(return_value=[])),
    ):
        summary = await indice_reconciliation.run_once_seal_renovacion()

    assert summary == {"vistos": 0, "renovados": 0, "fallidos": 0}
    assert abiertos == []


@pytest.mark.asyncio
async def test_run_once_seal_renovacion_isolates_failures_per_seal_and_per_tenant() -> None:
    exp_boom, exp_ok = uuid.uuid4(), uuid.uuid4()
    sellos = [
        {"id": uuid.uuid4(), "event": "expediente_closed", "expediente_id": str(exp_boom),
         "retain_until": None},
        {"id": uuid.uuid4(), "event": "transfer_signature", "expediente_id": str(exp_ok),
         "retain_until": None},
    ]
    conn_a = _mock_conn()
    conn_a.fetch.return_value = [{"id": str(exp_boom)}, {"id": str(exp_ok)}]

    @asynccontextmanager
    async def fake_acquire_tenant(slug: str):
        yield conn_a

    async def _renovar(seal_id, expediente_id):
        if expediente_id == exp_boom:
            raise RuntimeError("boom (itest)")
        return False  # nada que extender: no cuenta como renovado

    async def _expiring(*, tenant_slug, **_kw):
        if tenant_slug == "tenant-caido":
            raise RuntimeError("storage caído")
        return sellos

    with (
        patch(
            "archive.jobs.indice_reconciliation.get_pool",
            return_value=_pool_con(["tenant-caido", "tenant-a"]),
        ),
        patch("archive.jobs.indice_reconciliation.acquire_tenant", fake_acquire_tenant),
        patch("storage.api.list_seals_expiring", new=AsyncMock(side_effect=_expiring)),
        patch(
            "archive.jobs.indice_reconciliation.IndexService.renovar_sello",
            new=AsyncMock(side_effect=_renovar),
        ),
    ):
        summary = await indice_reconciliation.run_once_seal_renovacion()

    assert summary == {"vistos": 2, "renovados": 0, "fallidos": 1}
