# OrpycaMCP — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
# Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
# Contacto: aurigadl@gmail.com
#
# Software libre: este archivo se distribuye bajo la Licencia Pública General
# Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
# conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
# SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.

"""La pantalla de sellos (ADR-050 PR 2b-3).

Un sello pasa por dos colas y cualquiera de las dos puede quedarse parada:

1. **La petición** (archive). El acto firmado pide su sello tras su commit; si no
   puede (TRD sin retención, document caído, sello rechazado), una barrida lo
   repite con backoff hasta un tope y la deja ``agotada``. Agotada, ninguna barrida
   vuelve a tomarla: :meth:`SealAdminService.retry_request` la devuelve al
   principio del backoff y la repite en el acto.
2. **El sellado** (storage). El sello registrado queda ``pending`` hasta que el
   bucle ``seal-pending`` pone sus objetos y su manifiesto bajo Object Lock. Ese
   bucle nunca se rinde, pero su backoff llega a un día:
   :meth:`SealAdminService.retry_seal` adelanta el siguiente intento a ahora, por
   ejemplo tras arreglar las credenciales de la nube.

archive media la pantalla porque es quien sabe el nivel de cada expediente:
storage no lo modela.
"""

from __future__ import annotations

import logging
import uuid
from typing import Any

import asyncpg
from fastapi import HTTPException, status
from orpycamcp_common import audit
from orpycamcp_common.rbac import resolve_caller_clearance

from archive.core.actor import Actor
from archive.repositories.seal_request_repository import (
    TRANSFER_ACT_OWNER_TYPE,
    SealRequestRepository,
)

logger = logging.getLogger(__name__)

_SERVICE = "archive-service"


def _storage_unavailable(exc: Exception) -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        detail={"error": "storage_unavailable", "detail": str(exc), "status": 503},
    )


def _not_found(detail: str) -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_404_NOT_FOUND,
        detail={"error": "seal_request_not_found", "detail": detail, "status": 404},
    )


