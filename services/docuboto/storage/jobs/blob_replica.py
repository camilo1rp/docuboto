# OrpycaMCP — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
# Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
# Contacto: aurigadl@gmail.com
#
# Software libre: este archivo se distribuye bajo la Licencia Pública General
# Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
# conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
# SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.

"""Bucle de réplica: sube a la nube los blobs que aún no están (ADR-050 §1).

Toma los sha256 distintos de las filas de ``files`` con ``replicated_at IS NULL``,
los sube (:func:`storage.core.cloud.replicate`) y marca TODAS las filas que nombran
ese contenido. Un fallo queda en su blob y en su entidad: se reintenta en la pasada
siguiente, sin backoff, porque la réplica es idempotente y barata de reintentar.
"""

from __future__ import annotations

import logging

from orpycamcp_common.database import acquire_tenant, get_pool

from storage.core import blobs, cloud
from storage.jobs.format_migration import list_active_tenants

logger = logging.getLogger(__name__)


async def replicate_tenant(conn, slug: str, *, batch_size: int) -> dict[str, int]:
    """Una tanda de la entidad. ``conn`` apunta a su esquema."""
    resumen = {"replicated": 0, "missing": 0, "failed": 0}
    shas = await conn.fetch(
        "SELECT DISTINCT sha256 FROM files WHERE replicated_at IS NULL LIMIT $1", batch_size
    )
    for fila in shas:
        sha256 = fila["sha256"]
        try:
            version_id = await cloud.replicate(sha256, slug=slug)
        except blobs.BlobNoEncontrado:
            # Una fila sin bytes: no se arregla reintentando. La verificación de
            # fixity la reporta como «missing»; aquí solo se cuenta.
            logger.error("réplica: el blob %s de tenant=%s no está en disco", sha256, slug)
            resumen["missing"] += 1
            continue
        except Exception:
            logger.warning("réplica: falló el blob %s de tenant=%s", sha256, slug, exc_info=True)
            resumen["failed"] += 1
            continue
        await conn.execute(
            "UPDATE files SET replicated_at = now(), replica_version_id = $2 "
            "WHERE sha256 = $1 AND replicated_at IS NULL",
            sha256,
            version_id,
        )
        resumen["replicated"] += 1
    return resumen


async def run_once(*, batch_size: int) -> dict[str, int]:
    """Una pasada sobre todas las entidades activas."""
    total = {"tenants": 0, "replicated": 0, "missing": 0, "failed": 0}
    for slug in await list_active_tenants(get_pool()):
        try:
            async with acquire_tenant(slug) as conn:
                r = await replicate_tenant(conn, slug, batch_size=batch_size)
        except Exception:
            logger.exception("réplica: falló la pasada de tenant=%s", slug)
            continue
        total["tenants"] += 1
        for k, v in r.items():
            total[k] += v
    return total
