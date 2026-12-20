# OrpycaMCP — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
# Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
# Contacto: aurigadl@gmail.com
#
# Software libre: este archivo se distribuye bajo la Licencia Pública General
# Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
# conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
# SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.

"""Petición del sello del cierre (ADR-050) contra Postgres REAL: atomicidad
marca<->asiento de `IndexService.sellar_expediente` (commit conjunto, rollback
conjunto ante un fallo tras `audit.append`), idempotencia bajo dos llamadas reales
(secuenciales y concurrentes) sobre el MISMO índice, derivación de retención
fail-closed contra datos TRD reales, y el filtro SQL de
`IndexRepository.list_seal_request_pending` (backoff/agotamiento).

Compromiso (igual que el resto de este directorio): `storage_api.seal` se
monkeypatchea a un `SealRequestOutcome` fijo. Lo que este tier prueba es el tramo
100%-DB de archive (UPDATE + INSERT audit_log atómicos, WHERE de idempotencia,
derivación TRD); el registro real del sello lo cubre
`tests/storage/integration/test_seal_real_sql.py`.

Seed: el índice se marca 'firmado' con un UPDATE directo (mismo atajo que
`test_atomicity.py`/`test_indice_reconciliation_atomicity.py` usan para no
depender de signature-service real) — `ArchiveService.close_expediente(...,
actor_id=None)` deja el índice 'pendiente_firma' (motivo='sin_actor_id'),
y este seed lo promueve a 'firmado' directamente.
"""

from __future__ import annotations

import asyncio
import uuid
from unittest.mock import AsyncMock, patch

import asyncpg
import pytest
from orpycamcp_common import audit
from orpycamcp_common.database import tenant_schema

from archive.repositories.index_repository import IndexRepository
from archive.schemas.archive import ExpedienteCreate, TrdSerieCreate
from archive.services.archive_service import ArchiveService
from archive.services.index_service import IndexService
from storage.api import SealRequestOutcome

from .conftest import DSN, convalidate_for_test


async def _seed_expediente_firmado(
    conn: asyncpg.Connection,
    slug: str,
    name: str,
    *,
    archivo_gestion_years: int = 5,
    archivo_central_years: int = 5,
) -> tuple[uuid.UUID, asyncpg.Record]:
    """Expediente 'closed' con una serie TRD real (retención declarada por
    parámetro) y su índice vigente promovido a 'firmado' directamente (sin
    signature-service real, ver docstring del módulo). Devuelve
    ``(expediente_id, indice_row)``."""
    schema = tenant_schema(slug)
    archive = ArchiveService(conn, slug)
    serie = await archive.create_trd_serie(
        TrdSerieCreate(
            code=f"WRM{uuid.uuid4().hex[:6]}",
            name="itest serie sello",
            # C-4/C6: las dos fases son obligatorias (no hay TRD «sin retención declarada»
            # con NULL); el escenario fail-closed es retención TOTAL 0 (0 + 0).
            archivo_gestion_years=archivo_gestion_years,
            archivo_central_years=archivo_central_years,
        ),
        actor=None,
    )
    # ADR-025 (Increment 1): 'borrador' (DEFAULT nuevo) no gobierna ningún
    # cierre (D5) -- este helper cierra el expediente unas líneas más abajo,
    # así que la serie necesita quedar vigente. 'migrada' es el atajo de
    # test correcto (D6), nunca 'convalidada' (no hay acto real).
    await convalidate_for_test(conn, serie.id)
    created = await archive.create_expediente(
        payload=ExpedienteCreate(name=name, nivel_seguridad=1, trd_serie_id=serie.id),
        opened_by=None,
    )
    await archive.close_expediente(created.id)  # actor_id=None -> índice 'pendiente_firma'

    file_id = uuid.uuid4()
    row = await conn.fetchrow(
        f"""
        UPDATE "{schema}".expediente_indice
        SET estado = 'firmado', firma_id = $2, firmado_file_id = $3
        WHERE expediente_id = $1 AND estado <> 'firmado'
        RETURNING id, expediente_id, firmado_file_id, seal_request_intentos
        """,
        created.id,
        uuid.uuid4(),
        file_id,
    )
    assert row is not None
    return created.id, row