class SealAdminService:
    def __init__(self, conn: asyncpg.Connection, tenant_slug: str) -> None:
        self._conn = conn
        self._slug = tenant_slug
        self._repo = SealRequestRepository(conn)

    async def _audit_view(self, actor: Actor, payload: dict[str, Any]) -> None:
        """Toda lectura de la pantalla deja asiento: es un egreso masivo de evidencia
        de conservación (mismo criterio que los sellos de archivo, C-6)."""
        await audit.append(
            self._conn,
            tenant_slug=self._slug,
            service=_SERVICE,
            action="archive.seals_admin_viewed",
            object_type="seal",
            object_ref=None,
            actor=actor.audit_actor,
            canal=audit.CANAL_PETICION,
            payload=payload,
        )

    # ── sellos (storage) ────────────────────────────────────────────────────

    async def list_seals(
        self, actor: Actor, *, status_filter: str | None, page: int, size: int
    ) -> tuple[list[dict[str, Any]], int]:
        from storage import api as storage_api

        try:
            filas, total = await storage_api.list_seals(
                tenant_slug=self._slug, status=status_filter, limit=size, offset=(page - 1) * size
            )
        except Exception as exc:  # noqa: BLE001 — cualquier fallo del almacén es un 503
            raise _storage_unavailable(exc) from exc
        clearance = await resolve_caller_clearance(self._conn, actor.id)
        codigos = await self._repo.expediente_codes(
            sorted({f["expediente_id"] for f in filas if f["expediente_id"]}), clearance
        )
        for fila in filas:
            exp = fila["expediente_id"]
            fila["expediente_code"] = codigos.get(exp) if exp else None
            if exp in codigos and codigos[exp] is None:
                fila["reserved"] = True
                fila["expediente_id"] = None
                if fila["owner_type"] == "expediente":
                    fila["owner_id"] = None
        await self._audit_view(
            actor,
            {"view": "seals", "status": status_filter, "page": page, "size": size, "total": total},
        )
        return filas, total

    async def summary(self, actor: Actor) -> dict[str, Any]:
        from storage import api as storage_api

        try:
            resumen = await storage_api.seal_summary(tenant_slug=self._slug)
        except Exception as exc:  # noqa: BLE001
            raise _storage_unavailable(exc) from exc
        cola = await self._repo.backlog_counts()
        return {
            **resumen,
            "requests_waiting": int(cola["waiting"]),
            "requests_exhausted": int(cola["exhausted"]),
        }

    async def retry_seal(self, actor: Actor, seal_id: uuid.UUID) -> bool:
        from storage import api as storage_api

        try:
            programado = await storage_api.retry_seal(
                tenant_slug=self._slug, seal_id=seal_id, actor_id=actor.audit_actor
            )
        except Exception as exc:  # noqa: BLE001
            raise _storage_unavailable(exc) from exc
        if not programado:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail={
                    "error": "seal_not_pending",
                    "detail": "No hay un sello pendiente con ese id.",
                    "status": 404,
                },
            )
        return True

    # ── peticiones (archive) ────────────────────────────────────────────────

    async def list_requests(
        self, actor: Actor, *, only_exhausted: bool, page: int, size: int
    ) -> tuple[list[dict[str, Any]], int]:
        filas, total = await self._repo.list_backlog(
            only_exhausted=only_exhausted, limit=size, offset=(page - 1) * size
        )
        clearance = await resolve_caller_clearance(self._conn, actor.id)
        items = []
        for fila in filas:
            item = dict(fila)
            # El nivel VIGENTE del expediente, leído en la misma consulta.
            nivel = item.pop("nivel_seguridad")
            if nivel is not None and nivel > clearance:
                item["reserved"] = True
                item["expediente_id"] = None
                item["expediente_code"] = None
                if item["event"] == "expediente_closed":
                    item["owner_id"] = None
            items.append(item)
        await self._audit_view(
            actor,
            {
                "view": "seal_requests",
                "only_exhausted": only_exhausted,
                "page": page,
                "size": size,
                "total": total,
            },
        )
        return items, total

    async def retry_request(self, actor: Actor, event: str, request_id: str) -> str:
        """Devuelve la petición al principio del backoff, con su asiento, y la repite
        ahora mismo con el MISMO método que el acto y la barrida
        (``origen="manual"``). Si vuelve a fallar queda con backoff y la barrida la
        sigue intentando; no lanza por un fallo de la petición."""
        async with self._conn.transaction():
            previo = await self._repo.reset(event, request_id)
            if previo is None:
                raise _not_found("No hay una petición de sello pendiente con esa clave.")
            await audit.append(
                self._conn,
                tenant_slug=self._slug,
                service=_SERVICE,
                action="archive.seal_request_retried",
                object_type="seal_request",
                object_ref=f"{event}:{request_id}",
                actor=actor.audit_actor,
                canal=audit.CANAL_PETICION,
                payload={
                    "event": event,
                    "request_id": request_id,
                    "previous_attempts": previo["prev_attempts"],
                    "previous_exhausted": previo["prev_exhausted"],
                    "previous_error": previo["prev_error"],
                },
            )
        return await self._request_now(actor, event, request_id, previo)

    async def _request_now(
        self, actor: Actor, event: str, request_id: str, fila: asyncpg.Record
    ) -> str:
        actor_id = actor.audit_actor
        if event == "expediente_closed":
            from archive.services.index_service import IndexService

            return await IndexService(self._conn, self._slug).sellar_expediente(
                fila["expediente_id"], fila["indice_id"], actor_id=actor_id, origen="manual"
            )
        if event == "transfer_received":
            from archive.services.transferencia_service import TransferenciaService

            return await TransferenciaService(self._conn, self._slug).sellar_acta(
                uuid.UUID(request_id), actor_id=actor_id, origen="manual"
            )
        if event in TRANSFER_ACT_OWNER_TYPE:
            from archive.services.transferencia_service import TransferenciaService

            return await TransferenciaService(self._conn, self._slug).sellar_acto_transferencia(
                event,
                TRANSFER_ACT_OWNER_TYPE[event],
                request_id,
                actor_id=actor_id,
                origen="manual",
            )
        from archive.services.archive_service import ArchiveService

        servicio = ArchiveService(self._conn, self._slug)
        if event == "elimination_act_signed":
            return await servicio.sellar_acta_eliminacion(uuid.UUID(request_id), actor=actor.id)
        return await servicio.sellar_lapidas(uuid.UUID(request_id), actor=actor.id)
