# OrpycaMCP — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
# Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
# Contacto: aurigadl@gmail.com
#
# Software libre: este archivo se distribuye bajo la Licencia Pública General
# Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
# conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
# SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.

"""Reconciliación de los sellos de la ELIMINACIÓN (ADR-050, AREA-06-02):
`run_once_elimination_seal_request`.

El acta de eliminación firmada pide su sello `elimination_act_signed` best-effort tras la
firma, y el lote ejecutado el de sus lápidas (`elimination_executed`). Como
`ejecutar_lote_eliminacion` exige el sello del acta ya `sealed`, un acta firmada sin sello
pedido y sin barrida bloquearía la destrucción para siempre.

Lo que se prueba, con el servicio REAL detrás del job (solo storage y la base están
doblados): que la barrida alcanza las dos clases de fila pendiente, que pide con el dueño
`lote`, que el listado excluye lo que no debe tocar (backoff, agotado, ya pedido), que un
fallo se aísla por fila y por entidad, y cómo cuenta cada desenlace.
"""

from __future__ import annotations

import uuid
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from archive.jobs import indice_reconciliation
from archive.services.archive_service import ArchiveService
from storage.api import SealInvalidError, SealRequestOutcome
from tests.archive.test_eliminacion_acta import LOTE, _acta_row, _lote_row

LOTE_EJECUTADO = uuid.uuid4()


def _lote_ejecutado(**extra) -> dict:
    return {
        **_lote_row(estado="ejecutado"),
        "id": LOTE_EJECUTADO,
        "ejecutado_at": datetime(2026, 9, 10, tzinfo=UTC),
        "tombstones_file_id": uuid.uuid4(),
        "tombstones_seal_requested_at": None,
        "tombstones_seal_request_intentos": 0,
        **extra,
    }


def _conn(
    *,
    actas: list[dict] | None = None,
    lapidas: list[dict] | None = None,
    acta: dict | None = None,
    lote: dict | None = None,
) -> AsyncMock:
    """La base de un tenant: los dos listados de pendientes y las lecturas del servicio."""
    conn = AsyncMock()
    conn.execute.return_value = "UPDATE 1"
    conn.fetchval.return_value = True  # el advisory lock se adquiere
    conn.transaction = MagicMock(return_value=AsyncMock())

    async def _fetch(sql, *args):
        if "FROM eliminacion_acta_firma" in sql:
            return list(actas or [])
        if "FROM eliminacion_lotes" in sql:
            return list(lapidas or [])
        return []

    async def _fetchrow(sql, *args):
        if "FROM eliminacion_acta a" in sql:
            return acta
        if "FROM eliminacion_lotes" in sql:
            return lote
        return None

    conn.fetch.side_effect = _fetch
    conn.fetchrow.side_effect = _fetchrow
    return conn


def _pool(slugs: list[str]) -> MagicMock:
    pool = MagicMock()
    global_conn = AsyncMock()
    global_conn.fetch.return_value = [{"slug": s} for s in slugs]
    pool.acquire.return_value.__aenter__ = AsyncMock(return_value=global_conn)
    pool.acquire.return_value.__aexit__ = AsyncMock(return_value=False)
    return pool


def _barrer(conns: dict[str, AsyncMock | Exception]):
    """Parchea pool y `acquire_tenant`: cada slug recibe su conexión, o lanza."""

    @asynccontextmanager
    async def _adquirir(slug: str):
        c = conns[slug]
        if isinstance(c, Exception):
            raise c
        yield c

    return (
        patch("archive.jobs.indice_reconciliation.get_pool", return_value=_pool(list(conns))),
        patch("archive.jobs.indice_reconciliation.acquire_tenant", _adquirir),
    )


def _sello(outcome=None, *, error: Exception | None = None):
    mock = AsyncMock(side_effect=error) if error is not None else AsyncMock(return_value=outcome)
    return patch("storage.api.seal", mock)


@pytest.mark.asyncio
async def test_la_barrida_pide_el_sello_del_acta_firmada_sin_sello() -> None:
    conn = _conn(
        actas=[{"lote_id": LOTE}], acta=_acta_row(firma_estado="firmado"), lote=_lote_row()
    )
    p_pool, p_acquire = _barrer({"demo": conn})

    with p_pool, p_acquire, _sello(SealRequestOutcome(uuid.uuid4(), "pending", True)) as pedir:
        resumen = await indice_reconciliation.run_once_elimination_seal_request()

    assert resumen == {"pendientes_vistos": 1, "pedidos": 1, "fallidos": 0, "agotados": 0}
    kwargs = pedir.await_args.kwargs
    assert kwargs["event"] == "elimination_act_signed"
    assert kwargs["owner_type"] == "lote"
    assert kwargs["owner_id"] == str(LOTE)
    # Atribuida al principal de sistema, no a una persona.
    from archive.core.constants import SYSTEM_RECONCILER_ID

    assert kwargs["requested_by"] == str(SYSTEM_RECONCILER_ID)
    # Y con su propio namespace de advisory lock.
    lock = next(
        c for c in conn.fetchval.call_args_list if c.args and "pg_try_advisory_lock" in c.args[0]
    )
    assert lock.args[1] == "orpycamcp:archive:elimination_seal_request"


