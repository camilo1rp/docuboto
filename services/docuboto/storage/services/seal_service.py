# OrpycaMCP — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
# Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
# Contacto: aurigadl@gmail.com
#
# Software libre: este archivo se distribuye bajo la Licencia Pública General
# Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
# conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
# SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.

"""Sellar un hecho archivístico (ADR-050 §1 y §4).

Dos pasos, separados a propósito:

1. :meth:`SealService.request` registra el sello ``pending`` con sus objetos, en
   la base y nada más. Es lo que el dueño hace al consumar el hecho: no depende de
   la nube, así que el cierre de un expediente nunca espera ni falla por ella.
2. :meth:`SealService.process` pone cada objeto bajo Object Lock, arma el
   manifiesto, lo firma con el sello institucional, lo sella y marca el sello
   ``sealed``. Cada paso es idempotente; si uno falla, el sello sigue ``pending``
   con backoff y el bucle ``seal-pending`` lo retoma donde quedó.
"""

from __future__ import annotations

import contextlib
import json
import logging
import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import datetime
from typing import Any

import asyncpg
from orpycamcp_common import audit

from docuboto.config import storage as settings
from storage.core import cloud
from storage.core.hold_lock import legal_hold_compartido
from storage.repositories.seal_repository import SealArtifact, SealRepository
from storage.schemas.preservacion import canonicalize_expediente_id
from storage.services import seal_manifest
from storage.services.retention_policy import validate_retain_until

logger = logging.getLogger(__name__)

_SERVICE = "storage-service"
_CANAL = "system"


class SealRequestError(ValueError):
    """La petición de sello no es válida (archivo inexistente, papel desconocido…)."""


class ManifestNotSignedError(RuntimeError):
    """El sello institucional no firmó el manifiesto (sin certificado, error transitorio)."""


@dataclass(frozen=True)
class SealOutcome:
    seal_id: uuid.UUID
    status: str
    created: bool


def _metadata(valor: Any) -> dict[str, Any]:
    if isinstance(valor, str):
        return json.loads(valor)
    return dict(valor or {})


@contextlib.asynccontextmanager
async def _hold_lock(conn: asyncpg.Connection, slug: str, expediente_id: str | None) -> AsyncIterator[None]:
    """El advisory lock COMPARTIDO del hold del expediente (C-5/C7): fijar o levantar
    un hold lo toma exclusivo, así que no hay ventana entre «¿hay hold activo?» y
    escribir el sello o su objeto."""
    if expediente_id is None:
        yield
        return
    async with legal_hold_compartido(conn, slug, expediente_id):
        yield


