# OrpycaMCP — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
# Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
# Contacto: aurigadl@gmail.com
#
# Software libre: este archivo se distribuye bajo la Licencia Pública General
# Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
# conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
# SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.


"""Barrida `run_once_transfer_seal_request` (ADR-050): repite con backoff el sello del acta
de transferencia (`transfer_received`) y de los actos con fila en
`transferencia_seal_request` (firma personal, constancia, revocación) que el disparo
post-commit no pudo pedir.

Pure-unit (pool y conexiones dobladas, los métodos `sellar_*` del servicio doblados). Aquí
se prueba el CABLEADO de la barrida: lock PROPIO (`transfer_seal_request`, distinto de los
de las otras fases), aislamiento de fallos por tenant y por acto, y el resumen. Lo que hace
cada `sellar_*` está en `test_transferencia_service_seal.py`, `test_firma_personal_seal.py`
y `test_constancia_seal.py`; la forma real del SQL, en las pruebas de integración.
"""

from __future__ import annotations

import uuid
from contextlib import asynccontextmanager
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from archive.jobs import indice_reconciliation

_SVC = "archive.jobs.indice_reconciliation.TransferenciaService"
_REPO = "archive.jobs.indice_reconciliation.TransferenciaRepository"


def _mock_conn(*, lock: bool = True) -> AsyncMock:
    conn = AsyncMock()
    conn.execute.return_value = None
    conn.fetch.return_value = []
    conn.fetchrow.return_value = None
    conn.fetchval.return_value = lock
    conn.transaction = MagicMock(return_value=AsyncMock())
    return conn


def _pool(slugs: list[str]) -> MagicMock:
    pool = MagicMock()
    global_conn = AsyncMock()
    global_conn.fetch.return_value = [{"slug": s} for s in slugs]
    pool.acquire.return_value.__aenter__ = AsyncMock(return_value=global_conn)
    pool.acquire.return_value.__aexit__ = AsyncMock(return_value=False)
    return pool


def _acto(event: str = "transfer_exception", owner_type: str = "acto", owner_id: str | None = None):
    return {"event": event, "owner_type": owner_type, "owner_id": owner_id or str(uuid.uuid4())}


def _parches(conns: dict, *, actas=(), actos=(), sellar_acta=None, sellar_acto=None):
    @asynccontextmanager
    async def fake_acquire_tenant(slug: str):
        c = conns[slug]
        if isinstance(c, Exception):
            raise c
        yield c

    return (
        patch("archive.jobs.indice_reconciliation.get_pool", return_value=_pool(list(conns))),
        patch("archive.jobs.indice_reconciliation.acquire_tenant", fake_acquire_tenant),
        patch(f"{_REPO}.list_acta_seal_request_pending", new=AsyncMock(return_value=list(actas))),
        patch(f"{_REPO}.list_seal_request_pending", new=AsyncMock(return_value=list(actos))),
        patch(f"{_SVC}.sellar_acta", new=sellar_acta or AsyncMock(return_value="pedido")),
        patch(f"{_SVC}.sellar_acto_transferencia", new=sellar_acto or AsyncMock(return_value="pedido")),
    )


async def _correr(parches) -> dict:
    p0, p1, p2, p3, p4, p5 = parches
    with p0, p1, p2, p3, p4 as acta, p5 as acto:
        resumen = await indice_reconciliation.run_once_transfer_seal_request()
    return {"resumen": resumen, "acta": acta, "acto": acto}


@pytest.mark.asyncio
async def test_usa_su_propio_namespace_de_advisory_lock_y_lo_suelta() -> None:
    conn = _mock_conn()
    out = await _correr(_parches({"tenant-a": conn}, actas=[{"transferencia_id": uuid.uuid4()}]))

    assert out["resumen"]["pedidos"] == 1
    locks = [c for c in conn.fetchval.call_args_list if "pg_try_advisory_lock" in c.args[0]]
    unlocks = [c for c in conn.execute.call_args_list if "pg_advisory_unlock" in c.args[0]]
    assert len(locks) == 1 and len(unlocks) == 1
    assert locks[0].args[1] == "orpycamcp:archive:transfer_seal_request"
    assert unlocks[0].args[1] == "orpycamcp:archive:transfer_seal_request"
    assert locks[0].args[2] == unlocks[0].args[2] == "tenant-a"


