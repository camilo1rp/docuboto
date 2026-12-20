# OrpycaMCP — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
# Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
# Contacto: aurigadl@gmail.com
#
# Software libre: este archivo se distribuye bajo la Licencia Pública General
# Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
# conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
# SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.

"""ADR-055 §4 contra Postgres REAL: un tipo sin plantilla no radica; el import sí, marcado."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

import pytest
from fastapi import HTTPException
from orpycamcp_common.database import tenant_schema

from document.schemas.document import DocumentCreate
from document.services.document_service import DocumentService

pytestmark = pytest.mark.integration


async def _en(tenant_ctx):
    slug, conn = tenant_ctx
    await conn.execute(f'SET search_path TO "{tenant_schema(slug)}"')
    return slug, conn


@pytest.mark.asyncio
async def test_radicar_tipo_sin_plantilla_es_422(tenant_ctx) -> None:
    slug, conn = await _en(tenant_ctx)
    await conn.execute(
        "INSERT INTO tipos_documentales (code, nombre) VALUES ('SIN-META', 'Sin metadatos')"
    )
    with pytest.raises(HTTPException) as exc:
        await DocumentService(conn, slug).create(
            DocumentCreate(
                doc_type="E",
                subject="Sin plantilla",
                doc_class="SIN-META",
                dest_dept_code=1,
            ),
            registered_by=None,
        )
    assert exc.value.status_code == 422
    assert exc.value.detail["error"] == "metadatos_no_declarados"


@pytest.mark.asyncio
async def test_el_import_marca_inherited_metadata(tenant_ctx) -> None:
    slug, conn = await _en(tenant_ctx)
    from document.repositories.import_repository import ImportRepository

    rid = await ImportRepository(conn).insert_radicado(
        {
            "tracking_number": f"2020-EXT-E-{uuid.uuid4().hex[:6]}",
            "doc_type": "E",
            "year": 2020,
            "sequence": 1,
            "subject": "Histórico",
            "tenant_code": "EXT",
            "nivel_seguridad": 1,
            "registered_at": datetime.now(tz=UTC),
            "metadata": {"legado": True},
        }
    )
    assert await conn.fetchval(
        "SELECT inherited_metadata FROM radicados WHERE id = $1", rid
    )
