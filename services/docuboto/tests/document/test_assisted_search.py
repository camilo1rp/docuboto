# OrpycaMCP — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
# Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
# Contacto: aurigadl@gmail.com
#
# Software libre: este archivo se distribuye bajo la Licencia Pública General
# Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
# conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
# SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.

"""Buscar asistido y antecedentes en modo local (ADR-046, ADR-055 §7): texto completo.

La búsqueda de texto completo se sustituye por un doble que anota con qué se le llamó:
así se prueba también qué pide la ruta (texto, tamaño, tenant, actor) y no solo el
mapeo de la respuesta. La delegación al proveedor se prueba con un doble de
`knowledge.api.delegated_search`.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from typing import Any
from unittest.mock import AsyncMock

import asyncpg
import pytest

from document.routers import assisted_search as rutas
from document.routers.assisted_search import PRECEDENTS_ADVISORY, PRECEDENTS_ADVISORY_PPI
from knowledge import api as knowledge_api
from knowledge.core.rechequeo import Hallazgo

USER_ID = "00000000-0000-4000-8000-0000000000a1"
TENANT_HEADERS = {"X-Tenant-Slug": "demo", "X-User-Id": USER_ID}

pytestmark = pytest.mark.asyncio


def _hit(tracking: str, subject: str, *, rank: float = 0.5) -> dict:
    return {
        "id": str(uuid.uuid4()),
        "tracking_number": tracking,
        "doc_type": "E",
        "subject": subject,
        "sender_name": "Ana",
        "sender_entity": None,
        "doc_class": None,
        "dest_dept": None,
        "status": "radicado",
        "registered_at": "2026-10-01T10:00:00Z",
        "rank": rank,
    }


@pytest.fixture(autouse=True)
def _gates_abiertos_y_sin_proveedor(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> None:
    """Gates abiertos (ADR-037) y entidad sin proveedor: responde el índice local.

    Los gates en sí se prueban en `test_assisted_search_gates.py`.
    """
    from orpycamcp_common import clearance as gate

    from knowledge.core import clearance

    monkeypatch.setattr(gate, "check_permission", AsyncMock(return_value=True))
    monkeypatch.setattr(clearance, "asistente_habilitado", AsyncMock(return_value=True))
    monkeypatch.setattr(knowledge_api, "delegated_search", AsyncMock(return_value=None))


@pytest.fixture
def document_service(monkeypatch: pytest.MonkeyPatch) -> Callable[..., list[dict]]:
    """Instala una búsqueda de texto completo simulada; devuelve con qué se le llamó."""

    def instalar(responder: Callable[[dict], list[dict]]) -> list[dict]:
        recibidas: list[dict] = []

        async def full_text(_conn: Any, **kwargs: Any) -> list[dict]:
            recibidas.append(kwargs)
            return responder(kwargs)

        monkeypatch.setattr(rutas, "_full_text", full_text)
        return recibidas

    return instalar


def _por_q(respuestas: dict[str, list[dict]]) -> Callable[[dict], list[dict]]:
    return lambda pedido: respuestas.get(pedido["q"], [])


# --- /semantic ------------------------------------------------------------------


async def test_semantic_busca_el_texto_completo_como_el_usuario(client_with_conn, document_service) -> None:
    client, _ = client_with_conn
    recibidas = document_service(_por_q({"contrato obra": [_hit("2026-E-1", "Contrato de obra", rank=0.8)]}))

    resp = await client.post(
        "/api/v1/search/semantic",
        json={"query": "contrato obra", "top_k": 7},
        headers={**TENANT_HEADERS, "Authorization": "Bearer jwt-del-usuario"},
    )

    assert resp.status_code == 200, resp.text
    [hit] = resp.json()
    assert hit["source_type"] == "radicado"
    assert hit["source_ref"] == "2026-E-1"
    assert hit["texto"] == "Contrato de obra"
    assert hit["score"] == 0.8
    assert hit["origin"] == "local_index"
    assert hit["metadata"]["doc_type"] == "E"

    [req] = recibidas
    assert req["q"] == "contrato obra"
    assert req["size"] == 7
    # Como el usuario: su identidad, la que resolvió el middleware.
    assert str(req["actor"]) == TENANT_HEADERS["X-User-Id"]
    assert req["tenant_slug"] == "demo"


async def test_semantic_sin_busqueda_es_503_no_una_lista_vacia(client_with_conn, document_service) -> None:
    client, _ = client_with_conn

    def caido(_pedido: dict) -> list[dict]:
        raise asyncpg.PostgresConnectionError("caída")

    document_service(caido)
    resp = await client.post("/api/v1/search/semantic", json={"query": "contrato"}, headers=TENANT_HEADERS)

    assert resp.status_code == 503
    assert resp.json()["detail"]["error"] == "search_unavailable"


# --- /precedents ----------------------------------------------------------------


async def test_precedents_por_texto(client_with_conn, document_service) -> None:
    client, _ = client_with_conn
    document_service(_por_q({"licencia": [_hit("2026-E-2", "Licencia de construcción", rank=0.4)]}))

    resp = await client.post("/api/v1/search/precedents", json={"query": "licencia"}, headers=TENANT_HEADERS)

    assert resp.status_code == 200, resp.text
    cuerpo = resp.json()
    assert cuerpo["antecedentes"] == [
        {"source_type": "radicado", "source_ref": "2026-E-2", "snippet": "Licencia de construcción", "score": 0.4}
    ]
    assert cuerpo["advisory"] == PRECEDENTS_ADVISORY
    assert cuerpo["origin"] == "local_index"


async def test_precedents_por_radicado_busca_por_su_asunto_y_lo_excluye(
    client_with_conn, document_service
) -> None:
    client, _ = client_with_conn
    pivote = _hit("2026-E-9", "Solicitud de licencia de construcción")
    otros = [_hit(f"2026-E-{i}", "Licencia de construcción", rank=0.5 - i / 100) for i in range(1, 4)]
    consulta = "solicitud or licencia or construcción"
    recibidas = document_service(_por_q({"2026-E-9": [pivote], consulta: [pivote, *otros]}))

    resp = await client.post(
        "/api/v1/search/precedents", json={"radicado_ref": "2026-E-9", "top_k": 2}, headers=TENANT_HEADERS
    )

    assert resp.status_code == 200, resp.text
    refs = [a["source_ref"] for a in resp.json()["antecedentes"]]
    assert refs == ["2026-E-1", "2026-E-2"]
    assert [r["q"] for r in recibidas] == ["2026-E-9", consulta]
    assert recibidas[1]["size"] == 3


async def test_precedents_de_un_radicado_invisible_es_404_neutro(client_with_conn, document_service) -> None:
    """La búsqueda como el usuario ya excluyó lo que excede el clearance: «no existe» y «no puede
    verlo» llegan igual, como lista sin el número exacto."""
    client, _ = client_with_conn
    document_service(_por_q({"2026-E-9": [_hit("2026-E-90", "Otro")]}))

    resp = await client.post(
        "/api/v1/search/precedents", json={"radicado_ref": "2026-E-9"}, headers=TENANT_HEADERS
    )

    assert resp.status_code == 404
    assert resp.json()["detail"]["error"] == "antecedente_source_not_found"


async def test_precedents_de_otro_source_type_es_404(client_with_conn, document_service) -> None:
    client, _ = client_with_conn
    recibidas = document_service(_por_q({}))

    resp = await client.post(
        "/api/v1/search/precedents",
        json={"radicado_ref": "EXP-1", "source_type": "expediente"},
        headers=TENANT_HEADERS,
    )

    assert resp.status_code == 404
    assert recibidas == []


@pytest.mark.parametrize("cuerpo", [{"query": "licencia", "radicado_ref": "R-1"}, {}])
async def test_precedents_exige_exactamente_uno(client_with_conn, cuerpo) -> None:
    client, _ = client_with_conn
    resp = await client.post("/api/v1/search/precedents", json=cuerpo, headers=TENANT_HEADERS)
    assert resp.status_code == 422


# --- delegación al proveedor -------------------------------------------------------


def _delega(monkeypatch: pytest.MonkeyPatch, *hallazgos: Hallazgo) -> AsyncMock:
    delegada = AsyncMock(return_value=tuple(hallazgos))

    async def prohibido(*_a: Any, **_k: Any) -> list[dict]:
        raise AssertionError("no debía ir al índice local")

    monkeypatch.setattr(knowledge_api, "delegated_search", delegada)
    monkeypatch.setattr(rutas, "_full_text", prohibido)
    return delegada


async def test_semantic_publica_el_origen_cuando_delega(client_with_conn, monkeypatch) -> None:
    client, conn = client_with_conn
    delegada = _delega(monkeypatch, Hallazgo(uuid.uuid4(), "2026-E-1", "cita viva", 0.9, 2, None))
    scope = uuid.uuid4()

    resp = await client.post(
        "/api/v1/search/semantic",
        json={"query": "contrato", "top_k": 4, "record_ref": str(scope)},
        headers=TENANT_HEADERS,
    )

    assert resp.status_code == 200, resp.text
    [hit] = resp.json()
    assert (hit["origin"], hit["source_ref"], hit["texto"]) == ("ppi", "2026-E-1", "cita viva")
    assert hit["metadata"] == {"page": 2, "attachment_ref": None}
    [llamada] = delegada.await_args_list
    assert llamada.args == (conn,)
    assert llamada.kwargs == {
        "tenant_slug": "demo",
        "actor": uuid.UUID(USER_ID),
        "text": "contrato",
        "limit": 4,
        "scope": scope,
    }


async def test_precedents_delegados_excluyen_el_pivote_y_lo_dicen(
    client_with_conn, document_service, monkeypatch
) -> None:
    """El pivote se resuelve en el texto completo; los antecedentes, en el proveedor."""
    client, _ = client_with_conn
    pivote = _hit("2026-E-9", "Solicitud de licencia")
    document_service(_por_q({"2026-E-9": [pivote]}))
    delegada = AsyncMock(
        return_value=(
            Hallazgo(uuid.UUID(pivote["id"]), "2026-E-9", "el propio pivote", 0.99, None, None),
            Hallazgo(uuid.uuid4(), "2026-E-3", "licencia previa", 0.7, None, None),
        )
    )
    monkeypatch.setattr(knowledge_api, "delegated_search", delegada)

    resp = await client.post(
        "/api/v1/search/precedents", json={"radicado_ref": "2026-E-9", "top_k": 1}, headers=TENANT_HEADERS
    )

    assert resp.status_code == 200, resp.text
    cuerpo = resp.json()
    assert [a["source_ref"] for a in cuerpo["antecedentes"]] == ["2026-E-3"]
    assert (cuerpo["origin"], cuerpo["advisory"]) == ("ppi", PRECEDENTS_ADVISORY_PPI)
    assert delegada.await_args.kwargs["text"] == "solicitud or licencia"
    assert delegada.await_args.kwargs["limit"] == 2
