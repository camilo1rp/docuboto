# OrpycaMCP — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
# Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
# Contacto: aurigadl@gmail.com
#
# Software libre: este archivo se distribuye bajo la Licencia Pública General
# Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
# conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
# SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.

"""Bucle ``seal-pending``: sella lo que los hechos registraron (ADR-050 §1).

Por entidad, toma los sellos ``pending`` cuyo turno llegó (``claim_due``, con
``SKIP LOCKED`` para que dos réplicas no trabajen el mismo) y los procesa. Un
fallo deja el sello pendiente con backoff; nunca se rinde.
"""

from __future__ import annotations

import logging

from orpycamcp_common.database import acquire_tenant, get_pool

from storage.jobs.format_migration import list_active_tenants
from storage.repositories.seal_repository import SealRepository
from storage.services.seal_service import SealService

logger = logging.getLogger(__name__)


async def _repair_hold_drift(conn, slug: str, servicio: SealService) -> int:
    """Expedientes cuyos sellos no casan con su registro de holds (un `sync_legal_hold`
    que falló tras fijar o levantar). Se alinean con el lock EXCLUSIVO del hold, el
    mismo que toman fijar y levantar."""
    from storage.services.preservation_worm_service import _worm_lock_key

    expedientes = await conn.fetch(
        "SELECT DISTINCT s.owner_id FROM seal s WHERE s.owner_type = 'expediente' "
        "AND s.legal_hold <> (s.deferred_reason IS NOT NULL OR EXISTS ("
        "SELECT 1 FROM preservacion_legal_hold h "
        "WHERE h.expediente_id = s.owner_id AND h.levantado_at IS NULL))"
    )
    cambiados = 0
    for fila in expedientes:
        clave = _worm_lock_key(slug, fila["owner_id"], "legal_hold")
        if not await conn.fetchval("SELECT pg_try_advisory_lock($1)", clave):
            continue  # alguien fija o levanta ahora mismo: ya sincroniza él
        try:
            cambiados += await servicio.sync_legal_hold(fila["owner_id"], actor=None)
        except Exception:
            logger.warning("seal-pending: no se pudo alinear el hold de %s", fila["owner_id"], exc_info=True)
        finally:
            await conn.execute("SELECT pg_advisory_unlock($1)", clave)
    return cambiados


async def run_once(*, batch_size: int) -> dict[str, int]:
    total = {"tenants": 0, "sealed": 0, "pending": 0, "holds_synced": 0}
    for slug in await list_active_tenants(get_pool()):
        try:
            async with acquire_tenant(slug) as conn:
                servicio = SealService(conn, slug)
                for seal_id in await SealRepository(conn).claim_due(batch_size):
                    total[await servicio.process(seal_id)] += 1
                total["holds_synced"] += await _repair_hold_drift(conn, slug, servicio)
        except Exception:
            logger.exception("seal-pending: falló la pasada de tenant=%s", slug)
            continue
        total["tenants"] += 1
    return total
