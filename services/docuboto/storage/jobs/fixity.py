# OrpycaMCP — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
# Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
# Contacto: aurigadl@gmail.com
#
# Software libre: este archivo se distribuye bajo la Licencia Pública General
# Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
# conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
# SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.

"""Verificación periódica de fixity (ADR-050, «Consecuencias»).

Por entidad, cuando le toca según su plan de preservación:

1. **Disco.** Rehash de cada blob que una fila de ``files`` nombra. ``missing``: el
   fichero no está; ``corrupt``: sus bytes ya no dan su huella.
2. **Réplica.** Para cada blob marcado como replicado, el almacén tiene que
   declararlo con la misma huella y el mismo tamaño. Si falta o no coincide, la
   fila vuelve a ``replicated_at = NULL`` y el bucle de réplica lo sube otra vez.
3. **Sellados.** Cada objeto sellado (ADR-050 §1) tiene que seguir en el bucket
   ``-sealed`` con su huella y con retención o hold. Si no, su sello vuelve a
   ``pending`` y el bucle ``seal-pending`` lo sella otra vez.
4. **Huérfanos de la réplica.** Lo que está en la nube y ninguna fila nombra (una
   recolección cuyo borrado remoto falló) se borra, con la misma edad mínima que
   el disco.

Cada pasada deja una fila en ``fixity_run`` y un asiento ``fixity.checked`` con los
conteos. Esta verificación solo informa y re-encola la réplica: no repara el disco.
"""

from __future__ import annotations

import json
import logging
from datetime import UTC, datetime, timedelta
from typing import Any

from orpycamcp_common import audit
from orpycamcp_common.database import acquire_tenant, get_pool

from docuboto.config import storage as settings
from storage.core import blobs, cloud
from storage.jobs.format_migration import list_active_tenants
from storage.repositories.seal_repository import SealRepository

logger = logging.getLogger(__name__)

_SERVICE = "storage-service"
_MAX_PROBLEMAS = 100


async def period_days(conn) -> int:
    """La periodicidad del plan vigente, o la del despliegue si no hay plan."""
    dias = await conn.fetchval(
        "SELECT periodicidad_fixity_dias FROM preservacion_plan ORDER BY version DESC LIMIT 1"
    )
    return int(dias) if dias else settings.fixity_default_period_days


async def is_due(conn, *, now: datetime | None = None) -> bool:
    """¿Le toca? Cuenta solo las pasadas terminadas: una que murió a medias se repite."""
    ultima = await conn.fetchval(
        "SELECT max(started_at) FROM fixity_run WHERE finished_at IS NOT NULL"
    )
    if ultima is None:
        return True
    now = now or datetime.now(tz=UTC)
    return now - ultima >= timedelta(days=await period_days(conn))


