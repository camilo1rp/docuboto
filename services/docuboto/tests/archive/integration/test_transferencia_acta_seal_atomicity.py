# OrpycaMCP — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
# Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
# Contacto: aurigadl@gmail.com
#
# Software libre: este archivo se distribuye bajo la Licencia Pública General
# Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
# conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
# SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.

"""La petición del sello del ACTA de transferencia firmada y de cada firma personal
(ADR-050) contra Postgres REAL.

Acta (`TransferenciaService.sellar_acta`, columnas `seal_*` de `transferencia_acta_firma`):
atomicidad marca<->asiento (commit conjunto; rollback conjunto ante un fallo tras
`audit.append`), idempotencia bajo dos llamadas reales (secuenciales y concurrentes) sobre
la MISMA acta, derivación de retención fail-closed contra datos TRD reales, y el filtro SQL
de `list_acta_seal_request_pending` (backoff/agotamiento).

Firma personal (`transferencia_seal_request`): la fila de la petición nace en la MISMA tx
que la firma (o no nace), el CHECK de la tabla exige el acto que corresponde al hecho, y
`list_seal_request_pending` respeta el backoff, el agotamiento y lo ya pedido.

Compromiso (igual que el resto de este directorio): `storage_api.seal` se dobla; lo que
este tier prueba es el tramo de BD (UPDATE + INSERT audit_log atómicos, WHERE de
idempotencia, derivación TRD), no el sellado en la nube (storage).

Seed: la transferencia se recibe REAL (`TransferenciaService.recibir`; el sellado XAdES
post-commit lo no-opea `conftest.py::_no_real_http_acta_sign`), dejando el acta
'pendiente_firma'; el seed la promueve a 'firmado' con un UPDATE directo.
"""

from __future__ import annotations

import asyncio
import uuid
from unittest.mock import AsyncMock, patch

import asyncpg
import pytest
from orpycamcp_common import audit
from orpycamcp_common.database import tenant_schema

from archive.core.actor import Actor
from archive.repositories.transferencia_repository import TransferenciaRepository
from archive.schemas.archive import ExpedienteCreate, TrdSerieCreate
from archive.schemas.transferencia import TransferenciaCreate
from archive.services.archive_service import ArchiveService
from archive.services.transferencia_service import TransferenciaService
from docuboto.config import archive as settings
from signature.api import SignPersonalOutcome
from storage.api import SealInvalidError, SealRequestOutcome
from tests.archive.test_transferencia_acta_firma_personal import _signed_personal

from .conftest import DSN, convalidate_for_test

_PEDIDOS = "archive.acta_seal_requested"


async def _seed_acta_firmada(
    conn: asyncpg.Connection,
    slug: str,
    name: str,
    *,
    archivo_gestion_years: int = 5,
    archivo_central_years: int = 5,
) -> tuple[uuid.UUID, asyncpg.Record]:
    """Recibe una transferencia REAL sobre un expediente con una serie TRD real (retención
    declarada por parámetro) y promueve su acta a 'firmado' directamente. Devuelve
    ``(transferencia_id, acta_firma_row)``; la fila trae `expediente_id` y `actor_recibe`."""
    schema = tenant_schema(slug)
    archive = ArchiveService(conn, slug)
    serie = await archive.create_trd_serie(
        TrdSerieCreate(
            code=f"SEL{uuid.uuid4().hex[:6]}",
            name="itest serie sello acta",
            archivo_gestion_years=archivo_gestion_years,
            archivo_central_years=archivo_central_years,
        ),
        actor=None,
    )
    await convalidate_for_test(conn, serie.id)
    created = await archive.create_expediente(
        payload=ExpedienteCreate(name=name, nivel_seguridad=1, trd_serie_id=serie.id),
        opened_by=None,
    )
    await archive.close_expediente(created.id)
    await conn.execute(
        f'UPDATE "{schema}".expediente_indice SET estado = \'firmado\', firma_id = $2 '
        "WHERE expediente_id = $1 AND estado <> 'firmado'",
        created.id,
        uuid.uuid4(),
    )

    actor = Actor(id=uuid.uuid4(), username="itest-seed")
    transferencia = TransferenciaService(conn, slug)
    resp = await transferencia.create(
        TransferenciaCreate(
            tipo="primaria",
            expediente_id=created.id,
            objeto="Transferencia primaria de la serie de contratos",
        ),
        actor,
    )
    await transferencia.enviar(resp.id, actor)
    await transferencia.recibir(resp.id, actor)

    row = await conn.fetchrow(
        f"""
        UPDATE "{schema}".transferencia_acta_firma
        SET estado = 'firmado', firma_id = $2, firmado_file_id = $3,
            xades_level = 'XAdES-T', acreditado = false, firmado_at = now()
        WHERE transferencia_id = $1 AND estado <> 'firmado'
        RETURNING transferencia_id, firmado_file_id, seal_request_intentos,
                  $4::uuid AS expediente_id, $5::uuid AS actor_recibe
        """,
        resp.id,
        uuid.uuid4(),
        uuid.uuid4(),
        created.id,
        actor.id,
    )
    assert row is not None
    return resp.id, row