class SealService:
    def __init__(self, conn: asyncpg.Connection, tenant_slug: str) -> None:
        self._conn = conn
        self._slug = tenant_slug
        self._repo = SealRepository(conn)

    async def request(
        self,
        *,
        event: str,
        owner_type: str,
        owner_id: str,
        artifacts: list[SealArtifact],
        retain_until: datetime | None,
        deferred_reason: str | None,
        metadata: dict[str, Any],
        requested_by: str | None,
        expediente_id: str | None = None,
    ) -> SealOutcome:
        """Registra el sello ``pending``. Idempotente por (event, owner).

        ``expediente_id`` es el expediente al que pertenece lo sellado (su acta, sus
        firmas); para el contenido del expediente es el propio dueño."""
        if not artifacts:
            raise SealRequestError("un sello necesita al menos un artefacto")
        if owner_type == "expediente":
            owner_id = canonicalize_expediente_id(owner_id)
            expediente_id = owner_id
        elif expediente_id is not None:
            expediente_id = canonicalize_expediente_id(expediente_id)
        if (retain_until is None) == (deferred_reason is None):
            raise SealRequestError("un sello lleva fecha de retención O motivo de diferimiento")
        if retain_until is not None:
            validate_retain_until(retain_until)
        ids = [a.file_id for a in artifacts]
        if len(set(ids)) != len(ids):
            raise SealRequestError("el mismo archivo aparece dos veces en el sello")
        filas = {
            f["id"]: f
            for f in await self._conn.fetch(
                "SELECT id, filename, mime_type, file_size, sha256 FROM files WHERE id = ANY($1::uuid[])",
                ids,
            )
        }
        faltan = [str(i) for i in ids if i not in filas]
        if faltan:
            raise SealRequestError(f"archivos inexistentes: {faltan}")
        objetos = [
            {
                "file_id": a.file_id,
                "sha256": filas[a.file_id]["sha256"],
                "role": a.role,
                "name": a.name or filas[a.file_id]["filename"],
                "size": filas[a.file_id]["file_size"],
                "mime_type": filas[a.file_id]["mime_type"],
            }
            for a in artifacts
        ]
        async with _hold_lock(self._conn, self._slug, expediente_id):
            # Nace con hold si la retención es diferida o si el expediente tiene un hold
            # activo (C-5/C7).
            hold = deferred_reason is not None or await self._hold_activo(expediente_id)
            seal_id, creado = await self._repo.create(
                event=event,
                owner_type=owner_type,
                owner_id=owner_id,
                expediente_id=expediente_id,
                retain_until=retain_until,
                deferred_reason=deferred_reason,
                retention_mode=settings.preservation_retention_mode,
                legal_hold=hold,
                metadata=metadata,
                requested_by=requested_by,
                objects=objetos,
            )
        if creado:
            await audit.append(
                self._conn,
                tenant_slug=self._slug,
                service=_SERVICE,
                action="seal.requested",
                object_type="seal",
                object_ref=str(seal_id),
                actor=requested_by,
                canal=_CANAL,
                payload={
                    "event": event,
                    "owner_type": owner_type,
                    "owner_id": owner_id,
                    "objects": len(objetos),
                    "retain_until": retain_until.isoformat() if retain_until else None,
                    "deferred_reason": deferred_reason,
                },
            )
        sello = await self._repo.get(seal_id)
        assert sello is not None
        return SealOutcome(seal_id, sello["status"], creado)

    async def process(self, seal_id: uuid.UUID) -> str:
        """Lleva el sello tan lejos como se pueda. Devuelve ``sealed`` o ``pending``.
        Nunca lanza por un fallo de la nube o del firmante: lo anota y aplaza."""
        try:
            return await self._process(seal_id)
        except Exception as exc:  # noqa: BLE001 — todo fallo se reintenta con backoff
            intentos = await self._repo.record_failure(seal_id, f"{type(exc).__name__}: {exc}")
            logger.warning(
                "sello %s de tenant=%s sigue pendiente (intento %s)",
                seal_id,
                self._slug,
                intentos,
                exc_info=True,
            )
            return "pending"

    async def _process(self, seal_id: uuid.UUID) -> str:
        sello = await self._repo.get(seal_id)
        if sello is None:
            raise SealRequestError(f"sello inexistente: {seal_id}")
        if sello["status"] == "sealed":
            return "sealed"

        await self._seal_pending_objects(seal_id)

        if sello["manifest_file_id"] is None:
            await self._sign_manifest(sello)
            await self._seal_pending_objects(seal_id)
        sello = await self._repo.get(seal_id)
        assert sello is not None

        if await self._repo.mark_sealed(seal_id):
            await audit.append(
                self._conn,
                tenant_slug=self._slug,
                service=_SERVICE,
                action="seal.sealed",
                object_type="seal",
                object_ref=str(seal_id),
                actor=None,
                canal=_CANAL,
                payload={
                    "event": sello["event"],
                    "owner_type": sello["owner_type"],
                    "owner_id": sello["owner_id"],
                    "manifest_sha256": sello["manifest_sha256"],
                    "retain_until": sello["retain_until"].isoformat()
                    if sello["retain_until"]
                    else None,
                    "legal_hold": sello["legal_hold"],
                },
            )
        return "sealed"

    async def _seal_pending_objects(self, seal_id: uuid.UUID) -> None:
        cabecera = await self._repo.get(seal_id)
        assert cabecera is not None
        async with _hold_lock(self._conn, self._slug, cabecera["expediente_id"]):
            # Releída bajo el lock: un hold fijado mientras tanto ya está en la fila.
            sello = await self._repo.get(seal_id)
            assert sello is not None
            await self._seal_objects(sello)

    async def _seal_objects(self, sello: asyncpg.Record) -> None:
        for obj in await self._repo.objects(sello["id"]):
            if obj["sealed_at"] is not None:
                continue
            version_id = await cloud.seal_blob(
                obj["sha256"],
                slug=self._slug,
                retain_until=sello["retain_until"],
                mode=sello["retention_mode"],
                legal_hold=sello["legal_hold"],
            )
            await self._repo.mark_object_sealed(sello["id"], obj["file_id"], version_id)

    async def _sign_manifest(self, sello: asyncpg.Record) -> None:
        from signature import api as signature_api  # import tardío: signature usa storage

        objetos = await self._repo.objects(sello["id"])
        datos = dict(sello)
        datos["metadata"] = _metadata(sello["metadata"])
        xml = seal_manifest.build(datos, objetos)
        resultado = await signature_api.sign_as_system(
            tenant_slug=self._slug,
            payload_xml=xml,
            objeto_id=str(sello["id"]),
            indice_id=None,
            version=1,
            objeto_tipo="seal_manifest",
        )
        firmado = resultado.signed
        if firmado is None or firmado.firmado_file_id is None:
            motivo = "sin sello institucional" if resultado.seal_absent else "fallo del firmante"
            raise ManifestNotSignedError(motivo)
        fila = await self._conn.fetchrow(
            "SELECT sha256, file_size FROM files WHERE id = $1", firmado.firmado_file_id
        )
        if fila is None:
            raise ManifestNotSignedError("el XML firmado no quedó en files")
        await self._repo.set_manifest(
            sello["id"],
            file_id=firmado.firmado_file_id,
            sha256=fila["sha256"],
            size=fila["file_size"],
            firma_id=firmado.firma_id,
        )

    # ── retención después de sellar ─────────────────────────────────────────

    async def _hold_activo(self, expediente_id: str | None) -> bool:
        if expediente_id is None:
            return False
        return bool(
            await self._conn.fetchval(
                "SELECT 1 FROM preservacion_legal_hold "
                "WHERE expediente_id = $1 AND levantado_at IS NULL LIMIT 1",
                expediente_id,
            )
        )

    async def sync_legal_hold(self, expediente_id: str, *, actor: str | None) -> int:
        """Alinea el hold de los sellos del expediente con su registro de holds: puesto
        si la retención es diferida o hay algún hold activo; quitado si no. Lo llama
        quien fija o levanta un hold, con el lock exclusivo ya tomado. Un blob que otro
        sello con hold también contiene no se libera. Devuelve cuántos sellos cambió."""
        expediente_id = canonicalize_expediente_id(expediente_id)
        activo = await self._hold_activo(expediente_id)
        cambiados = 0
        for sello in await self._repo.for_expediente(expediente_id):
            deseado = activo or sello["deferred_reason"] is not None
            if bool(sello["legal_hold"]) == deseado:
                continue
            for obj in await self._repo.objects(sello["id"]):
                if obj["sealed_at"] is None:
                    continue  # lo sellará `process` con el hold de la fila
                if not deseado and await self._conn.fetchval(
                    "SELECT 1 FROM seal_object o JOIN seal s ON s.id = o.seal_id "
                    "WHERE o.sha256 = $1 AND s.legal_hold AND s.id <> $2 LIMIT 1",
                    obj["sha256"],
                    sello["id"],
                ):
                    continue
                await cloud.set_sealed_legal_hold(obj["sha256"], slug=self._slug, on=deseado)
            await self._conn.execute("UPDATE seal SET legal_hold = $2 WHERE id = $1", sello["id"], deseado)
            await audit.append(
                self._conn,
                tenant_slug=self._slug,
                service=_SERVICE,
                action="seal.legal_hold_set" if deseado else "seal.legal_hold_released",
                object_type="seal",
                object_ref=str(sello["id"]),
                actor=actor,
                canal=_CANAL,
                payload={"expediente_id": expediente_id},
            )
            cambiados += 1
        return cambiados

    async def resolve_deferred(self, expediente_id: str, retain_until: datetime) -> int:
        """La valoración fijó la fecha (ADR-043): los sellos diferidos del expediente
        pasan a tener retención. El hold de valoración lo levanta su propio acto."""
        validate_retain_until(retain_until)
        expediente_id = canonicalize_expediente_id(expediente_id)
        resueltos = 0
        for sello in await self._repo.for_expediente(expediente_id):
            if sello["deferred_reason"] is None:
                continue
            await self._conn.execute(
                "UPDATE seal SET retain_until = $2, deferred_reason = NULL WHERE id = $1",
                sello["id"],
                retain_until,
            )
            await self._apply_retention(sello["id"], retain_until)
            await audit.append(
                self._conn,
                tenant_slug=self._slug,
                service=_SERVICE,
                action="seal.deferred_retention_resolved",
                object_type="seal",
                object_ref=str(sello["id"]),
                actor=None,
                canal=_CANAL,
                payload={"expediente_id": expediente_id, "retain_until": retain_until.isoformat()},
            )
            resueltos += 1
        return resueltos

    async def renew(self, seal_id: uuid.UUID, retain_until: datetime) -> bool:
        """Extiende la retención de un sello (serie de conservación total, ventana
        rodante). Nunca la acorta. Devuelve si cambió algo."""
        sello = await self._repo.get(seal_id)
        if sello is None or sello["retain_until"] is None:
            return False
        if retain_until <= sello["retain_until"]:
            return False
        validate_retain_until(retain_until)
        await self._conn.execute(
            "UPDATE seal SET retain_until = $2, renewed_at = now() WHERE id = $1",
            seal_id,
            retain_until,
        )
        await self._apply_retention(seal_id, retain_until)
        await audit.append(
            self._conn,
            tenant_slug=self._slug,
            service=_SERVICE,
            action="seal.retention_renewed",
            object_type="seal",
            object_ref=str(seal_id),
            actor=None,
            canal=_CANAL,
            payload={
                "previous": sello["retain_until"].isoformat(),
                "retain_until": retain_until.isoformat(),
            },
        )
        return True

    async def _apply_retention(self, seal_id: uuid.UUID, retain_until: datetime) -> None:
        """Lleva la nueva fecha a los objetos ya sellados. Los pendientes la toman al
        sellarse (`process` lee la fila)."""
        sello = await self._repo.get(seal_id)
        assert sello is not None
        for obj in await self._repo.objects(seal_id):
            if obj["sealed_at"] is None:
                continue
            await cloud.seal_blob(
                obj["sha256"],
                slug=self._slug,
                retain_until=retain_until,
                mode=sello["retention_mode"],
                legal_hold=sello["legal_hold"],
            )