async def check_tenant(
    conn, slug: str, *, replica_enabled: bool, sealed_enabled: bool = False
) -> dict[str, Any]:
    """Una pasada completa de la entidad. ``conn`` apunta a su esquema."""
    run_id = await conn.fetchval("INSERT INTO fixity_run DEFAULT VALUES RETURNING id")
    c = {
        "blobs_checked": 0,
        "blobs_missing": 0,
        "blobs_corrupt": 0,
        "replicas_checked": 0,
        "replicas_missing": 0,
        "replicas_mismatch": 0,
        "replica_orphans_deleted": 0,
        "sealed_checked": 0,
        "sealed_missing": 0,
        "sealed_mismatch": 0,
    }
    problemas: list[dict[str, str | None]] = []

    def anotar(sha256: str, donde: str, estado: str, detalle: str | None = None) -> None:
        if len(problemas) < _MAX_PROBLEMAS:
            problemas.append(
                {"sha256": sha256, "where": donde, "status": estado, "detail": detalle}
            )

    filas = await conn.fetch(
        "SELECT sha256, max(file_size) AS size, bool_or(replicated_at IS NOT NULL) AS replicated "
        "FROM files GROUP BY sha256"
    )
    for fila in filas:
        sha256 = fila["sha256"]
        c["blobs_checked"] += 1
        try:
            if await blobs.rehash(sha256, slug=slug) != sha256:
                c["blobs_corrupt"] += 1
                anotar(sha256, "disk", "corrupt")
        except blobs.BlobNoEncontrado:
            c["blobs_missing"] += 1
            anotar(sha256, "disk", "missing")

        if not (replica_enabled and fila["replicated"]):
            continue
        c["replicas_checked"] += 1
        r = await cloud.check(sha256, slug=slug, size=fila["size"])
        if r.status == "ok":
            continue
        c["replicas_missing" if r.status == "missing" else "replicas_mismatch"] += 1
        anotar(sha256, "replica", r.status, r.detail)
        await conn.execute("UPDATE files SET replicated_at = NULL WHERE sha256 = $1", sha256)

    if sealed_enabled:
        for obj in await SealRepository(conn).sealed_objects():
            c["sealed_checked"] += 1
            r = await cloud.check_sealed(obj["sha256"], slug=slug, size=obj["size"])
            if r.status == "ok":
                continue
            c["sealed_missing" if r.status == "missing" else "sealed_mismatch"] += 1
            anotar(obj["sha256"], "sealed", r.status, r.detail)
            # Vuelve a sellarse: el objeto, y su sello a pendiente (bloquea la disposición).
            await conn.execute(
                "UPDATE seal_object SET sealed_at = NULL WHERE sha256 = $1", obj["sha256"]
            )
            await conn.execute(
                "UPDATE seal SET status = 'pending', next_attempt_at = now() WHERE id IN "
                "(SELECT seal_id FROM seal_object WHERE sha256 = $1)",
                obj["sha256"],
            )

    if replica_enabled:
        nombrados = {f["sha256"] for f in filas}
        limite = datetime.now(tz=UTC) - timedelta(seconds=blobs.EDAD_MINIMA_S)
        for clave, fecha in (await cloud.listed(slug)).items():
            if clave in nombrados or (fecha is not None and fecha > limite):
                continue
            # Una fila nueva pudo nombrarlo después de leer `filas`: se re-comprueba.
            if await conn.fetchval("SELECT 1 FROM files WHERE sha256 = $1 LIMIT 1", clave):
                continue
            await cloud.delete(clave, slug=slug)
            c["replica_orphans_deleted"] += 1

    await conn.execute(
        "UPDATE fixity_run SET finished_at = now(), blobs_checked = $2, blobs_missing = $3, "
        "blobs_corrupt = $4, replicas_checked = $5, replicas_missing = $6, "
        "replicas_mismatch = $7, replica_orphans_deleted = $8, problems = $9::jsonb, "
        "sealed_checked = $10, sealed_missing = $11, sealed_mismatch = $12 "
        "WHERE id = $1",
        run_id,
        c["blobs_checked"],
        c["blobs_missing"],
        c["blobs_corrupt"],
        c["replicas_checked"],
        c["replicas_missing"],
        c["replicas_mismatch"],
        c["replica_orphans_deleted"],
        json.dumps(problemas),
        c["sealed_checked"],
        c["sealed_missing"],
        c["sealed_mismatch"],
    )
    await audit.append(
        conn,
        tenant_slug=slug,
        service=_SERVICE,
        action="fixity.checked",
        object_type="fixity_run",
        object_ref=str(run_id),
        canal="system",
        payload=c,
    )
    if c["blobs_missing"] or c["blobs_corrupt"] or c["sealed_missing"] or c["sealed_mismatch"]:
        logger.error("fixity: tenant=%s tiene blobs dañados o ausentes: %s", slug, c)
    return {"run_id": run_id, **c, "problems": problemas}


async def run_once() -> dict[str, int]:
    """Una pasada sobre las entidades activas a las que les toca."""
    total = {"tenants_checked": 0, "tenants_skipped": 0, "tenants_failed": 0}
    for slug in await list_active_tenants(get_pool()):
        try:
            async with acquire_tenant(slug) as conn:
                if not await is_due(conn):
                    total["tenants_skipped"] += 1
                    continue
                await check_tenant(
                    conn,
                    slug,
                    replica_enabled=settings.blob_replica_enabled,
                    sealed_enabled=settings.preservation_enabled,
                )
        except Exception:
            logger.exception("fixity: falló la pasada de tenant=%s", slug)
            total["tenants_failed"] += 1
            continue
        total["tenants_checked"] += 1
    return total
