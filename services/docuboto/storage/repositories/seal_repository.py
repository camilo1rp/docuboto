# OrpycaMCP — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
# Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
# Contacto: aurigadl@gmail.com
#
# Software libre: este archivo se distribuye bajo la Licencia Pública General
# Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
# conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
# SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.

"""Tablas ``seal`` y ``seal_object`` (ADR-050, ``migrations/tenant/330_seal.sql``).

La conexión llega con el ``search_path`` de la entidad: la fija quien la abre
(``acquire_tenant`` o ``StorageService``).
"""

from __future__ import annotations

import json
import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Any

import asyncpg

#: Backoff de un sello pendiente: 1, 2, 4, … minutos, con techo de un día. Nunca
#: se rinde: un hecho consumado tiene que acabar sellado.
_BACKOFF_TECHO_MIN = 24 * 60


@dataclass(frozen=True)
class SealArtifact:
    """Lo que el dueño pide sellar: un ``files.id`` y su papel en el sello."""

    file_id: uuid.UUID
    role: str
    name: str | None = None


class SealRepository:
    def __init__(self, conn: asyncpg.Connection) -> None:
        self._conn = conn

    async def create(
        self,
        *,
        event: str,
        owner_type: str,
        owner_id: str,
        expediente_id: str | None,
        retain_until: datetime | None,
        deferred_reason: str | None,
        retention_mode: str,
        legal_hold: bool,
        metadata: dict[str, Any],
        requested_by: str | None,
        objects: list[dict[str, Any]],
    ) -> tuple[uuid.UUID, bool]:
        """Crea el sello y sus objetos. Idempotente por (event, owner): si ya existe
        devuelve el suyo y ``False``."""
        async with self._conn.transaction():
            seal_id = await self._conn.fetchval(
                "INSERT INTO seal (event, owner_type, owner_id, expediente_id, retain_until, "
                "deferred_reason, retention_mode, legal_hold, metadata, requested_by) "
                "VALUES ($1, $2, $3, $10, $4, $5, $6, $7, $8::jsonb, $9) "
                "ON CONFLICT (event, owner_type, owner_id) DO NOTHING RETURNING id",
                event,
                owner_type,
                owner_id,
                retain_until,
                deferred_reason,
                retention_mode,
                legal_hold,
                json.dumps(metadata),
                requested_by,
                expediente_id,
            )
            if seal_id is None:
                existente = await self._conn.fetchval(
                    "SELECT id FROM seal WHERE event = $1 AND owner_type = $2 AND owner_id = $3",
                    event,
                    owner_type,
                    owner_id,
                )
                return existente, False
            await self._conn.executemany(
                "INSERT INTO seal_object (seal_id, file_id, sha256, role, name, size, mime_type) "
                "VALUES ($1, $2, $3, $4, $5, $6, $7)",
                [
                    (
                        seal_id,
                        o["file_id"],
                        o["sha256"],
                        o["role"],
                        o["name"],
                        o["size"],
                        o["mime_type"],
                    )
                    for o in objects
                ],
            )
        return seal_id, True

    async def get(self, seal_id: uuid.UUID) -> asyncpg.Record | None:
        return await self._conn.fetchrow("SELECT * FROM seal WHERE id = $1", seal_id)

    async def objects(self, seal_id: uuid.UUID) -> list[asyncpg.Record]:
        return await self._conn.fetch(
            "SELECT * FROM seal_object WHERE seal_id = $1 ORDER BY role, name, file_id", seal_id
        )

    async def for_owner(self, owner_type: str, owner_id: str) -> list[asyncpg.Record]:
        return await self._conn.fetch(
            "SELECT * FROM seal WHERE owner_type = $1 AND owner_id = $2 ORDER BY created_at",
            owner_type,
            owner_id,
        )

    async def for_expediente(self, expediente_id: str) -> list[asyncpg.Record]:
        """Todos los sellos que pertenecen al expediente: su contenido, el acta de su
        transferencia, sus firmas (lo que un hold suyo tiene que alcanzar)."""
        return await self._conn.fetch(
            "SELECT * FROM seal WHERE expediente_id = $1 ORDER BY created_at", expediente_id
        )

    async def containing_file(self, file_id) -> list[asyncpg.Record]:
        """Los sellos que contienen ese archivo (para heredar su retención)."""
        return await self._conn.fetch(
            "SELECT s.* FROM seal s JOIN seal_object o ON o.seal_id = s.id WHERE o.file_id = $1",
            file_id,
        )

    async def mark_object_sealed(
        self, seal_id: uuid.UUID, file_id: uuid.UUID, version_id: str | None
    ) -> None:
        await self._conn.execute(
            "UPDATE seal_object SET sealed_at = now(), version_id = $3 "
            "WHERE seal_id = $1 AND file_id = $2",
            seal_id,
            file_id,
            version_id,
        )

    async def set_manifest(
        self,
        seal_id: uuid.UUID,
        *,
        file_id: uuid.UUID,
        sha256: str,
        size: int,
        firma_id: uuid.UUID,
    ) -> None:
        async with self._conn.transaction():
            await self._conn.execute(
                "UPDATE seal SET manifest_file_id = $2, manifest_sha256 = $3, "
                "manifest_firma_id = $4 WHERE id = $1",
                seal_id,
                file_id,
                sha256,
                firma_id,
            )
            await self._conn.execute(
                "INSERT INTO seal_object (seal_id, file_id, sha256, role, name, size, mime_type) "
                "VALUES ($1, $2, $3, 'manifest', 'manifest.xml', $4, 'application/xml') "
                "ON CONFLICT (seal_id, file_id) DO NOTHING",
                seal_id,
                file_id,
                sha256,
                size,
            )

    async def mark_sealed(self, seal_id: uuid.UUID) -> bool:
        return (
            await self._conn.execute(
                "UPDATE seal SET status = 'sealed', sealed_at = now(), last_error = NULL "
                "WHERE id = $1 AND status = 'pending'",
                seal_id,
            )
        ).endswith(" 1")

    async def record_failure(self, seal_id: uuid.UUID, error: str) -> int:
        """Anota el fallo y aplaza el siguiente intento. Devuelve los intentos."""
        return await self._conn.fetchval(
            "UPDATE seal SET attempts = attempts + 1, last_error = $2, "
            "next_attempt_at = now() + make_interval(mins => LEAST(power(2, attempts)::int, $3)) "
            "WHERE id = $1 RETURNING attempts",
            seal_id,
            error[:1000],
            _BACKOFF_TECHO_MIN,
        )

    async def claim_due(self, limit: int) -> list[uuid.UUID]:
        """Toma los pendientes cuyo turno llegó y los aparta diez minutos: dos réplicas
        del proceso no trabajan el mismo sello a la vez."""
        async with self._conn.transaction():
            filas = await self._conn.fetch(
                "SELECT id FROM seal WHERE status = 'pending' AND next_attempt_at <= now() "
                "ORDER BY next_attempt_at LIMIT $1 FOR UPDATE SKIP LOCKED",
                limit,
            )
            ids = [f["id"] for f in filas]
            if ids:
                await self._conn.execute(
                    "UPDATE seal SET next_attempt_at = now() + interval '10 minutes' "
                    "WHERE id = ANY($1::uuid[])",
                    ids,
                )
        return ids

    async def blocking_for_expediente(self, expediente_id: str) -> asyncpg.Record | None:
        """Un sello del expediente que impide su disposición: pendiente (aún no se sabe
        hasta cuándo protege), con retención vigente o con hold."""
        return await self._conn.fetchrow(
            "SELECT id, status, retain_until, legal_hold FROM seal "
            "WHERE owner_type = 'expediente' AND owner_id = $1 "
            "AND (status = 'pending' OR legal_hold OR retain_until > now()) LIMIT 1",
            expediente_id,
        )

    async def sealed_objects(self) -> list[asyncpg.Record]:
        """Cada blob sellado una vez (para la verificación de fixity)."""
        return await self._conn.fetch(
            "SELECT DISTINCT ON (sha256) sha256, size FROM seal_object "
            "WHERE sealed_at IS NOT NULL ORDER BY sha256"
        )
