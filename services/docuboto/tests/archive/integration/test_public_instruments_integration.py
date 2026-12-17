# OrpycaMCP — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
# Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
# Contacto: aurigadl@gmail.com
#
# Software libre: este archivo se distribuye bajo la Licencia Pública General
# Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
# conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
# SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.


"""Instrumentos publicados (ADR-055 §1) contra Postgres REAL.

Lo que un mock no puede decir: que las consultas corren contra las vistas de verdad, que
una serie solo se publica tras el circuito de convalidación (no en borrador ni aprobada),
que la vista separa TRD de TVD, que la subserie se encuentra por el código del padre y que
el PINAR publicado es el que ejecuta o, si no hay, el último aprobado.
"""

from __future__ import annotations

import uuid
import xml.etree.ElementTree as ET
from datetime import date
from unittest.mock import AsyncMock, patch

import pytest
from orpycamcp_common.database import tenant_schema

from archive.schemas.archive import TrdSerieAprobar, TrdSerieConvalidar, TrdSerieCreate
from archive.services.archive_service import ArchiveService
from archive.services.public_instruments_service import (
    CCD_XML_NS,
    PublicInstrumentsService,
    ccd_csv,
    ccd_xml,
)
from tenant import api as tenant_api
from tenant.repositories.pinar_repository import PinarRepository

pytestmark = pytest.mark.integration

_ACTA = TrdSerieAprobar(acta_comite="Acta itest", fecha_aprobacion_comite=date(2026, 1, 1))
_CONV = TrdSerieConvalidar(
    acto_administrativo="Resolución itest",
    fecha_convalidacion=date(2026, 3, 1),
    instancia_convalidante="Consejo itest",
)


async def _serie(archive: ArchiveService, code: str, **kw):
    return await archive.create_trd_serie(
        TrdSerieCreate(
            code=code,
            name=f"itest {code}",
            disposition="CT",
            archivo_gestion_years=2,
            archivo_central_years=8,
            **kw,
        ),
        actor=None,
    )


async def _convalidar(archive: ArchiveService, code: str) -> None:
    await archive.aprobar_trd_serie_version(code, 1, _ACTA, actor=None)
    await archive.convalidar_trd_serie_version(code, 1, _CONV, actor=None)


@pytest.mark.asyncio
async def test_solo_se_publica_la_serie_convalidada_con_su_subserie_y_su_productora(
    tenant_con_organigrama,
) -> None:
    slug, conn = tenant_con_organigrama
    archive = ArchiveService(conn, slug)
    publico = PublicInstrumentsService(conn, slug)
    code, borrador, aprobada = (f"P{uuid.uuid4().hex[:6]}" for _ in range(3))

    padre = await _serie(archive, code, dependencias_productoras=[110])
    await _serie(archive, f"{code}.1", parent_id=padre.id)
    await _serie(archive, borrador, dependencias_productoras=[120])
    await _serie(archive, aprobada, dependencias_productoras=[120])
    await archive.aprobar_trd_serie_version(aprobada, 1, _ACTA, actor=None)

    assert await publico.series("TRD", code) is None, "en borrador no rige"
    await _convalidar(archive, code)
    await _convalidar(archive, f"{code}.1")

    serie = await publico.series("TRD", code)
    assert serie is not None and serie.status == "convalidada"
    assert serie.administrative_act == "Resolución itest"
    assert serie.convalidating_body == "Consejo itest"
    assert [(p.code, p.name) for p in serie.producers] == [(110, "Subdirección Administrativa")]
    assert [s.code for s in serie.subseries] == [f"{code}.1"]

    assert await publico.series("TRD", borrador) is None
    assert await publico.series("TRD", aprobada) is None, "aprobada sin convalidar no rige"
    assert await publico.series("TVD", code) is None, "la vista TVD no ve una serie TRD"
    assert await publico.series("TRD", f"{code}.1") is None, "una subserie no es una ruta raíz"

    with patch.object(tenant_api, "published_pinar", new=AsyncMock(return_value=None)):
        indice = await publico.index()
    assert indice.entity.name == "Fondo de Desarrollo de Cundinamarca"
    rutas = [(i.kind, i.code) for i in indice.instruments]
    assert rutas == [("ccd", None), ("trd", code)]

    cuadro = await publico.ccd()
    assert cuadro is not None and cuadro.avisos == []
    raiz = ET.fromstring(ccd_xml(cuadro))
    codigos = [s.get("code") for s in raiz.iter(f"{{{CCD_XML_NS}}}series")]
    assert codigos == [code], "ni el borrador ni la aprobada entran al cuadro público"
    assert f"{code}.1" in ccd_csv(cuadro)


@pytest.mark.asyncio
async def test_sin_ninguna_serie_que_rija_no_hay_ccd(tenant_con_organigrama) -> None:
    slug, conn = tenant_con_organigrama
    await _serie(ArchiveService(conn, slug), f"B{uuid.uuid4().hex[:6]}", dependencias_productoras=[110])
    assert await PublicInstrumentsService(conn, slug).ccd() is None


@pytest.mark.asyncio
async def test_el_pinar_publicado_es_el_que_ejecuta_o_el_ultimo_aprobado(tenant_ctx) -> None:
    slug, conn = tenant_ctx
    await conn.execute(f'SET search_path TO "{tenant_schema(slug)}"')
    repo = PinarRepository(conn)
    assert await repo.get_published_plan() is None

    for version, estado in ((1, "aprobado"), (2, "en_ejecucion"), (3, "aprobado"), (4, "borrador"), (5, "cerrado")):
        await conn.execute(
            "INSERT INTO pinar_plan (version, estado) VALUES ($1, $2)", version, estado
        )
    assert (await repo.get_published_plan())["version"] == 2, "el que ejecuta, aunque haya uno aprobado después"

    await conn.execute("UPDATE pinar_plan SET estado = 'cerrado' WHERE version = 2")
    assert (await repo.get_published_plan())["version"] == 3, "sin ejecución, el último aprobado"

    await conn.execute("UPDATE pinar_plan SET estado = 'cerrado' WHERE estado = 'aprobado'")
    assert await repo.get_published_plan() is None, "ni el borrador ni los cerrados"