def _pedido(seal_id: uuid.UUID | None = None) -> SealRequestOutcome:
    return SealRequestOutcome(seal_id=seal_id or uuid.uuid4(), status="pending", created=True)


async def _n(conn: asyncpg.Connection, slug: str, accion: str) -> int:
    return await conn.fetchval(
        "SELECT count(*) FROM public.audit_log WHERE tenant_slug = $1 AND action = $2", slug, accion
    )


async def _cadena_integra(conn: asyncpg.Connection, slug: str) -> None:
    res = await audit.verify_chain(conn, slug)
    assert res.ok is True, res.roturas
    assert res.primera_rota is None


# ---------------------------------------------------------------------------
# (a) Atomicidad marca<->asiento: commit conjunto en el camino feliz.
# ---------------------------------------------------------------------------


@pytest.mark.integration
async def test_sellar_acta_commits_mark_and_audit_together(
    tenant_ctx: tuple[str, asyncpg.Connection],
) -> None:
    slug, conn = tenant_ctx
    schema = tenant_schema(slug)
    transferencia_id, row = await _seed_acta_firmada(conn, slug, "itest acta sello OK")
    seal_id = uuid.uuid4()

    with patch("storage.api.seal", new=AsyncMock(return_value=_pedido(seal_id))) as seal:
        resultado = await TransferenciaService(conn, slug).sellar_acta(
            transferencia_id, actor_id=None, origen="reconciliation"
        )

    assert resultado == "pedido"
    kw = seal.await_args.kwargs
    assert (kw["event"], kw["owner_type"], kw["owner_id"]) == (
        "transfer_received",
        "transferencia",
        str(transferencia_id),
    )
    assert [(a.file_id, a.role) for a in kw["artifacts"]] == [(row["firmado_file_id"], "acta")]
    assert kw["expediente_id"] == str(row["expediente_id"])
    assert kw["retencion_anios"] == 10  # 5 + 5 de la TRD real

    second_conn = await asyncpg.connect(dsn=DSN)
    try:
        firma_row = await second_conn.fetchrow(
            f"SELECT seal_requested_at, seal_id, seal_request_intentos "
            f'FROM "{schema}".transferencia_acta_firma WHERE transferencia_id = $1',
            transferencia_id,
        )
        audit_row = await second_conn.fetchrow(
            "SELECT actor, canal, payload FROM public.audit_log "
            "WHERE tenant_slug = $1 AND action = $2",
            slug,
            _PEDIDOS,
        )
    finally:
        await second_conn.close()

    assert firma_row["seal_requested_at"] is not None
    assert firma_row["seal_id"] == seal_id
    assert audit_row is not None
    assert audit_row["canal"] == "system"
    await _cadena_integra(conn, slug)


# ---------------------------------------------------------------------------
# (b) Fallo DESPUÉS de audit.append: revierte la marca, aunque `sellar_acta` se trague
# la excepción (best-effort: nunca propaga, pero tampoco deja la marca a medias).
# ---------------------------------------------------------------------------


