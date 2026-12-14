# OrpycaMCP — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
# Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
# Contacto: aurigadl@gmail.com
#
# Software libre: este archivo se distribuye bajo la Licencia Pública General
# Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
# conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
# SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.

"""`/api/v1/seals` (ADR-050 PR 2b-3): el gate, el enrutado y lo que se recorta.

Mockeado: el SQL de la cola lo cubre `integration/test_seal_requests_sql.py` y el de
los sellos `tests/storage/integration/test_seal_real_sql.py`.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from unittest.mock import AsyncMock, patch

import pytest

from tests.archive.conftest import TENANT_HEADERS

_NOW = datetime(2026, 12, 1, tzinfo=UTC)


def _sello(**kw) -> dict:
    base = {
        "id": uuid.uuid4(),
        "event": "expediente_closed",
        "owner_type": "expediente",
        "owner_id": "11111111-1111-1111-1111-111111111111",
        "expediente_id": "11111111-1111-1111-1111-111111111111",
        "status": "pending",
        "retain_until": _NOW,
        "deferred_reason": None,
        "legal_hold": False,
        "attempts": 3,
        "next_attempt_at": _NOW,
        "last_error": "S3Error",
        "created_at": _NOW,
        "sealed_at": None,
        "renewed_at": None,
        "objects_total": 2,
        "objects_sealed": 1,
    }
    base.update(kw)
    return base


@pytest.mark.asyncio
async def test_sin_admin_nivel_3_es_403_sin_tocar_storage(client_with_conn) -> None:
    client, mock_conn = client_with_conn
    mock_conn.fetchval.return_value = False  # D-08 denegado

    with patch("storage.api.list_seals", new=AsyncMock()) as listar:
        response = await client.get("/api/v1/seals", headers=TENANT_HEADERS)

    assert response.status_code == 403
    listar.assert_not_awaited()


@pytest.mark.asyncio
async def test_la_lista_recorta_el_expediente_reservado_y_nombra_el_visible(client_with_conn) -> None:
    client, mock_conn = client_with_conn
    mock_conn.fetchval.return_value = True
    mock_conn.fetchrow.return_value = None  # resolve_caller_clearance → pública
    visible = _sello(expediente_id="22222222-2222-2222-2222-222222222222", owner_type="transferencia", owner_id="t1")
    reservado = _sello()
    mock_conn.fetch.return_value = [
        {"id": "22222222-2222-2222-2222-222222222222", "code": "EXP-2026-0001"},
        {"id": "11111111-1111-1111-1111-111111111111", "code": None},
    ]

    with patch(
        "storage.api.list_seals", new=AsyncMock(return_value=([visible, reservado], 7))
    ) as listar:
        response = await client.get("/api/v1/seals?status=all&size=5", headers=TENANT_HEADERS)

    assert response.status_code == 200, response.text
    assert listar.await_args.kwargs == {"tenant_slug": "demo", "status": None, "limit": 5, "offset": 0}
    assert response.headers["X-Total-Count"] == "7"
    a, b = response.json()
    assert (a["expediente_code"], a["reserved"], a["owner_id"]) == ("EXP-2026-0001", False, "t1")
    assert (b["expediente_id"], b["owner_id"], b["expediente_code"], b["reserved"]) == (
        None,
        None,
        None,
        True,
    )


@pytest.mark.asyncio
async def test_reintentar_una_peticion_no_cae_en_la_ruta_del_sello(client_with_conn) -> None:
    """`POST /seals/requests/retry` no puede atraparla `POST /seals/{seal_id}/retry`."""
    client, mock_conn = client_with_conn
    mock_conn.fetchval.return_value = True

    with patch(
        "archive.services.seal_admin_service.SealAdminService.retry_request",
        new=AsyncMock(return_value="pedido"),
    ) as retry:
        response = await client.post(
            "/api/v1/seals/requests/retry",
            json={"event": "transfer_signature", "request_id": "t1:archivista"},
            headers=TENANT_HEADERS,
        )

    assert response.status_code == 200, response.text
    assert response.json() == {
        "event": "transfer_signature",
        "request_id": "t1:archivista",
        "result": "pedido",
    }
    assert retry.await_args.args[1:] == ("transfer_signature", "t1:archivista")


@pytest.mark.asyncio
async def test_reintentar_un_hecho_que_archive_no_sigue_es_422(client_with_conn) -> None:
    client, mock_conn = client_with_conn
    mock_conn.fetchval.return_value = True

    response = await client.post(
        "/api/v1/seals/requests/retry",
        json={"event": "signature_renewed", "request_id": "x"},
        headers=TENANT_HEADERS,
    )

    assert response.status_code == 422


@pytest.mark.asyncio
async def test_reintentar_un_sello_ya_sellado_es_404(client_with_conn) -> None:
    client, mock_conn = client_with_conn
    mock_conn.fetchval.return_value = True
    seal_id = uuid.uuid4()

    with patch("storage.api.retry_seal", new=AsyncMock(return_value=False)) as retry:
        response = await client.post(f"/api/v1/seals/{seal_id}/retry", headers=TENANT_HEADERS)

    assert response.status_code == 404
    assert response.json()["detail"]["error"] == "seal_not_pending"
    assert retry.await_args.kwargs == {
        "tenant_slug": "demo",
        "seal_id": seal_id,
        "actor_id": TENANT_HEADERS["X-User-Id"],
    }


@pytest.mark.asyncio
async def test_almacen_caido_es_503(client_with_conn) -> None:
    client, mock_conn = client_with_conn
    mock_conn.fetchval.return_value = True

    with patch("storage.api.seal_summary", new=AsyncMock(side_effect=RuntimeError("pool"))):
        response = await client.get("/api/v1/seals/summary", headers=TENANT_HEADERS)

    assert response.status_code == 503
    assert response.json()["detail"]["error"] == "storage_unavailable"
