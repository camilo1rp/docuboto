# OrpycaMCP — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
# Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
# Contacto: aurigadl@gmail.com
#
# Software libre: este archivo se distribuye bajo la Licencia Pública General
# Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
# conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
# SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.

"""ADR-055 §4 contra Postgres REAL: la serie no se convalida sin plantilla."""

from __future__ import annotations

import uuid
from datetime import date

import pytest
from fastapi import HTTPException

from archive.schemas.archive import (
    ExpedienteCreate,
    TrdSerieAprobar,
    TrdSerieConvalidar,
    TrdSerieCreate,
)
from archive.services.archive_service import ArchiveService
from tests.archive.integration.conftest import declarar_plantilla_serie

pytestmark = [pytest.mark.integration, pytest.mark.sin_plantilla_automatica]

_ACTA = TrdSerieAprobar(acta_comite="Acta itest", fecha_aprobacion_comite=date(2026, 1, 1))
_CONV = TrdSerieConvalidar(
    acto_administrativo="Resolución itest",
    fecha_convalidacion=date(2026, 3, 1),
    instancia_convalidante="Consejo itest",
)


async def _serie(archive: ArchiveService, code: str):
    return await archive.create_trd_serie(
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


@pytest.mark.asyncio
async def test_convalidar_sin_plantilla_es_409(tenant_con_organigrama) -> None:
    slug, conn = tenant_con_organigrama
    archive = ArchiveService(conn, slug)
    code = f"M{uuid.uuid4().hex[:6]}"
    serie = await _serie(archive, code)
    await archive.aprobar_trd_serie_version(code, 1, _ACTA, actor=None)

    with pytest.raises(HTTPException) as exc:
        await archive.convalidar_trd_serie_version(code, 1, _CONV, actor=None)
    assert exc.value.status_code == 409
    assert exc.value.detail["error"] == "trd_serie_sin_plantilla"
    assert await conn.fetchval("SELECT estado FROM trd_series WHERE id = $1", serie.id) == "aprobada"


@pytest.mark.asyncio
async def test_con_plantilla_se_convalida_y_se_abre_expediente(tenant_con_organigrama) -> None:
    slug, conn = tenant_con_organigrama
    archive = ArchiveService(conn, slug)
    code = f"M{uuid.uuid4().hex[:6]}"
    serie = await _serie(archive, code)
    await declarar_plantilla_serie(conn, serie.id)
    await archive.aprobar_trd_serie_version(code, 1, _ACTA, actor=None)
    conv = await archive.convalidar_trd_serie_version(code, 1, _CONV, actor=None)
    assert conv.estado == "convalidada"

    exp = await archive.create_expediente(
        ExpedienteCreate(name="itest con plantilla", trd_serie_id=serie.id),
        opened_by=None,
    )
    assert exp.trd_serie_id == serie.id


@pytest.mark.asyncio
async def test_abrir_expediente_sin_plantilla_es_422(tenant_con_organigrama) -> None:
    slug, conn = tenant_con_organigrama
    archive = ArchiveService(conn, slug)
    code = f"M{uuid.uuid4().hex[:6]}"
    serie = await _serie(archive, code)

    with pytest.raises(HTTPException) as exc:
        await archive.create_expediente(
            ExpedienteCreate(name="itest sin plantilla", trd_serie_id=serie.id),
            opened_by=None,
        )
    assert exc.value.status_code == 422
    assert exc.value.detail["error"] == "metadatos_no_declarados"