@pytest.mark.asyncio
async def test_delega_actas_y_actos_con_origen_reconciliation_y_sin_actor() -> None:
    tid = uuid.uuid4()
    acto = _acto("transfer_signature", "transferencia", f"{uuid.uuid4()}:entrega")
    out = await _correr(
        _parches({"tenant-a": _mock_conn()}, actas=[{"transferencia_id": tid}], actos=[acto])
    )

    out["acta"].assert_awaited_once_with(tid, actor_id=None, origen="reconciliation")
    out["acto"].assert_awaited_once_with(
        acto["event"], acto["owner_type"], acto["owner_id"], actor_id=None, origen="reconciliation"
    )
    assert out["resumen"] == {"pendientes_vistos": 2, "pedidos": 2, "fallidos": 0, "agotados": 0}


@pytest.mark.asyncio
async def test_lista_con_el_tamano_de_lote_configurado() -> None:
    p0, p1, p2, p3, p4, p5 = _parches({"tenant-a": _mock_conn()})
    with p0, p1, p2 as actas, p3 as actos, p4, p5:
        await indice_reconciliation.run_once_transfer_seal_request()
    lote = indice_reconciliation.settings.indice_reconciliation_batch_size
    actas.assert_awaited_once_with(lote)
    actos.assert_awaited_once_with(lote)


@pytest.mark.asyncio
async def test_agrega_entre_tenants_y_respeta_el_lock_ocupado() -> None:
    conn_b = _mock_conn(lock=False)  # otra réplica ya barre tenant-b
    out = await _correr(
        _parches(
            {"tenant-a": _mock_conn(), "tenant-b": conn_b},
            actas=[{"transferencia_id": uuid.uuid4()}],
            actos=[_acto()],
        )
    )
    # Solo tenant-a barrió: 1 acta + 1 acto.
    assert out["resumen"] == {"pendientes_vistos": 2, "pedidos": 2, "fallidos": 0, "agotados": 0}
    assert not [c for c in conn_b.execute.call_args_list if "pg_advisory_unlock" in c.args[0]]


@pytest.mark.asyncio
async def test_cuenta_cada_resultado_por_separado() -> None:
    sellar_acto = AsyncMock(side_effect=["pedido", "agotado", "pendiente", "omitido"])
    out = await _correr(
        _parches(
            {"tenant-a": _mock_conn()}, actos=[_acto() for _ in range(4)], sellar_acto=sellar_acto
        )
    )
    assert out["resumen"] == {"pendientes_vistos": 4, "pedidos": 1, "fallidos": 1, "agotados": 1}


@pytest.mark.asyncio
async def test_un_tenant_caido_no_impide_los_siguientes() -> None:
    out = await _correr(
        _parches(
            {"tenant-caido": RuntimeError("Postgres inalcanzable"), "tenant-a": _mock_conn()},
            actas=[{"transferencia_id": uuid.uuid4()}],
        )
    )
    assert out["resumen"]["pedidos"] == 1
    out["acta"].assert_awaited_once()


@pytest.mark.asyncio
async def test_un_fallo_a_mitad_de_barrida_suelta_el_lock() -> None:
    """Un `sellar_*` que lanzara (no debería: es best-effort) corta ESE tenant, pero el lock
    se suelta y el resto de tenants sigue."""
    conn_a, conn_b = _mock_conn(), _mock_conn()
    sellar_acta = AsyncMock(side_effect=[RuntimeError("boom"), "pedido"])
    out = await _correr(
        _parches(
            {"tenant-a": conn_a, "tenant-b": conn_b},
            actas=[{"transferencia_id": uuid.uuid4()}],
            sellar_acta=sellar_acta,
        )
    )
    assert [c for c in conn_a.execute.call_args_list if "pg_advisory_unlock" in c.args[0]]
    assert out["resumen"]["pedidos"] == 1