def _ok_outcome() -> SealRequestOutcome:
    return SealRequestOutcome(seal_id=uuid.uuid4(), status="pending", created=True)


# ---------------------------------------------------------------------------
# (a) Atomicidad marca<->asiento: commit conjunto en el camino feliz.
# ---------------------------------------------------------------------------


@pytest.mark.integration
async def test_sellar_expediente_commits_mark_and_audit_together(
    tenant_ctx: tuple[str, asyncpg.Connection],
) -> None:
    slug, conn = tenant_ctx
    schema = tenant_schema(slug)
    expediente_id, row = await _seed_expediente_firmado(conn, slug, "itest sello OK")
    outcome = _ok_outcome()

    with patch(
        "storage.api.seal",
        new=AsyncMock(return_value=outcome),
    ):
        resultado = await IndexService(conn, slug).sellar_expediente(
            expediente_id, row["id"], actor_id=None, origen="reconciliation"
        )

    assert resultado == "pedido"

    second_conn = await asyncpg.connect(dsn=DSN)
    try:
        indice_row = await second_conn.fetchrow(
            f'SELECT seal_requested_at, seal_id, seal_request_intentos '
            f'FROM "{schema}".expediente_indice WHERE id = $1',
            row["id"],
        )
        audit_row = await second_conn.fetchrow(
            "SELECT actor, canal, payload FROM public.audit_log "
            "WHERE tenant_slug = $1 AND action = $2",
            slug,
            "archive.expediente_seal_requested",
        )
    finally:
        await second_conn.close()

    assert indice_row["seal_requested_at"] is not None
    assert indice_row["seal_id"] == outcome.seal_id
    assert indice_row["seal_request_intentos"] == 0
    assert audit_row is not None
    assert audit_row["canal"] == "system"

    res = await audit.verify_chain(conn, slug)
    assert res.ok is True, res.roturas
    assert res.primera_rota is None


# ---------------------------------------------------------------------------
# (b) Atomicidad marca<->asiento: fallo DESPUÉS de audit.append revierte
# ambos, aunque `sellar_expediente` se trague la excepción (best-effort
# real: nunca propaga, pero tampoco deja el marcado a medias).
# ---------------------------------------------------------------------------


