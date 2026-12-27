# OrpycaMCP — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
# Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
# Contacto: aurigadl@gmail.com
#
# Software libre: este archivo se distribuye bajo la Licencia Pública General
# Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
# conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
# SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.

"""Un fallo del disco o de la BD al subir llega como `StorageError`, no como un 500 crudo."""

from __future__ import annotations

from unittest.mock import AsyncMock, patch

import asyncpg
import pytest

from storage import api as storage_api
from tests.storage.conftest import TENANT_SLUG


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("pieza", "fallo"),
    [
        ("storage.core.blobs.put", OSError(28, "No space left on device", "/srv/datos/secreto")),
        (
            "storage.repositories.file_repository.FileRepository.create",
            asyncpg.PostgresConnectionError("conexión perdida"),
        ),
    ],
    ids=["disco", "bd"],
)
async def test_el_fallo_del_almacen_es_storage_error(client, pieza: str, fallo: Exception) -> None:
    with (
        patch("storage.core.blobs.put", new=AsyncMock()),
        patch(pieza, new=AsyncMock(side_effect=fallo)),
        pytest.raises(storage_api.StorageError) as exc,
    ):
        await storage_api.upload_file(
            tenant_slug=TENANT_SLUG, filename="e.png", mime_type="image/png", data=b"x"
        )
    assert exc.value.__cause__ is fallo
    # Hay llamantes que devuelven este mensaje al cliente.
    assert "/srv/datos" not in str(exc.value)
