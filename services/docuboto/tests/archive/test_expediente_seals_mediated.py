# OrpycaMCP — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
# Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
# Contacto: aurigadl@gmail.com
#
# Software libre: este archivo se distribuye bajo la Licencia Pública General
# Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
# conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
# SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.

"""`GET /expedientes/{id}/seals` (ADR-050): los sellos del expediente, mediados por
archive con el MISMO gate que tenía el AIP — `USUA_PERM_EXPEDIENTE` y clearance VIGENTE
del expediente (RF-SEG-08), 404 neutro si no es visible, 503 si el almacén falla, y
pista de acceso `archive.seals_viewed` (RF-BUS-10).

Call sequence (ArchiveService.get_seals):
  fetchval — D-08 gate (require_permission)
  fetchrow — resolve_caller_clearance (caller_clearance)
  fetchrow — get_expediente_by_id (visibilidad, filtrada por clearance)
  [storage_api.get_expediente_seals — mockeado]
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from unittest.mock import AsyncMock, patch

import pytest
from httpx import AsyncClient

from tests.archive.conftest import EXPEDIENTE_ID, TENANT_HEADERS, make_expediente_record

_URL = f"/api/v1/expedientes/{EXPEDIENTE_ID}/seals"
_NOW = datetime(2026, 3, 16, tzinfo=UTC)


def _sello() -> dict:
    """Lo que devuelve `storage.api.get_expediente_seals`: la fila de `seal` y sus `seal_object`,
    con columnas que la respuesta no expone (attempts, file_id, version_id…)."""
    return {
        "id": uuid.uuid4(),
        "event": "expediente_closed",
        "owner_type": "expediente",
        "owner_id": str(EXPEDIENTE_ID),
        "status": "sealed",
        "retain_until": datetime(2036, 3, 15, tzinfo=UTC),
        "deferred_reason": None,
        "retention_mode": "COMPLIANCE",
        "legal_hold": False,
        "metadata": {"expediente_code": "EXP-2024-0001"},
        "manifest_file_id": uuid.uuid4(),
        "manifest_sha256": "a" * 64,
        "manifest_firma_id": uuid.uuid4(),
        "attempts": 1,
        "next_attempt_at": _NOW,
        "last_error": None,
        "requested_by": "system",
        "created_at": datetime(2026, 3, 15, tzinfo=UTC),
        "sealed_at": _NOW,
        "renewed_at": None,
        "objects": [
            {
                "seal_id": uuid.uuid4(),
                "file_id": uuid.uuid4(),
                "sha256": "b" * 64,
                "role": "index",
                "name": "indice-firmado.xml",
                "size": 2048,
                "mime_type": "application/xml",
                "version_id": "v1",
                "sealed_at": _NOW,
            }
        ],
    }


@pytest.mark.asyncio
async def test_get_seals_visible_devuelve_los_sellos_con_sus_objetos(
    client_with_conn: tuple[AsyncClient, AsyncMock],
) -> None:
    client, mock_conn = client_with_conn
    exp = make_expediente_record(exp_id=EXPEDIENTE_ID, nivel_seguridad=3)
    mock_conn.fetchval.return_value = True  # D-08: USUA_PERM_EXPEDIENTE
    mock_conn.fetchrow.side_effect = [{"is_root": True, "max_level": None}, exp]
    sello = _sello()

    with patch("storage.api.get_expediente_seals", new=AsyncMock(return_value=[sello])) as get_seals:
        response = await client.get(_URL, headers=TENANT_HEADERS)

    assert response.status_code == 200
    get_seals.assert_awaited_once_with(
        tenant_slug="demo", expediente_id=str(EXPEDIENTE_ID)
    )
    (body,) = response.json()
    assert set(body) == {
        "id", "event", "status", "retain_until", "legal_hold", "deferred_reason",
        "manifest_sha256", "sealed_at", "created_at", "last_error", "objects",
    }
    assert body["id"] == str(sello["id"])
    assert body["event"] == "expediente_closed"
    assert body["status"] == "sealed"
    assert body["manifest_sha256"] == "a" * 64
    assert body["objects"] == [
        {
            "role": "index",
            "name": "indice-firmado.xml",
            "sha256": "b" * 64,
            "size": 2048,
            "sealed_at": _NOW.isoformat().replace("+00:00", "Z"),
        }
    ]


@pytest.mark.asyncio
async def test_get_seals_sin_sello_todavia_es_lista_vacia(
    client_with_conn: tuple[AsyncClient, AsyncMock],
) -> None:
    client, mock_conn = client_with_conn
    mock_conn.fetchval.return_value = True
    mock_conn.fetchrow.side_effect = [None, make_expediente_record(exp_id=EXPEDIENTE_ID)]

    with patch("storage.api.get_expediente_seals", new=AsyncMock(return_value=[])):
        response = await client.get(_URL, headers=TENANT_HEADERS)

    assert response.status_code == 200
    assert response.json() == []


@pytest.mark.asyncio
async def test_get_seals_por_encima_del_clearance_es_404_neutro_sin_tocar_storage(
    client_with_conn: tuple[AsyncClient, AsyncMock],
) -> None:
    client, mock_conn = client_with_conn
    mock_conn.fetchval.return_value = True
    mock_conn.fetchrow.side_effect = [None, None]  # get_expediente_by_id filtrado: no visible

    with patch("storage.api.get_expediente_seals", new=AsyncMock()) as get_seals:
        response = await client.get(_URL, headers=TENANT_HEADERS)

    assert response.status_code == 404
    assert response.json()["detail"]["error"] == "expediente_not_found"
    get_seals.assert_not_awaited()


@pytest.mark.asyncio
async def test_get_seals_sin_permiso_es_403(client_with_conn: tuple[AsyncClient, AsyncMock]) -> None:
    client, mock_conn = client_with_conn
    mock_conn.fetchval.return_value = False  # D-08 denegado

    with patch("storage.api.get_expediente_seals", new=AsyncMock()) as get_seals:
        response = await client.get(_URL, headers=TENANT_HEADERS)

    assert response.status_code == 403
    get_seals.assert_not_awaited()


@pytest.mark.asyncio
async def test_get_seals_almacen_caido_es_503(client_with_conn: tuple[AsyncClient, AsyncMock]) -> None:
    client, mock_conn = client_with_conn
    mock_conn.fetchval.return_value = True
    mock_conn.fetchrow.side_effect = [None, make_expediente_record(exp_id=EXPEDIENTE_ID)]

    with patch("storage.api.get_expediente_seals", new=AsyncMock(side_effect=RuntimeError("pool caído"))):
        response = await client.get(_URL, headers=TENANT_HEADERS)

    assert response.status_code == 503
    assert response.json()["detail"]["error"] == "storage_unavailable"


@pytest.mark.asyncio
async def test_get_seals_deja_asiento_de_acceso(client_with_conn: tuple[AsyncClient, AsyncMock]) -> None:
    from archive.services import archive_service as _svc

    client, mock_conn = client_with_conn
    exp = make_expediente_record(exp_id=EXPEDIENTE_ID, nivel_seguridad=1)
    mock_conn.fetchval.return_value = True
    mock_conn.fetchrow.side_effect = [None, exp]
    append = AsyncMock()

    with (
        patch("storage.api.get_expediente_seals", new=AsyncMock(return_value=[_sello()])),
        patch.object(_svc.audit, "append", append),
    ):
        response = await client.get(_URL, headers={**TENANT_HEADERS, "X-Canal": "ui"})

    assert response.status_code == 200
    append.assert_awaited_once()
    kw = append.await_args.kwargs
    assert kw["action"] == "archive.seals_viewed"
    assert kw["object_type"] == "expediente"
    assert kw["object_ref"] == exp["code"]
    assert kw["canal"] == "ui"