@pytest.mark.integration
async def test_sellar_expediente_failure_after_audit_append_reverts_mark(
    tenant_ctx: tuple[str, asyncpg.Connection],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    slug, conn = tenant_ctx
    schema = tenant_schema(slug)
    expediente_id, row = await _seed_expediente_firmado(conn, slug, "itest sello boom")

    original_append = audit.append

    async def _append_then_boom(*args: object, **kwargs: object) -> str:
        await original_append(*args, **kwargs)  # type: ignore[arg-type]
        raise RuntimeError("boom-post-audit (sello, b2 fault injection)")

    monkeypatch.setattr(audit, "append", _append_then_boom)

    with patch(
        "storage.api.seal",
        new=AsyncMock(return_value=_ok_outcome()),
    ):
        resultado = await IndexService(conn, slug).sellar_expediente(
            expediente_id, row["id"], actor_id=None, origen="reconciliation"
        )

    # Best-effort real: NUNCA propaga la excepción al llamador...
    assert resultado == "pendiente"

    # ...pero el UPDATE revirtió JUNTO con el asiento que sí llegó a
    # ejecutarse (dentro del SAVEPOINT de audit.append) antes de que la
    # excepción reventara la tx externa de `sellar_expediente`.
    second_conn = await asyncpg.connect(dsn=DSN)
    try:
        indice_row = await second_conn.fetchrow(
            f'SELECT seal_requested_at, seal_id FROM "{schema}".expediente_indice '
            "WHERE id = $1",
            row["id"],
        )
        pedido_audit_count = await second_conn.fetchval(
            "SELECT count(*) FROM public.audit_log WHERE tenant_slug = $1 AND action = $2",
            slug,
            "archive.expediente_seal_requested",
        )
    finally:
        await second_conn.close()

    assert indice_row["seal_requested_at"] is None
    assert indice_row["seal_id"] is None
    assert pedido_audit_count == 0

    res = await audit.verify_chain(conn, slug)
    assert res.ok is True, res.roturas
    assert res.primera_rota is None


# ---------------------------------------------------------------------------
# (c) Idempotencia REAL: dos llamadas SECUENCIALES sobre el mismo índice —
# la segunda ni siquiera vuelve a pedir el sello a storage.
# ---------------------------------------------------------------------------


@pytest.mark.integration
async def test_sellar_expediente_second_call_is_idempotent(
    tenant_ctx: tuple[str, asyncpg.Connection],
) -> None:
    slug, conn = tenant_ctx
    expediente_id, row = await _seed_expediente_firmado(conn, slug, "itest sello idempotente")
    index = IndexService(conn, slug)

    with patch(
        "storage.api.seal",
        new=AsyncMock(return_value=_ok_outcome()),
    ) as mock_client:
        primero = await index.sellar_expediente(
            expediente_id, row["id"], actor_id=None, origen="reconciliation"
        )
        segundo = await index.sellar_expediente(
            expediente_id, row["id"], actor_id=None, origen="reconciliation"
        )

    assert primero == "pedido"
    assert segundo == "omitido"
    assert mock_client.await_count == 1  # la 2da llamada ni toca storage

    pedido_audit_count = await conn.fetchval(
        "SELECT count(*) FROM public.audit_log WHERE tenant_slug = $1 AND action = $2",
        slug,
        "archive.expediente_seal_requested",
    )
    assert pedido_audit_count == 1


# ---------------------------------------------------------------------------
# (d) Idempotencia bajo CONCURRENCIA real: dos corrutinas, cada una con su
# propia conexión asyncpg, disparando `sellar_expediente` sobre el MISMO
# índice al mismo tiempo — solo una debe ganar `mark_seal_requested`.
# ---------------------------------------------------------------------------


@pytest.mark.integration
async def test_concurrent_sellar_expediente_does_not_double_mark(
    tenant_ctx: tuple[str, asyncpg.Connection],
) -> None:
    slug, conn = tenant_ctx
    schema = tenant_schema(slug)
    expediente_id, row = await _seed_expediente_firmado(conn, slug, "itest sello concurrente")

    async def _attempt() -> str:
        own_conn = await asyncpg.connect(dsn=DSN)
        try:
            await own_conn.execute(f'SET search_path = "{schema}"')
            return await IndexService(own_conn, slug).sellar_expediente(
                expediente_id, row["id"], actor_id=None, origen="reconciliation"
            )
        finally:
            await own_conn.close()

    # Sin sleeps: ambas corrutinas compiten de verdad por el MISMO UPDATE
    # (WHERE id=$1 AND seal_requested_at IS NULL) sobre la misma fila.
    # UN solo patch que envuelve el gather: un `with patch` dentro de cada corrutina
    # sale en orden no-LIFO y restaura el mock de la otra, dejándolo fugado.
    with patch(
        "storage.api.seal",
        new=AsyncMock(return_value=_ok_outcome()),
    ):
        resultados = await asyncio.gather(_attempt(), _attempt())

    assert "pedido" in resultados
    assert set(resultados) <= {"pedido", "omitido"}

    verify_conn = await asyncpg.connect(dsn=DSN)
    try:
        pedido_audit_count = await verify_conn.fetchval(
            "SELECT count(*) FROM public.audit_log WHERE tenant_slug = $1 AND action = $2",
            slug,
            "archive.expediente_seal_requested",
        )
        indice_row = await verify_conn.fetchrow(
            f'SELECT seal_requested_at FROM "{schema}".expediente_indice WHERE id = $1',
            row["id"],
        )
    finally:
        await verify_conn.close()

    # CRÍTICO: solo UN asiento real, aunque ambas corrutinas hayan recibido
    # el mismo sello de storage (mockeado, no compite de verdad) — el candado
    # real es el `WHERE seal_requested_at IS NULL` del UPDATE.
    assert pedido_audit_count == 1
    assert indice_row["seal_requested_at"] is not None

    res = await audit.verify_chain(conn, slug)
    assert res.ok is True, res.roturas
    assert res.primera_rota is None


# ---------------------------------------------------------------------------
# (e) Derivación de retención fail-closed contra datos TRD REALES.
# ---------------------------------------------------------------------------


@pytest.mark.integration
async def test_sellar_expediente_fail_closed_without_trd_retention_years(
    tenant_ctx: tuple[str, asyncpg.Connection],
) -> None:
    """Serie TRD real con retención TOTAL FUERA DE RANGO (60 + 50 = 110 años, el techo es 100;
    0 + 0 y NULL ya no son representables: CHECK de la 069) — el sello NUNCA se pide con una
    retención inventada; queda 'pendiente' con el motivo correcto, elegible
    para que `run_once_seal_request` reintente si un archivista corrige la TRD."""
    slug, conn = tenant_ctx
    schema = tenant_schema(slug)
    expediente_id, row = await _seed_expediente_firmado(
        conn,
        slug,
        "itest sello sin retencion TRD",
        archivo_gestion_years=60,
        archivo_central_years=50,
    )

    resultado = await IndexService(conn, slug).sellar_expediente(
        expediente_id, row["id"], actor_id=None, origen="reconciliation"
    )

    assert resultado == "pendiente"
    indice_row = await conn.fetchrow(
        f'SELECT seal_requested_at, seal_request_intentos, seal_request_ultimo_error, '
        f'seal_request_proximo_at FROM "{schema}".expediente_indice WHERE id = $1',
        row["id"],
    )
    assert indice_row["seal_requested_at"] is None
    assert indice_row["seal_request_intentos"] == 1
    assert indice_row["seal_request_ultimo_error"] == "trd_sin_retencion"
    assert indice_row["seal_request_proximo_at"] is not None


# ---------------------------------------------------------------------------
# (f) `IndexRepository.list_seal_request_pending` — filtro SQL real de backoff y
# agotamiento (barrido de `run_once_seal_request`).
# ---------------------------------------------------------------------------


@pytest.mark.integration
async def test_list_seal_request_pending_respects_backoff_and_agotado(
    tenant_ctx: tuple[str, asyncpg.Connection],
) -> None:
    slug, conn = tenant_ctx
    schema = tenant_schema(slug)
    repo = IndexRepository(conn)

    _, elegible = await _seed_expediente_firmado(conn, slug, "itest sello elegible")
    _, con_backoff_futuro = await _seed_expediente_firmado(conn, slug, "itest sello backoff futuro")
    _, agotado = await _seed_expediente_firmado(conn, slug, "itest sello agotado")
    _, ya_pedido = await _seed_expediente_firmado(conn, slug, "itest sello ya pedido")

    await conn.execute(
        f'UPDATE "{schema}".expediente_indice SET seal_request_proximo_at = now() + interval \'1 day\' '
        "WHERE id = $1",
        con_backoff_futuro["id"],
    )
    await conn.execute(
        f'UPDATE "{schema}".expediente_indice SET seal_request_agotado = TRUE WHERE id = $1',
        agotado["id"],
    )
    await conn.execute(
        f'UPDATE "{schema}".expediente_indice SET seal_requested_at = now(), seal_id = $2 '
        "WHERE id = $1",
        ya_pedido["id"],
        uuid.uuid4(),
    )

    pending = await repo.list_seal_request_pending(50)
    pending_ids = {r["id"] for r in pending}

    assert elegible["id"] in pending_ids
    assert con_backoff_futuro["id"] not in pending_ids
    assert agotado["id"] not in pending_ids
    assert ya_pedido["id"] not in pending_ids