@pytest.mark.asyncio
async def test_la_barrida_pide_el_sello_de_las_lapidas_del_lote_ejecutado() -> None:
    lote = _lote_ejecutado()
    conn = _conn(lapidas=[{"lote_id": LOTE_EJECUTADO}], lote=lote)
    p_pool, p_acquire = _barrer({"demo": conn})

    with p_pool, p_acquire, _sello(SealRequestOutcome(uuid.uuid4(), "pending", True)) as pedir:
        resumen = await indice_reconciliation.run_once_elimination_seal_request()

    assert resumen["pedidos"] == 1
    kwargs = pedir.await_args.kwargs
    assert kwargs["event"] == "elimination_executed"
    assert kwargs["owner_id"] == str(LOTE_EJECUTADO)
    [artefacto] = kwargs["artifacts"]
    assert artefacto.role == "tombstones"
    assert artefacto.file_id == lote["tombstones_file_id"]


@pytest.mark.asyncio
async def test_los_listados_excluyen_lo_que_no_hay_que_pedir() -> None:
    """El SQL EMITIDO: solo actas 'firmado' / lotes 'ejecutado', sin sello pedido, no
    agotados y con el backoff cumplido. Sin la condición del backoff, la barrida
    martillearía un almacén que rechaza en cada ciclo."""
    conn = _conn()
    p_pool, p_acquire = _barrer({"demo": conn})

    with p_pool, p_acquire, _sello(SealRequestOutcome(uuid.uuid4(), "pending", True)) as pedir:
        resumen = await indice_reconciliation.run_once_elimination_seal_request()

    assert resumen["pendientes_vistos"] == 0
    pedir.assert_not_awaited()
    sqls = [c.args[0] for c in conn.fetch.await_args_list]
    acta_sql = next(s for s in sqls if "FROM eliminacion_acta_firma" in s)
    assert "estado = 'firmado'" in acta_sql
    assert "seal_requested_at IS NULL" in acta_sql
    assert "seal_request_agotado = FALSE" in acta_sql
    assert "seal_request_proximo_at <= now()" in acta_sql
    lapidas_sql = next(s for s in sqls if "FROM eliminacion_lotes" in s)
    assert "estado = 'ejecutado'" in lapidas_sql
    assert "tombstones_seal_requested_at IS NULL" in lapidas_sql
    assert "tombstones_seal_request_agotado = FALSE" in lapidas_sql
    assert "tombstones_seal_request_proximo_at <= now()" in lapidas_sql


@pytest.mark.asyncio
async def test_un_rechazo_programa_el_reintento_y_no_aborta_la_barrida() -> None:
    otra = uuid.uuid4()
    conn = _conn(
        actas=[{"lote_id": LOTE}, {"lote_id": otra}],
        acta=_acta_row(firma_estado="firmado"),
        lote=_lote_row(),
    )
    p_pool, p_acquire = _barrer({"demo": conn})

    with p_pool, p_acquire, _sello(error=SealInvalidError("archivo inexistente")) as pedir:
        resumen = await indice_reconciliation.run_once_elimination_seal_request()

    assert resumen["pendientes_vistos"] == 2
    assert resumen["fallidos"] == 2
    assert pedir.await_count == 2
    # Cada fallo dejó su reintento programado (no un NULL sin dueño).
    programados = [
        c.args
        for c in conn.execute.call_args_list
        if c.args and isinstance(c.args[0], str) and "seal_request_proximo_at = $3" in c.args[0]
    ]
    assert len(programados) == 2
    assert {a[1] for a in programados} == {LOTE, otra}
    assert all(a[2] == "sello_invalido" and a[3] is not None and a[4] is False for a in programados)


@pytest.mark.asyncio
async def test_cuenta_cada_desenlace_por_separado() -> None:
    """`pedido`, `agotado`, `pendiente` (fallido) y `omitido` (visto, sin más)."""
    conn = _conn(
        actas=[{"lote_id": uuid.uuid4()}, {"lote_id": uuid.uuid4()}],
        lapidas=[{"lote_id": uuid.uuid4()}, {"lote_id": uuid.uuid4()}],
    )
    p_pool, p_acquire = _barrer({"demo": conn})

    with (
        p_pool,
        p_acquire,
        patch.object(
            ArchiveService, "sellar_acta_eliminacion", AsyncMock(side_effect=["pedido", "agotado"])
        ),
        patch.object(
            ArchiveService, "sellar_lapidas", AsyncMock(side_effect=["pendiente", "omitido"])
        ),
    ):
        resumen = await indice_reconciliation.run_once_elimination_seal_request()

    assert resumen == {"pendientes_vistos": 4, "pedidos": 1, "fallidos": 1, "agotados": 1}


@pytest.mark.asyncio
async def test_el_fallo_de_una_entidad_no_impide_barrer_las_demas() -> None:
    conn = _conn(
        actas=[{"lote_id": LOTE}], acta=_acta_row(firma_estado="firmado"), lote=_lote_row()
    )
    p_pool, p_acquire = _barrer({"rota": RuntimeError("sin base"), "demo": conn})

    with p_pool, p_acquire, _sello(SealRequestOutcome(uuid.uuid4(), "pending", True)) as pedir:
        resumen = await indice_reconciliation.run_once_elimination_seal_request()

    assert resumen["pedidos"] == 1
    pedir.assert_awaited_once()


@pytest.mark.asyncio
async def test_sin_el_lock_la_entidad_se_omite() -> None:
    """Otra réplica ya barre esta entidad: no se lista nada ni se pide nada."""
    conn = _conn(
        actas=[{"lote_id": LOTE}], acta=_acta_row(firma_estado="firmado"), lote=_lote_row()
    )
    conn.fetchval.return_value = False
    p_pool, p_acquire = _barrer({"demo": conn})

    with p_pool, p_acquire, _sello(SealRequestOutcome(uuid.uuid4(), "pending", True)) as pedir:
        resumen = await indice_reconciliation.run_once_elimination_seal_request()

    assert resumen["pendientes_vistos"] == 0
    pedir.assert_not_awaited()
    conn.fetch.assert_not_awaited()
