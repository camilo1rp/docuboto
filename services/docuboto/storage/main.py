# OrpycaMCP — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
# Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
# Contacto: aurigadl@gmail.com
#
# Software libre: este archivo se distribuye bajo la Licencia Pública General
# Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
# conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
# SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.

"""
storage-service — FastAPI application factory.

Responsibilities:
- File upload/download for radicado anexos (attachments)
- SHA-256 deduplication per author; the bytes live on local disk,
  content-addressed (`storage.core.blobs`, ADR-050)
- Tenant-isolated storage: PostgreSQL schema per tenant + a disk tree per tenant
"""

import logging

from docuboto.config import storage as settings
from storage.core import blobs
from storage.routers.preservacion import router as preservacion_router
from storage.routers.storage import router as storage_router
from storage.services.storage_service import StorageService

logger = logging.getLogger(__name__)


def _descargar_para_migracion(slug: str):
    """Los bytes del origen. Mismo camino que la ruta manual del router: el job
    decide a QUIÉN le toca migrar, no cómo se lee el disco."""

    async def _descargar(record) -> bytes:
        return await blobs.get(record.sha256, slug=slug)

    return _descargar


def _subir_para_migracion(conn, slug: str):
    """El derivado entra como ARTEFACTO DE SISTEMA, no como anexo: nadie lo
    aportó, lo produjo la preservación."""

    async def _subir(origen, contenido: bytes, formato: str):
        nombre = f"{origen.filename.rsplit('.', 1)[0]}-{formato.replace('/', '')}.pdf"
        respuesta, _creado, _ = await StorageService(conn, slug).upload(
            filename=nombre,
            mime_type="application/pdf",
            content=contenido,
            uploaded_by=None,
            formatos_admitidos=settings.allowed_system_mime_set,
        )
        return respuesta.id

    return _subir


DOMAIN_ROUTERS = (storage_router, preservacion_router)


