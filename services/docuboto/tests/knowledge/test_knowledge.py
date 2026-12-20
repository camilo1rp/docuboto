# OrpycaMCP — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
# Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
# Contacto: aurigadl@gmail.com
#
# Software libre: este archivo se distribuye bajo la Licencia Pública General
# Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
# conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
# SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.

"""Lo que ya no responde knowledge (ADR-051 §2, ADR-055 §7).

Buscar y antecedentes viven en document (`tests/document/test_assisted_search.py`);
aquí solo queda comprobar que las rutas viejas no siguen vivas.
"""

from __future__ import annotations

import uuid

import pytest

from tests.knowledge.conftest import TENANT_HEADERS

pytestmark = pytest.mark.asyncio


async def test_las_rutas_retiradas_ya_no_existen(client_with_conn) -> None:
    client, _ = client_with_conn
    for metodo, ruta in (
        ("POST", "/api/v1/knowledge/search"),  # ADR-055 §7: /api/v1/search/semantic
        ("POST", "/api/v1/knowledge/antecedentes"),  # ADR-055 §7: /api/v1/search/precedents
        ("POST", "/api/v1/knowledge/rag"),
        ("GET", "/api/v1/knowledge/availability"),
        ("GET", "/api/v1/knowledge/transmission"),
    ):
        resp = await client.request(metodo, ruta, headers=TENANT_HEADERS)
        assert resp.status_code in (404, 405), ruta  # ADR-051 §2, ADR-055 §7
    ingest = await client.post("/api/v1/knowledge/ingest", json={}, headers=TENANT_HEADERS)
    aceptar = await client.post(f"/api/v1/knowledge/suggestions/{uuid.uuid4()}/aceptar", headers=TENANT_HEADERS)
    assert ingest.status_code == 404
    assert aceptar.status_code == 404
