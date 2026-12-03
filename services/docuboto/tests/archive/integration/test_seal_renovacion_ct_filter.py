# OrpycaMCP — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
# Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
# Contacto: aurigadl@gmail.com
#
# Software libre: este archivo se distribuye bajo la Licencia Pública General
# Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
# conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
# SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.

"""Renovación de los sellos de series de Conservación Total (CT, ADR-050) contra Postgres
REAL: el invariante CENTRAL es que el filtro CT vive EN LA CONSULTA SQL de
`IndexRepository.ct_expedientes` (`s.disposition = ANY($ct_codes)`) -- una serie E/S/M
NUNCA debe entrar al resultado, sin importar cuán próxima esté a vencer. Un mock de
repositorio no ejecuta el `WHERE` real; solo Postgres prueba que el filtro es estructural.

`run_once_seal_renovacion` se corre ENTERA: storage lista de su tabla `seal` REAL
(`list_seals_expiring`: solo `sealed`, con expediente, dentro de la ventana) los sellos de
TODOS los hechos de un expediente (cierre, acta y firmas de su transferencia, actos de
firma inobtenible, renovaciones LTA), y archive renueva solo los de expedientes CT con el
total de la TRD. `renew_seal` (Object Lock en la nube) se dobla.
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from unittest.mock import AsyncMock, patch

import asyncpg
import pytest
from orpycamcp_common.database import tenant_schema

from archive.core.disposition import CT_DISPOSITION_CODES
from archive.jobs import indice_reconciliation
from archive.repositories.index_repository import IndexRepository
from archive.schemas.archive import ExpedienteCreate, TrdSerieCreate
from archive.services.archive_service import ArchiveService

from .conftest import convalidate_for_test
from .test_eliminacion_atomicity import sembrar_sello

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


_PRONTO = 30  # días: dentro de la ventana de renovación (400 por omisión)
_LEJOS = 3650  # 10 años: fuera de la ventana


@asynccontextmanager
async def _fase_contra(conn: asyncpg.Connection, slug: str) -> AsyncIterator[None]:
    """La fase y storage leen por `acquire_tenant`, sin pool en este carril: la MISMA
    conexión del test con el `search_path` del tenant."""

    @asynccontextmanager
    async def _tenant(_slug: str) -> AsyncIterator[asyncpg.Connection]:
        await conn.execute(f'SET search_path = "{tenant_schema(slug)}"')
        yield conn

    with (
        patch.object(indice_reconciliation, "list_tenants_conservacion", new=AsyncMock(return_value=[slug])),
        patch.object(indice_reconciliation, "get_pool", return_value=None),
        patch.object(indice_reconciliation, "acquire_tenant", _tenant),
        patch("orpycamcp_common.database.acquire_tenant", _tenant),
    ):
        yield


# ---------------------------------------------------------------------------
# (a) Filtro CT ESTRUCTURAL -- una serie E/S/M NUNCA se renueva.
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


# ---------------------------------------------------------------------------
# (b) La fase entera: renueva los sellos de TODOS los hechos de un expediente CT, y
# ninguno de E, de un lote, aún pendiente o lejos de vencer.
# ---------------------------------------------------------------------------


@pytest.mark.integration
async def test_run_once_seal_renovacion_renews_every_ct_seal_with_the_real_trd_total(
    tenant_ctx: tuple[str, asyncpg.Connection],
) -> None:
    slug, conn = tenant_ctx
    ct_id, _ = await _seed_expediente_indice_firmado(conn, slug, "itest sellos CT", disposition="CT")
    e_id, _ = await _seed_expediente_indice_firmado(conn, slug, "itest sellos E", disposition="E")
    ct, e = str(ct_id), str(e_id)
    tid = str(uuid.uuid4())

    async def _sello(event: str, owner_type: str, owner_id: str, exp: str | None, **kw) -> uuid.UUID:
        return await sembrar_sello(
            conn,
            slug,
            event=event,
            owner_type=owner_type,
            owner_id=owner_id,
            expediente_id=exp,
            retain_until_dias=kw.pop("dias", _PRONTO),
            **kw,
        )

    renovables = {
        await _sello("expediente_closed", "expediente", ct, ct),
        await _sello("transfer_received", "transferencia", tid, ct),
        await _sello("transfer_signature", "transferencia", f"{tid}:recibe", ct),
        await _sello("transfer_exception", "acto", str(uuid.uuid4()), ct),
        await _sello("transfer_exception", "acto", f"revocacion:{uuid.uuid4()}", ct),
        await _sello("signature_renewed", "firma", f"{uuid.uuid4()}:1", ct),
    }
    # Lo que NO se renueva: la serie E, lejos de vencer, aún pending, y el de un lote
    # de eliminación (sin expediente: storage ni lo lista).
    await _sello("expediente_closed", "expediente", e, e)
    await _sello("transfer_received", "transferencia", str(uuid.uuid4()), e)
    await _sello("transfer_signature", "transferencia", f"{tid}:entrega", ct, dias=_LEJOS)
    await _sello("transfer_signature", "transferencia", f"{tid}:elabora", ct, status="pending")
    await _sello("elimination_act_signed", "lote", str(uuid.uuid4()), None)

    with patch("storage.api.renew_seal", new=AsyncMock(return_value=object())) as renew:
        async with _fase_contra(conn, slug):
            summary = await indice_reconciliation.run_once_seal_renovacion()

    assert summary == {"vistos": len(renovables), "renovados": len(renovables), "fallidos": 0}
    assert {c.kwargs["seal_id"] for c in renew.await_args_list} == renovables
    # Ventana rodante con el total de la TRD real (15 + 10 años) desde hoy.
    assert {c.kwargs["retencion_anios"] for c in renew.await_args_list} == {25}
    assert {c.kwargs["tenant_slug"] for c in renew.await_args_list} == {slug}


@pytest.mark.integration
async def test_run_once_seal_renovacion_isolates_a_failing_seal(
    tenant_ctx: tuple[str, asyncpg.Connection],
) -> None:
    slug, conn = tenant_ctx
    ct_id, _ = await _seed_expediente_indice_firmado(conn, slug, "itest sello falla", disposition="CT")
    ct = str(ct_id)
    falla = await sembrar_sello(
        conn, slug, event="expediente_closed", owner_type="expediente", owner_id=ct,
        expediente_id=ct, retain_until_dias=_PRONTO,
    )
    sigue = await sembrar_sello(
        conn, slug, event="transfer_received", owner_type="transferencia",
        owner_id=str(uuid.uuid4()), expediente_id=ct, retain_until_dias=_PRONTO + 1,
    )

    async def _renew(**kw):
        if kw["seal_id"] == falla:
            raise RuntimeError("storage caído para este sello")
        return object()

    with patch("storage.api.renew_seal", new=AsyncMock(side_effect=_renew)) as renew:
        async with _fase_contra(conn, slug):
            summary = await indice_reconciliation.run_once_seal_renovacion()

    assert summary == {"vistos": 2, "renovados": 1, "fallidos": 1}
    assert {c.kwargs["seal_id"] for c in renew.await_args_list} == {falla, sigue}