@pytest.mark.integration
async def test_sellar_acta_failure_after_audit_append_reverts_mark(
    tenant_ctx: tuple[str, asyncpg.Connection],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    slug, conn = tenant_ctx
    schema = tenant_schema(slug)
    transferencia_id, _row = await _seed_acta_firmada(conn, slug, "itest acta sello boom")

    original_append = audit.append

    async def _append_then_boom(*args: object, **kwargs: object) -> str:
        await original_append(*args, **kwargs)  # type: ignore[arg-type]
        raise RuntimeError("boom-post-audit (sello del acta)")

    monkeypatch.setattr(audit, "append", _append_then_boom)

    with patch("storage.api.seal", new=AsyncMock(return_value=_pedido())):
        resultado = await TransferenciaService(conn, slug).sellar_acta(
            transferencia_id, actor_id=None, origen="reconciliation"
        )

    assert resultado == "pendiente"
    second_conn = await asyncpg.connect(dsn=DSN)
    try:
        firma_row = await second_conn.fetchrow(
            f'SELECT seal_requested_at, seal_id FROM "{schema}".transferencia_acta_firma '
            "WHERE transferencia_id = $1",
            transferencia_id,
        )
        pedidos = await second_conn.fetchval(
            "SELECT count(*) FROM public.audit_log WHERE tenant_slug = $1 AND action = $2",
            slug,
            _PEDIDOS,
        )
    finally:
        await second_conn.close()

    assert firma_row["seal_requested_at"] is None
    assert firma_row["seal_id"] is None
    assert pedidos == 0
    # Sigue elegible para la barrida.
    assert transferencia_id in {
        r["transferencia_id"]
        for r in await TransferenciaRepository(conn, slug).list_acta_seal_request_pending(50)
    }
    await _cadena_integra(conn, slug)


# ---------------------------------------------------------------------------
# (c) Idempotencia REAL: la segunda llamada ni siquiera vuelve a pedir el sello.
# ---------------------------------------------------------------------------


@pytest.mark.integration
async def test_sellar_acta_second_call_is_idempotent(
    tenant_ctx: tuple[str, asyncpg.Connection],
) -> None:
    slug, conn = tenant_ctx
    transferencia_id, _row = await _seed_acta_firmada(conn, slug, "itest acta sello idempotente")
    service = TransferenciaService(conn, slug)

    with patch("storage.api.seal", new=AsyncMock(return_value=_pedido())) as seal:
        primero = await service.sellar_acta(transferencia_id, actor_id=None, origen="reconciliation")
        segundo = await service.sellar_acta(transferencia_id, actor_id=None, origen="reconciliation")

    assert (primero, segundo) == ("pedido", "omitido")
    assert seal.await_count == 1
    assert await _n(conn, slug, _PEDIDOS) == 1


# ---------------------------------------------------------------------------
# (d) Idempotencia bajo CONCURRENCIA real: dos conexiones sobre la MISMA acta; solo
# una gana `mark_acta_seal_requested` y deja asiento.
# ---------------------------------------------------------------------------


@pytest.mark.integration
async def test_concurrent_sellar_acta_does_not_double_mark(
    tenant_ctx: tuple[str, asyncpg.Connection],
) -> None:
    slug, conn = tenant_ctx
    schema = tenant_schema(slug)
    transferencia_id, _row = await _seed_acta_firmada(conn, slug, "itest acta sello concurrente")

    async def _attempt() -> str:
        own_conn = await asyncpg.connect(dsn=DSN)
        try:
            await own_conn.execute(f'SET search_path = "{schema}"')
            return await TransferenciaService(own_conn, slug).sellar_acta(
                transferencia_id, actor_id=None, origen="reconciliation"
            )
        finally:
            await own_conn.close()

    # UN solo patch que envuelve el gather (un `with patch` por corrutina sale en orden
    # no-LIFO y deja el doble fugado).
    with patch("storage.api.seal", new=AsyncMock(return_value=_pedido())):
        resultados = await asyncio.gather(_attempt(), _attempt())

    assert "pedido" in resultados
    assert set(resultados) <= {"pedido", "omitido"}
    # CRÍTICO: un solo asiento aunque storage (doble) respondió a las dos: el candado
    # real es el `WHERE seal_requested_at IS NULL` del UPDATE.
    assert await _n(conn, slug, _PEDIDOS) == 1
    marca = await conn.fetchval(
        f'SELECT seal_requested_at FROM "{schema}".transferencia_acta_firma '
        "WHERE transferencia_id = $1",
        transferencia_id,
    )
    assert marca is not None
    await _cadena_integra(conn, slug)


# ---------------------------------------------------------------------------
# (e) Retención fail-closed contra datos TRD REALES, y agotamiento.
# ---------------------------------------------------------------------------


@pytest.mark.integration
async def test_sellar_acta_fail_closed_without_trd_retention_years(
    tenant_ctx: tuple[str, asyncpg.Connection],
) -> None:
    """Serie TRD real con retención TOTAL fuera de rango (60 + 50 = 110 años; el techo es
    100): nunca se pide un sello con una retención inventada; queda 'pendiente' con el
    motivo y el backoff, elegible cuando el backoff venza."""
    slug, conn = tenant_ctx
    schema = tenant_schema(slug)
    transferencia_id, _row = await _seed_acta_firmada(
        conn, slug, "itest acta sin retencion", archivo_gestion_years=60, archivo_central_years=50
    )

    with patch("storage.api.seal", new=AsyncMock()) as seal:
        resultado = await TransferenciaService(conn, slug).sellar_acta(
            transferencia_id, actor_id=None, origen="reconciliation"
        )

    assert resultado == "pendiente"
    seal.assert_not_awaited()
    f = await conn.fetchrow(
        f"SELECT seal_requested_at, seal_request_intentos, seal_request_ultimo_error, "
        f'seal_request_proximo_at, seal_request_agotado FROM "{schema}".transferencia_acta_firma '
        "WHERE transferencia_id = $1",
        transferencia_id,
    )
    assert f["seal_requested_at"] is None
    assert f["seal_request_intentos"] == 1
    assert f["seal_request_ultimo_error"] == "trd_sin_retencion"
    assert f["seal_request_proximo_at"] is not None
    assert f["seal_request_agotado"] is False


@pytest.mark.integration
async def test_sellar_acta_rejected_at_the_last_attempt_exhausts_with_audit(
    tenant_ctx: tuple[str, asyncpg.Connection],
) -> None:
    slug, conn = tenant_ctx
    schema = tenant_schema(slug)
    transferencia_id, _row = await _seed_acta_firmada(conn, slug, "itest acta sello agotado")
    await conn.execute(
        f'UPDATE "{schema}".transferencia_acta_firma SET seal_request_intentos = $2 '
        "WHERE transferencia_id = $1",
        transferencia_id,
        settings.indice_reconciliation_max_intentos - 1,
    )

    with patch("storage.api.seal", new=AsyncMock(side_effect=SealInvalidError("no"))):
        resultado = await TransferenciaService(conn, slug).sellar_acta(
            transferencia_id, actor_id=None, origen="reconciliation"
        )

    assert resultado == "agotado"
    f = await conn.fetchrow(
        f'SELECT * FROM "{schema}".transferencia_acta_firma WHERE transferencia_id = $1',
        transferencia_id,
    )
    assert f["seal_request_agotado"] is True
    assert f["seal_request_proximo_at"] is None
    assert f["seal_request_ultimo_error"] == "sello_invalido"
    assert await _n(conn, slug, "archive.acta_seal_request_agotado") == 1
    assert transferencia_id not in {
        r["transferencia_id"]
        for r in await TransferenciaRepository(conn, slug).list_acta_seal_request_pending(50)
    }
    await _cadena_integra(conn, slug)


# ---------------------------------------------------------------------------
# (f) `list_acta_seal_request_pending`: filtro SQL real de backoff y agotamiento.
# ---------------------------------------------------------------------------


@pytest.mark.integration
async def test_list_acta_seal_request_pending_respects_backoff_and_agotado(
    tenant_ctx: tuple[str, asyncpg.Connection],
) -> None:
    slug, conn = tenant_ctx
    schema = tenant_schema(slug)
    repo = TransferenciaRepository(conn, slug)

    elegible_id, _ = await _seed_acta_firmada(conn, slug, "itest acta elegible")
    vencido_id, _ = await _seed_acta_firmada(conn, slug, "itest acta backoff vencido")
    futuro_id, _ = await _seed_acta_firmada(conn, slug, "itest acta backoff futuro")
    agotado_id, _ = await _seed_acta_firmada(conn, slug, "itest acta agotado")
    pedido_id, _ = await _seed_acta_firmada(conn, slug, "itest acta ya pedido")

    tabla = f'"{schema}".transferencia_acta_firma'
    await conn.execute(
        f"UPDATE {tabla} SET seal_request_proximo_at = now() - interval '1 minute' "
        "WHERE transferencia_id = $1",
        vencido_id,
    )
    await conn.execute(
        f"UPDATE {tabla} SET seal_request_proximo_at = now() + interval '1 day' "
        "WHERE transferencia_id = $1",
        futuro_id,
    )
    await conn.execute(
        f"UPDATE {tabla} SET seal_request_agotado = TRUE WHERE transferencia_id = $1", agotado_id
    )
    assert await repo.mark_acta_seal_requested(pedido_id, uuid.uuid4()) == 1
    assert await repo.mark_acta_seal_requested(pedido_id, uuid.uuid4()) == 0  # idempotente

    pending_ids = {r["transferencia_id"] for r in await repo.list_acta_seal_request_pending(50)}

    assert {elegible_id, vencido_id} <= pending_ids
    assert not {futuro_id, agotado_id, pedido_id} & pending_ids


# ---------------------------------------------------------------------------
# (g) La petición del sello de la FIRMA PERSONAL nace en la tx de la firma.
# ---------------------------------------------------------------------------


async def _firmar_personal(svc: TransferenciaService, tid: uuid.UUID, actor_id: uuid.UUID):
    with patch(
        "signature.api.sign_personal",
        new=AsyncMock(return_value=SignPersonalOutcome(signed=_signed_personal())),
    ):
        return await svc.firmar_personal(
            tid, Actor(id=actor_id, username="itest-recibe"), "123456", "recibe"
        )


@pytest.mark.integration
async def test_la_peticion_de_la_firma_personal_nace_en_la_tx_de_la_firma(
    tenant_ctx: tuple[str, asyncpg.Connection],
) -> None:
    slug, conn = tenant_ctx
    schema = tenant_schema(slug)
    tid, row = await _seed_acta_firmada(conn, slug, "itest firma personal peticion")
    svc = TransferenciaService(conn, slug)

    firma = await _firmar_personal(svc, tid, row["actor_recibe"])

    peticion = await conn.fetchrow(
        f'SELECT r.* FROM "{schema}".transferencia_seal_request r '
        f'JOIN "{schema}".transferencia_acta_firma_personal fp ON fp.id = r.firma_personal_id '
        "WHERE fp.transferencia_id = $1 AND fp.rol = $2",
        tid,
        firma.rol,
    )
    assert peticion is not None
    assert (peticion["event"], peticion["owner_type"], peticion["owner_id"]) == (
        "transfer_signature",
        "transferencia",
        f"{tid}:{firma.rol}",
    )
    assert peticion["transferencia_id"] == tid
    assert peticion["seal_requested_at"] is None  # el disparo post-commit es un doble aquí
    fila = await TransferenciaRepository(conn, slug).get_seal_request(
        "transfer_signature", "transferencia", f"{tid}:{firma.rol}"
    )
    # La lectura une el expediente y el instante del acto (base de la retención).
    assert fila["expediente_id"] == row["expediente_id"]
    assert fila["actuada_en"] is not None and fila["rol"] == firma.rol


@pytest.mark.integration
async def test_si_el_asiento_de_la_firma_falla_no_queda_ni_firma_ni_peticion(
    tenant_ctx: tuple[str, asyncpg.Connection],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    slug, conn = tenant_ctx
    schema = tenant_schema(slug)
    tid, row = await _seed_acta_firmada(conn, slug, "itest firma personal boom")
    original_append = audit.append

    async def _falla_el_de_la_firma(*args: object, **kwargs: object) -> str:
        if kwargs.get("action") == "archive.acta_firmada_personal":
            raise RuntimeError("boom (asiento de la firma personal)")
        return await original_append(*args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(audit, "append", _falla_el_de_la_firma)

    with pytest.raises(RuntimeError, match="boom"):
        await _firmar_personal(TransferenciaService(conn, slug), tid, row["actor_recibe"])

    assert await conn.fetchval(
        f'SELECT count(*) FROM "{schema}".transferencia_acta_firma_personal WHERE transferencia_id = $1',
        tid,
    ) == 0
    assert await conn.fetchval(
        f'SELECT count(*) FROM "{schema}".transferencia_seal_request WHERE transferencia_id = $1',
        tid,
    ) == 0


@pytest.mark.integration
async def test_el_check_exige_el_acto_que_corresponde_al_hecho(
    tenant_ctx: tuple[str, asyncpg.Connection],
) -> None:
    """Una petición `transfer_signature` sin firma personal (o con dueño `acto`) no entra:
    detrás de cada petición hay exactamente el acto firmado que corresponde."""
    slug, conn = tenant_ctx
    tid, _row = await _seed_acta_firmada(conn, slug, "itest check peticion")
    repo = TransferenciaRepository(conn, slug)

    with pytest.raises(asyncpg.CheckViolationError):
        await repo.insert_seal_request(
            event="transfer_signature",
            owner_type="transferencia",
            owner_id=f"{tid}:recibe",
            transferencia_id=tid,
        )
    with pytest.raises(asyncpg.CheckViolationError):
        await repo.insert_seal_request(
            event="transfer_exception",
            owner_type="acto",
            owner_id=str(uuid.uuid4()),
            transferencia_id=tid,
        )


@pytest.mark.integration
async def test_list_seal_request_pending_respects_backoff_agotado_and_requested(
    tenant_ctx: tuple[str, asyncpg.Connection],
) -> None:
    slug, conn = tenant_ctx
    schema = tenant_schema(slug)
    tid, _row = await _seed_acta_firmada(conn, slug, "itest peticiones pendientes")
    repo = TransferenciaRepository(conn, slug)
    for rol in ("recibe", "entrega", "elabora"):
        fp = await repo.insert_acta_firma_personal(
            {
                "transferencia_id": tid,
                "rol": rol,
                "firmante_id": uuid.uuid4(),
                "firma_id": uuid.uuid4(),
                "firmado_file_id": uuid.uuid4(),
            }
        )
        await repo.insert_seal_request(
            event="transfer_signature",
            owner_type="transferencia",
            owner_id=f"{tid}:{rol}",
            transferencia_id=tid,
            firma_personal_id=fp["id"],
        )
    tabla = f'"{schema}".transferencia_seal_request'
    await conn.execute(
        f"UPDATE {tabla} SET seal_request_proximo_at = now() + interval '1 day' WHERE owner_id = $1",
        f"{tid}:entrega",
    )
    await conn.execute(
        f"UPDATE {tabla} SET seal_request_agotado = TRUE WHERE owner_id = $1", f"{tid}:elabora"
    )

    async def _pendientes() -> set[str]:
        return {r["owner_id"] for r in await repo.list_seal_request_pending(50)}

    assert await _pendientes() == {f"{tid}:recibe"}

    # Un fallo programa el backoff: deja de ser elegible.
    await repo.bump_seal_request(
        "transfer_signature",
        "transferencia",
        f"{tid}:recibe",
        proximo_at=None,
        ultimo_error="sello_invalido",
        agotado=False,
    )
    bump = await conn.fetchrow(f"SELECT * FROM {tabla} WHERE owner_id = $1", f"{tid}:recibe")
    assert (bump["seal_request_intentos"], bump["seal_request_ultimo_error"]) == (1, "sello_invalido")
    assert await _pendientes() == {f"{tid}:recibe"}  # proximo_at NULL: elegible de inmediato

    # La marca es idempotente y saca la petición de la barrida.
    sid = uuid.uuid4()
    assert await repo.mark_seal_requested("transfer_signature", "transferencia", f"{tid}:recibe", sid) == 1
    assert (
        await repo.mark_seal_requested(
            "transfer_signature", "transferencia", f"{tid}:recibe", uuid.uuid4()
        )
        == 0
    )
    assert await conn.fetchval(f"SELECT seal_id FROM {tabla} WHERE owner_id = $1", f"{tid}:recibe") == sid
    assert await _pendientes() == set()
