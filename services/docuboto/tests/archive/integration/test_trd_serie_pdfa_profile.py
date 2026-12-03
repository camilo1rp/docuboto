# OrpycaMCP — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
# Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
# Contacto: aurigadl@gmail.com
#
# Software libre: este archivo se distribuye bajo la Licencia Pública General
# Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
# conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
# SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.

"""Perfil PDF/A configurable por serie/TRD (E10 debt, follow-up de
Increment C2b, RF-FIR-15) contra Postgres REAL.

Complementa `tests/test_trd_series_pdfa_profile.py` (Pydantic/HTTP, mockeado):
aquí se prueba lo que un mock NO puede demostrar --

  (a) la persistencia REAL de `trd_series.pdfa_profile` a través de
      `ArchiveService.create_trd_serie`/`update_trd_serie`/
      `ArchiveRepository.get_trd_serie_by_id`;
  (b) el CHECK de `trd_series.pdfa_profile` (última línea fail-closed, defensa en
      profundidad tras la validación Pydantic) rechazando un valor fuera de
      whitelist inyectado por SQL crudo (bypass deliberado de la capa
      Pydantic, mismo criterio que `test_seal_renovacion_ct_filter.py`
      prueba el filtro CT "en la consulta SQL, no en el código Python");

Gating: `RUN_INTEGRATION=1` + Postgres real (ver CLAUDE.md de este servicio
y el docstring de `tests/integration/conftest.py`).
"""

from __future__ import annotations

import uuid

import asyncpg
import pytest
from orpycamcp_common.database import tenant_schema

from archive.schemas.archive import TrdSerieCreate, TrdSerieUpdate
from archive.services.archive_service import ArchiveService

from .conftest import DSN

# ---------------------------------------------------------------------------
# (a) Persistencia real: CRUD de la serie con perfil.
# ---------------------------------------------------------------------------


@pytest.mark.integration
async def test_create_and_read_serie_with_pdfa_profile_persists_real_postgres(
    tenant_ctx: tuple[str, asyncpg.Connection],
) -> None:
    slug, conn = tenant_ctx
    archive = ArchiveService(conn, slug)

    created = await archive.create_trd_serie(
        TrdSerieCreate(
            code=f"PDA{uuid.uuid4().hex[:6]}",
            name="itest serie con perfil 2u",
            pdfa_profile="2u",
            archivo_gestion_years=5,
            archivo_central_years=5,
        ),
        actor=None,
    )
    assert created.pdfa_profile == "2u"

    # Releída con una conexión NUEVA -- confirma que quedó comprometida en BD
    # (no solo devuelta desde la fila del INSERT en la misma transacción).
    other_conn = await asyncpg.connect(dsn=DSN)
    try:
        await other_conn.execute(f'SET search_path = "{tenant_schema(slug)}"')
        reread = await ArchiveService(other_conn, slug).get_trd_serie(created.id)
    finally:
        await other_conn.close()
    assert reread.pdfa_profile == "2u"


@pytest.mark.integration
async def test_create_serie_without_pdfa_profile_persists_null_real_postgres(
    tenant_ctx: tuple[str, asyncpg.Connection],
) -> None:
    slug, conn = tenant_ctx
    archive = ArchiveService(conn, slug)

    created = await archive.create_trd_serie(
        TrdSerieCreate(code=f"PDN{uuid.uuid4().hex[:6]}", name="itest serie sin perfil", archivo_gestion_years=5, archivo_central_years=5),
        actor=None,
    )

    assert created.pdfa_profile is None
    reread = await archive.get_trd_serie(created.id)
    assert reread.pdfa_profile is None


@pytest.mark.integration
async def test_update_serie_sets_pdfa_profile_real_postgres(
    tenant_ctx: tuple[str, asyncpg.Connection],
) -> None:
    slug, conn = tenant_ctx
    archive = ArchiveService(conn, slug)
    created = await archive.create_trd_serie(
        TrdSerieCreate(code=f"PDU{uuid.uuid4().hex[:6]}", name="itest serie a actualizar", archivo_gestion_years=5, archivo_central_years=5),
        actor=None,
    )
    assert created.pdfa_profile is None

    updated = await archive.update_trd_serie(
        created.id, TrdSerieUpdate(pdfa_profile="3b"), actor=None
    )
    assert updated.pdfa_profile == "3b"

    reread = await archive.get_trd_serie(created.id)
    assert reread.pdfa_profile == "3b"


# ---------------------------------------------------------------------------
# (b) CHECK de la migración 035 -- última línea fail-closed, BYPASS
# deliberado de la validación Pydantic (SQL crudo).
# ---------------------------------------------------------------------------


@pytest.mark.integration
async def test_check_constraint_rejects_invalid_pdfa_profile_raw_sql(
    tenant_ctx: tuple[str, asyncpg.Connection],
) -> None:
    slug, conn = tenant_ctx
    schema = tenant_schema(slug)

    async with conn.transaction():
        await conn.execute(f'SET LOCAL search_path = "{schema}"')
        with pytest.raises(asyncpg.exceptions.CheckViolationError):
            await conn.execute(
                "INSERT INTO trd_series (code, name, pdfa_profile, archivo_gestion_years, archivo_central_years) VALUES ($1, $2, $3, 5, 5)",
                f"BAD{uuid.uuid4().hex[:6]}",
                "itest serie perfil inválido (bypass Pydantic)",
                "9z",
            )


@pytest.mark.integration
async def test_check_constraint_accepts_null_and_all_valid_profiles_raw_sql(
    tenant_ctx: tuple[str, asyncpg.Connection],
) -> None:
    slug, conn = tenant_ctx
    schema = tenant_schema(slug)
    profiles = [None, "1a", "1b", "2a", "2b", "2u", "3a", "3b", "3u"]

    async with conn.transaction():
        await conn.execute(f'SET LOCAL search_path = "{schema}"')
        for profile in profiles:
            code = f"OK{uuid.uuid4().hex[:6]}"
            row = await conn.fetchrow(
                "INSERT INTO trd_series (code, name, pdfa_profile, archivo_gestion_years, archivo_central_years) VALUES ($1, $2, $3, 5, 5) "
                "RETURNING pdfa_profile",
                code,
                f"itest serie perfil {profile!r}",
                profile,
            )
            assert row["pdfa_profile"] == profile
