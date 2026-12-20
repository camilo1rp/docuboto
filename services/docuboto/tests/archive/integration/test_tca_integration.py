# OrpycaMCP — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
# Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
# Contacto: aurigadl@gmail.com
#
# Software libre: este archivo se distribuye bajo la Licencia Pública General
# Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
# conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
# SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.

"""La TCA (ADR-055 §2) contra Postgres REAL.

Lo que un doble no puede decir: que el trigger niega escribirla fuera de borrador aunque
se salte el servicio, que los CHECK aceptan lo que el servicio acepta, que una versión
nueva nace con la TCA de la que sustituye sin tocar la convalidada, y que solo se
publica la de lo que rige.
"""

from __future__ import annotations

import uuid
from datetime import date
from unittest.mock import AsyncMock, patch

import asyncpg
import pytest
from fastapi import HTTPException
from orpycamcp_common.database import tenant_schema

from archive.schemas.archive import (
    TrdSerieAprobar,
    TrdSerieConvalidar,
    TrdSerieCreate,
    TrdSerieVersionCreate,
)
from archive.schemas.tca import TcaUpsert
from archive.services.archive_service import ArchiveService
from archive.services.public_instruments_service import PublicInstrumentsService
from archive.services.tca_service import TcaService
from tenant import api as tenant_api

pytestmark = pytest.mark.integration

_ACTA = TrdSerieAprobar(acta_comite="Acta itest", fecha_aprobacion_comite=date(2026, 1, 1))
_CONV = TrdSerieConvalidar(
    acto_administrativo="Resolución itest",
    fecha_convalidacion=date(2026, 3, 1),
    instancia_convalidante="Consejo itest",
)
_CLASIFICADA = TcaUpsert(access_level=3, reserve_cause="art18_a_intimidad", legal_norm="Ley 1581 de 2012 art. 5")
_RESERVADA = TcaUpsert(
    access_level=2,
    reserve_cause="art19_b_seguridad_publica",
    legal_norm="Ley 1712 de 2014 art. 19",
    reserve_term_months=60,
)


async def _convalidar(archive: ArchiveService, code: str, version: int) -> None:
    await archive.aprobar_trd_serie_version(code, version, _ACTA, actor=None)
    await archive.convalidar_trd_serie_version(code, version, _CONV, actor=None)


@pytest.mark.asyncio
async def test_la_tca_vive_y_muere_con_su_version(tenant_con_organigrama) -> None:
    slug, conn = tenant_con_organigrama
    archive = ArchiveService(conn, slug)
    tca = TcaService(conn, slug)
    publico = PublicInstrumentsService(conn, slug)
    code = f"T{uuid.uuid4().hex[:6]}"

    v1 = await archive.create_trd_serie(
        TrdSerieCreate(
            code=code,
            name=f"itest {code}",
            disposition="CT",
            archivo_gestion_years=2,
            archivo_central_years=8,
            dependencias_productoras=[110],
        ),
        actor=None,
    )
    entrada = await tca.put(v1.id, _CLASIFICADA, actor=None)
    assert entrada.access_category == "clasificada"
    assert await publico.tca() is None, "en borrador no rige: no se publica"

    await _convalidar(archive, code, 1)
    with pytest.raises(HTTPException) as exc:
        await tca.put(v1.id, _RESERVADA, actor=None)
    assert exc.value.status_code == 409

    # El trigger niega aunque se salte el servicio.
    schema = tenant_schema(slug)
    for sql in (
        f'UPDATE "{schema}".trd_series_tca SET access_level = 1, reserve_cause = NULL, legal_norm = NULL WHERE trd_serie_id = $1',
        f'DELETE FROM "{schema}".trd_series_tca WHERE trd_serie_id = $1',
    ):
        with pytest.raises(asyncpg.CheckViolationError, match="trd_tca_inmutable"):
            async with conn.transaction():  # savepoint: el fallo no aborta la del fixture
                await conn.execute(sql, v1.id)

    tabla = await publico.tca()
    assert tabla is not None
    assert [(e.code, e.version, e.access_category, e.cause.code if e.cause else None) for e in tabla.entries] == [
        (code, 1, "clasificada", "art18_a_intimidad")
    ]
    with patch.object(tenant_api, "published_pinar", new=AsyncMock(return_value=None)):
        indice = await publico.index()
    assert ("tca", None) in [(i.kind, i.code) for i in indice.instruments]

    # Versión nueva: nace con la TCA de la vigente, y cambiarla no toca la convalidada.
    v2 = await archive.create_trd_serie_version(code, TrdSerieVersionCreate(), actor=None)
    copiada = await tca.get(v2.id)
    assert copiada is not None and copiada.reserve_cause and copiada.reserve_cause.code == "art18_a_intimidad"
    await tca.put(v2.id, _RESERVADA, actor=None)
    assert (await tca.get(v1.id)).access_level == 3
    assert (await tca.get(v2.id)).reserve_term_months == 60
    tabla = await publico.tca()
    assert [e.version for e in tabla.entries] == [1], "la v2 sigue en borrador: rige la v1"


@pytest.mark.asyncio
async def test_los_check_niegan_lo_que_el_servicio_niega(tenant_con_organigrama) -> None:
    slug, conn = tenant_con_organigrama
    code = f"C{uuid.uuid4().hex[:6]}"
    serie = await ArchiveService(conn, slug).create_trd_serie(
        TrdSerieCreate(code=code, name="itest", disposition="CT", archivo_gestion_years=2, archivo_central_years=8,
                       dependencias_productoras=[110]),
        actor=None,
    )
    schema = tenant_schema(slug)
    insert = (
        f'INSERT INTO "{schema}".trd_series_tca '
        "(trd_serie_id, access_level, reserve_cause, legal_norm, reserve_term_months) VALUES ($1, $2, $3, $4, $5)"
    )
    for fila in (
        (3, "art18_a_intimidad", "Ley 1581 de 2012", 12),  # clasificada con plazo
        (2, "art19_b_seguridad_publica", "Ley 1712 de 2014", None),  # reservada sin plazo
        (2, "art19_b_seguridad_publica", "Ley 1712 de 2014", 181),  # más de 15 años
        (3, "art19_b_seguridad_publica", "Ley 1712 de 2014", None),  # causal de otro nivel
        (3, "art18_a_intimidad", "porque sí", None),  # norma sin patrón
        (1, None, "Ley 1712 de 2014", None),  # pública con norma
    ):
        with pytest.raises(asyncpg.CheckViolationError):
            async with conn.transaction():
                await conn.execute(insert, serie.id, *fila)
    await conn.execute(insert, serie.id, 2, "art19_b_seguridad_publica", "Ley 1712 de 2014", 180)
