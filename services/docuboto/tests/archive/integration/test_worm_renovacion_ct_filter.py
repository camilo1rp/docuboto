# OrpycaMCP — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
# Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
# Contacto: aurigadl@gmail.com
#
# Software libre: este archivo se distribuye bajo la Licencia Pública General
# Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
# conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
# SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.

"""E10 debt — renovación de retención para series de disposición Conservación
Total (CT) contra Postgres REAL: el invariante CENTRAL es que el filtro CT vive EN
LA CONSULTA SQL de `TransferenciaRepository.list_worm_renovacion_pending` (actas
bajo WORM) y de `IndexRepository.ct_expedientes` (sellos del cierre, ADR-050)
(`s.disposition = ANY($ct_codes)`) — una serie E/S/M NUNCA debe entrar al
resultado, sin importar cuán próxima esté a vencer. Ese invariante NO se
puede demostrar con mocks (un mock de repositorio no ejecuta el `WHERE` real)
— solo un `WHERE` real contra Postgres prueba que el filtro es estructural y
no delegado (por accidente u omisión) al código Python que lo consume.

También cubre la atomicidad marca<->asiento de
`TransferenciaService.renovar_worm_acta` contra BD real (commit conjunto) y que
`run_once_seal_renovacion` renueve solo los sellos de expedientes CT.

Compromiso (igual que el resto de este directorio): `storage_api.renew_retention`,
`list_seals_expiring` y `renew_seal` se monkeypatchean.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, patch

import asyncpg
import pytest
from orpycamcp_common.database import tenant_schema

from archive.core.actor import Actor
from archive.core.disposition import CT_DISPOSITION_CODES
from archive.jobs import indice_reconciliation
from archive.repositories.index_repository import IndexRepository
from archive.repositories.transferencia_repository import TransferenciaRepository
from archive.schemas.archive import ExpedienteCreate, TrdSerieCreate
from archive.schemas.transferencia import TransferenciaCreate
from archive.services.archive_service import ArchiveService
from archive.services.transferencia_service import TransferenciaService
from storage.api import WormRenewalOutcome

from .conftest import convalidate_for_test

_CT_CODES = list(CT_DISPOSITION_CODES)


async def _seed_expediente_indice_firmado(
    conn: asyncpg.Connection,
    slug: str,
    name: str,
    *,
    disposition: str = "CT",
    archivo_gestion_years: int = 15,
    archivo_central_years: int = 10,
) -> tuple[uuid.UUID, asyncpg.Record]:
    """Expediente 'closed' con una serie TRD real (disposición
    PARAMETRIZABLE) y su índice vigente promovido a 'firmado' directamente
    (sin signature-service real, mismo atajo que
    `test_indice_seal_atomicity.py::_seed_expediente_firmado`). Devuelve
    ``(expediente_id, indice_row)``."""
    schema = tenant_schema(slug)
    archive = ArchiveService(conn, slug)
    serie = await archive.create_trd_serie(
        TrdSerieCreate(
            code=f"CTF{uuid.uuid4().hex[:6]}",
            name="itest serie renovacion CT filter",
            disposition=disposition,
            archivo_gestion_years=archivo_gestion_years,
            archivo_central_years=archivo_central_years,
        ),
        actor=None,
    )
    # ADR-025 (Increment 1): 'borrador' (DEFAULT nuevo) no gobierna el cierre
    # de más abajo (D5); 'migrada' es el atajo de test correcto (D6).
    await convalidate_for_test(conn, serie.id)
    created = await archive.create_expediente(
        payload=ExpedienteCreate(name=name, nivel_seguridad=1, trd_serie_id=serie.id),
        opened_by=None,
    )
    await archive.close_expediente(created.id)

    file_id = uuid.uuid4()
    row = await conn.fetchrow(
        f"""
        UPDATE "{schema}".expediente_indice
        SET estado = 'firmado', firma_id = $2, firmado_file_id = $3
        WHERE expediente_id = $1 AND estado <> 'firmado'
        RETURNING id, expediente_id, firmado_file_id
        """,
        created.id,
        uuid.uuid4(),
        file_id,
    )
    assert row is not None
    return created.id, row


async def _seed_acta_firmada(
    conn: asyncpg.Connection,
    slug: str,
    name: str,
    *,
    disposition: str = "CT",
    archivo_gestion_years: int = 15,
    archivo_central_years: int = 10,
) -> tuple[uuid.UUID, uuid.UUID]:
    """Recibe una transferencia REAL sobre un expediente con una serie TRD
    real (disposición PARAMETRIZABLE) y promueve su acta a 'firmado'
    directamente -- mismo atajo que
    `test_transferencia_acta_worm_atomicity.py::_seed_acta_firmada`. Devuelve
    ``(transferencia_id, expediente_id)`` -- SIN marcar `worm_protegido_at`."""
    schema = tenant_schema(slug)
    archive = ArchiveService(conn, slug)
    serie = await archive.create_trd_serie(
        TrdSerieCreate(
            code=f"CTA{uuid.uuid4().hex[:6]}",
            name="itest serie acta renovacion CT filter",
            disposition=disposition,
            archivo_gestion_years=archivo_gestion_years,
            archivo_central_years=archivo_central_years,
        ),
        actor=None,
    )
    # ADR-025 (Increment 1): 'borrador' (DEFAULT nuevo) no gobierna el cierre
    # de más abajo (D5); 'migrada' es el atajo de test correcto (D6).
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

    actor = Actor(id=uuid.uuid4(), username="itest-seed-ct-filter")
    transferencia = TransferenciaService(conn, slug)
    resp = await transferencia.create(
        TransferenciaCreate(tipo="primaria", expediente_id=created.id, objeto="Transferencia primaria de la serie de contratos"), actor
    )
    await transferencia.enviar(resp.id, actor)
    await transferencia.recibir(resp.id, actor)  # sellado post-commit no-opeado (autouse)

    file_id = uuid.uuid4()
    row = await conn.fetchrow(
        f"""
        UPDATE "{schema}".transferencia_acta_firma
        SET estado = 'firmado', firma_id = $2, firmado_file_id = $3,
            xades_level = 'XAdES-T', acreditado = false, firmado_at = now()
        WHERE transferencia_id = $1 AND estado <> 'firmado'
        RETURNING transferencia_id
        """,
        resp.id,
        uuid.uuid4(),
        file_id,
    )
    assert row is not None
    return resp.id, created.id


async def _mark_acta_protegido(
    conn: asyncpg.Connection,
    slug: str,
    transferencia_id: uuid.UUID,
    *,
    retain_until: datetime,
    agotado: bool = False,
) -> None:
    schema = tenant_schema(slug)
    await conn.execute(
        f'UPDATE "{schema}".transferencia_acta_firma SET worm_protegido_at = now(), '
        "worm_object_id = $2, worm_retain_until = $3, worm_renovacion_agotado = $4 "
        "WHERE transferencia_id = $1",
        transferencia_id,
        uuid.uuid4(),
        retain_until,
        agotado,
    )


_PRONTO_A_VENCER = datetime.now(tz=UTC) + timedelta(days=30)  # dentro de cualquier ventana razonable
_LEJOS_DE_VENCER = datetime.now(tz=UTC) + timedelta(days=3650)  # 10 años -- fuera de la ventana


# ---------------------------------------------------------------------------
# (a) Filtro CT ESTRUCTURAL de los sellos del cierre (ADR-050) -- una serie E/S/M
# NUNCA se renueva, sin importar cuán próxima esté a vencer.
# ---------------------------------------------------------------------------


@pytest.mark.integration
async def test_ct_expedientes_is_fail_closed_for_non_ct(
    tenant_ctx: tuple[str, asyncpg.Connection],
) -> None:
    slug, conn = tenant_ctx
    repo = IndexRepository(conn)

    ct_id, _ = await _seed_expediente_indice_firmado(conn, slug, "itest CT vence", disposition="CT")
    e_id, _ = await _seed_expediente_indice_firmado(conn, slug, "itest E vence", disposition="E")
    conserve_id, _ = await _seed_expediente_indice_firmado(
        conn, slug, "itest conserve vence", disposition="conserve"
    )

    ct = await repo.ct_expedientes([str(ct_id), str(e_id), str(conserve_id)], _CT_CODES)

    # Ambos alias de Conservación Total (AGN "CT" y el alias legado "conserve", ver
    # `archive/core/disposition.py`) entran; la disposición "E" (Eliminación) NUNCA.
    assert ct == {str(ct_id), str(conserve_id)}


@pytest.mark.integration
async def test_run_once_seal_renovacion_renews_only_ct_seals_with_the_real_trd_total(
    tenant_ctx: tuple[str, asyncpg.Connection],
) -> None:
    """La fase entera contra BD real: storage lista dos sellos por vencer; archive filtra
    por la serie TRD (SQL real) y renueva SOLO el del expediente CT, con el total de la TRD
    (15 + 10 años) desde hoy."""
    from contextlib import asynccontextmanager

    slug, conn = tenant_ctx
    ct_id, _ = await _seed_expediente_indice_firmado(conn, slug, "itest sello CT", disposition="CT")
    e_id, _ = await _seed_expediente_indice_firmado(conn, slug, "itest sello E", disposition="E")
    sello_ct, sello_e = uuid.uuid4(), uuid.uuid4()
    sellos = [
        {"id": sello_ct, "owner_id": str(ct_id), "retain_until": _PRONTO_A_VENCER},
        {"id": sello_e, "owner_id": str(e_id), "retain_until": _PRONTO_A_VENCER},
    ]

    @asynccontextmanager
    async def _tenant(_slug: str):
        yield conn

    nueva = datetime.now(tz=UTC) + timedelta(days=9125)
    with (
        patch.object(indice_reconciliation, "list_tenants_conservacion", new=AsyncMock(return_value=[slug])),
        patch.object(indice_reconciliation, "get_pool", return_value=None),
        patch.object(indice_reconciliation, "acquire_tenant", _tenant),
        patch("storage.api.list_seals_expiring", new=AsyncMock(return_value=sellos)),
        patch("storage.api.renew_seal", new=AsyncMock(return_value=nueva)) as renew,
    ):
        summary = await indice_reconciliation.run_once_seal_renovacion()

    assert summary == {"vistos": 1, "renovados": 1, "fallidos": 0}
    renew.assert_awaited_once()
    kw = renew.await_args.kwargs
    assert kw["seal_id"] == sello_ct
    assert kw["retencion_anios"] == 25


# ---------------------------------------------------------------------------
# (b) Filtro CT ESTRUCTURAL del acta -- gemelo EXACTO de (a).
# ---------------------------------------------------------------------------


@pytest.mark.integration
async def test_list_worm_renovacion_pending_acta_is_fail_closed_for_non_ct(
    tenant_ctx: tuple[str, asyncpg.Connection],
) -> None:
    slug, conn = tenant_ctx
    repo = TransferenciaRepository(conn, slug)

    ct_transferencia_id, _ = await _seed_acta_firmada(conn, slug, "itest acta CT vence", disposition="CT")
    await _mark_acta_protegido(conn, slug, ct_transferencia_id, retain_until=_PRONTO_A_VENCER)

    e_transferencia_id, _ = await _seed_acta_firmada(conn, slug, "itest acta E vence", disposition="E")
    await _mark_acta_protegido(conn, slug, e_transferencia_id, retain_until=_PRONTO_A_VENCER)

    pending = await repo.list_worm_renovacion_pending(
        ventana_dias=400, ct_codes=_CT_CODES, limit=50
    )
    pending_ids = {r["transferencia_id"] for r in pending}

    assert ct_transferencia_id in pending_ids
    assert e_transferencia_id not in pending_ids


@pytest.mark.integration
async def test_list_worm_renovacion_pending_acta_respects_window_and_agotado(
    tenant_ctx: tuple[str, asyncpg.Connection],
) -> None:
    slug, conn = tenant_ctx
    repo = TransferenciaRepository(conn, slug)

    proximo_id, _ = await _seed_acta_firmada(conn, slug, "itest acta proximo")
    await _mark_acta_protegido(conn, slug, proximo_id, retain_until=_PRONTO_A_VENCER)

    lejos_id, _ = await _seed_acta_firmada(conn, slug, "itest acta lejos")
    await _mark_acta_protegido(conn, slug, lejos_id, retain_until=_LEJOS_DE_VENCER)

    agotado_id, _ = await _seed_acta_firmada(conn, slug, "itest acta agotado")
    await _mark_acta_protegido(conn, slug, agotado_id, retain_until=_PRONTO_A_VENCER, agotado=True)

    no_protegido_id, _ = await _seed_acta_firmada(conn, slug, "itest acta no protegido")

    pending = await repo.list_worm_renovacion_pending(
        ventana_dias=400, ct_codes=_CT_CODES, limit=50
    )
    pending_ids = {r["transferencia_id"] for r in pending}

    assert proximo_id in pending_ids
    assert lejos_id not in pending_ids
    assert agotado_id not in pending_ids
    assert no_protegido_id not in pending_ids


# ---------------------------------------------------------------------------
# (c) Atomicidad marca<->asiento de `renovar_worm_acta`
# contra Postgres real -- commit conjunto.
# ---------------------------------------------------------------------------


@pytest.mark.integration
async def test_renovar_worm_acta_commits_mirror_and_audit_together(
    tenant_ctx: tuple[str, asyncpg.Connection],
) -> None:
    slug, conn = tenant_ctx
    schema = tenant_schema(slug)
    transferencia_id, expediente_id = await _seed_acta_firmada(conn, slug, "itest renovar acta CT")
    await _mark_acta_protegido(conn, slug, transferencia_id, retain_until=_PRONTO_A_VENCER)

    nueva = datetime.now(tz=UTC) + timedelta(days=9125)

    with patch(
        "storage.api.renew_retention",
        new=AsyncMock(
            return_value=WormRenewalOutcome(ok=True, retain_until=nueva, renovado=True)
        ),
    ):
        resultado = await TransferenciaService(conn, slug).renovar_worm_acta(
            transferencia_id, expediente_id, intentos_previos=0
        )

    assert resultado == "renovado"

    firma_row = await conn.fetchrow(
        f'SELECT worm_retain_until, worm_renovacion_intentos FROM '
        f'"{schema}".transferencia_acta_firma WHERE transferencia_id = $1',
        transferencia_id,
    )
    audit_row = await conn.fetchrow(
        "SELECT canal FROM public.audit_log WHERE tenant_slug = $1 AND action = $2",
        slug,
        "archive.acta_worm_retencion_renovada",
    )
    assert firma_row["worm_retain_until"] == nueva
    assert firma_row["worm_renovacion_intentos"] == 0
    assert audit_row is not None
    assert audit_row["canal"] == "system"
