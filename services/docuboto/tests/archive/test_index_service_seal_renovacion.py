# OrpycaMCP — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
# Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
# Contacto: aurigadl@gmail.com
#
# Software libre: este archivo se distribuye bajo la Licencia Pública General
# Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
# conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
# SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.

"""Renovación del sello del cierre para series de Conservación Total (ADR-050):
`IndexService._resolve_ct_retencion_anios` (total TRD, versión de renovación) y
`IndexService.renovar_sello` (ventana rodante `hoy + total_TRD`).

Todo pure-unit (conexión mockeada). Qué sellos se renuevan (solo los de series CT)
lo decide `run_once_seal_renovacion`, ver `test_indice_reconciliation_seal.py` y,
con Postgres real, `tests/archive/integration/test_worm_renovacion_ct_filter.py`.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from archive.services.index_service import IndexService
from docuboto.core.local_time import local_today

TENANT = "demo"


def _mock_conn() -> AsyncMock:
    conn = AsyncMock()
    conn.execute.return_value = None
    conn.fetch.return_value = []
    conn.fetchrow.return_value = None
    conn.fetchval.return_value = None
    conn.transaction = MagicMock(return_value=AsyncMock())
    return conn


@pytest.mark.asyncio
async def test_renovar_sello_extiende_con_el_total_trd_desde_hoy() -> None:
    conn = _mock_conn()
    index = IndexService(conn, TENANT)
    index._resolve_ct_retencion_anios = AsyncMock(return_value=25)
    seal_id = uuid.uuid4()
    hasta = datetime(2051, 11, 30, tzinfo=UTC)

    with patch("storage.api.renew_seal", new=AsyncMock(return_value=hasta)) as renew:
        renovado = await index.renovar_sello(seal_id, uuid.uuid4())

    assert renovado is True
    kw = renew.await_args.kwargs
    assert kw["seal_id"] == seal_id
    assert kw["retencion_anios"] == 25
    # Ventana rodante: SIEMPRE desde hoy, nunca desde `closed_at` ni una fecha lejana.
    assert kw["fecha_inicio"] == local_today()
    assert kw["tenant_slug"] == TENANT


@pytest.mark.asyncio
async def test_renovar_sello_sin_nada_que_extender_no_es_renovacion() -> None:
    """`renew_seal` devuelve `None` cuando la fecha nueva no supera a la vigente."""
    conn = _mock_conn()
    index = IndexService(conn, TENANT)
    index._resolve_ct_retencion_anios = AsyncMock(return_value=25)

    with patch("storage.api.renew_seal", new=AsyncMock(return_value=None)):
        assert await index.renovar_sello(uuid.uuid4(), uuid.uuid4()) is False


@pytest.mark.asyncio
async def test_renovar_sello_sin_trd_resoluble_no_toca_storage() -> None:
    """Fail-closed: NUNCA se inventa una retención."""
    conn = _mock_conn()
    index = IndexService(conn, TENANT)
    index._resolve_ct_retencion_anios = AsyncMock(return_value=None)

    with patch("storage.api.renew_seal", new=AsyncMock()) as renew:
        assert await index.renovar_sello(uuid.uuid4(), uuid.uuid4()) is False

    renew.assert_not_awaited()


# ---------------------------------------------------------------------------
# `_resolve_ct_retencion_anios` -- total TRD (ambas fases), SIN exigir
# `closed_at` (a diferencia de `_resolve_worm_retention`, la ventana rodante
# de renovación siempre usa `fecha_inicio=hoy`).
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_resolve_ct_retencion_anios_sums_gestion_and_central_years() -> None:
    from tests.archive.conftest import make_expediente_record, make_trd_serie_record

    conn = _mock_conn()
    index = IndexService(conn, TENANT)
    serie_id = uuid.uuid4()
    expediente_id = uuid.uuid4()
    conn.fetchrow.side_effect = [
        make_expediente_record(exp_id=expediente_id, trd_serie_id=serie_id, exp_status="closed"),
        make_trd_serie_record(serie_id=serie_id, archivo_gestion_years=10, archivo_central_years=15),
    ]

    assert await index._resolve_ct_retencion_anios(expediente_id) == 25


@pytest.mark.asyncio
async def test_resolve_ct_retencion_anios_none_when_total_out_of_range() -> None:
    """Total fuera de `[1, 100]` (mismo piso/techo que `total_trd_years`) --
    fail-closed, NUNCA renueva con un total inválido."""
    from tests.archive.conftest import make_expediente_record, make_trd_serie_record

    conn = _mock_conn()
    index = IndexService(conn, TENANT)
    serie_id = uuid.uuid4()
    expediente_id = uuid.uuid4()
    conn.fetchrow.side_effect = [
        make_expediente_record(exp_id=expediente_id, trd_serie_id=serie_id, exp_status="closed"),
        make_trd_serie_record(serie_id=serie_id, archivo_gestion_years=60, archivo_central_years=60),
    ]

    assert await index._resolve_ct_retencion_anios(expediente_id) is None
