# OrpycaMCP — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
# Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
# Contacto: aurigadl@gmail.com
#
# Software libre: este archivo se distribuye bajo la Licencia Pública General
# Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
# conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
# SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.

"""Aviso periódico de pasos vencidos (RF-FLU-07): `scan_overdue` por cada entidad.

Avisa una vez por paso: `flow_steps.overdue_notified` se marca en la transacción del aviso.
"""

from __future__ import annotations

import logging

from orpycamcp_common.database import acquire_tenant, get_pool

from workflow.services.workflow_service import WorkflowService

logger = logging.getLogger(__name__)


async def run_once() -> dict[str, int]:
    """Una barrida. El fallo de una entidad no deja sin avisar a las demás."""
    async with get_pool().acquire() as conn:
        slugs = [r["slug"] for r in await conn.fetch("SELECT slug FROM public.tenants")]
    summary = {"alerted": 0, "failed": 0}
    for slug in slugs:
        try:
            async with acquire_tenant(slug) as conn:
                summary["alerted"] += await WorkflowService(conn, slug).scan_overdue()
        except Exception:
            summary["failed"] += 1
            logger.warning("vencidos: barrida fallida para tenant=%s", slug, exc_info=True)
    return summary
