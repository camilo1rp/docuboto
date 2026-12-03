# OrpycaMCP — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
# Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
# Contacto: aurigadl@gmail.com
#
# Software libre: este archivo se distribuye bajo la Licencia Pública General
# Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
# conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
# SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.

"""
Retenciones legales por MOTIVO (C-5/C7, ADR-043; antes AREA-08-07).

- **Fijar** registra un hold (`preservacion_legal_hold`) y lo lleva a TODOS los sellos del
  expediente (`seal.expediente_id`: su contenido, el acta y las firmas de su transferencia). NO
  exige sellos: se puede congelar lo que todavía no tiene índice (los sellos que nazcan después
  heredan el hold, ADR-050).
- **Levantar** es POR `hold_id` y exige repetir el `motivo_tipo` (409 si no coincide): un acto no
  puede levantar el hold de otro. Los sellos se liberan SOLO cuando, tras el levantamiento, no
  queda ningún hold activo del expediente.

El registro y su asiento van en UNA transacción; llevar el hold a los sellos
(`SealService.sync_legal_hold`) viene después, con el mismo lock. Si eso falla, el acto queda
declarado y el bucle `seal-pending` repara la diferencia entre los sellos y el registro en su
pasada siguiente; entre tanto el gate de disposición ya bloquea por el registro.

Todo bajo el advisory lock de sesión EXCLUSIVO del hold del expediente; quien escribe un sello
toma la misma clave en modo compartido (`storage.core.hold_lock`).
"""

from __future__ import annotations

import logging
import uuid

import asyncpg
from orpycamcp_common import audit

from docuboto.config import storage as settings
from storage.core.constants import canal_del_acto
from storage.core.hold_lock import legal_hold_exclusivo
from storage.repositories.legal_hold_repository import LegalHoldRepository
from storage.schemas.preservacion import (
    HoldFijarRequest,
    HoldFijarResponse,
    HoldItem,
    HoldLevantarRequest,
    HoldLevantarResponse,
)

logger = logging.getLogger(__name__)

_SERVICE = "storage-service"
_MOTIVO_SISTEMA = "valoracion_pendiente"


class PreservationDisabledError(Exception):
    """PRESERVATION_ENABLED=false: el sellado está desactivado."""


class HoldNoEncontradoError(Exception):
    """No existe el hold (o no es de ese expediente)."""


class HoldMotivoNoCoincideError(Exception):
    """`motivo_tipo_esperado` no es el motivo del hold: un acto no levanta el hold de otro."""


class HoldYaLevantadoError(Exception):
    """El hold ya estaba levantado (se levanta una sola vez, sin vuelta)."""


class HoldActorRequeridoError(Exception):
    """Un hold que no es de sistema necesita una persona identificada detrás del acto."""


class LegalHoldService:
    def __init__(self, conn: asyncpg.Connection, tenant_slug: str) -> None:
        self._conn = conn
        self._tenant_slug = tenant_slug
        self._holds = LegalHoldRepository(conn, tenant_slug)

    # -- lectura ---------------------------------------------------------

    async def listar(self, expediente_id: str) -> list[HoldItem]:
        return [_item(r) for r in await self._holds.list_for_expediente(expediente_id)]

    # -- fijar -----------------------------------------------------------

    async def fijar(
        self, payload: HoldFijarRequest, *, actor: str | None, actor_id: uuid.UUID | None
    ) -> HoldFijarResponse:
        if not settings.preservation_enabled:
            raise PreservationDisabledError("el sellado está desactivado (PRESERVATION_ENABLED=false)")
        if payload.motivo_tipo != _MOTIVO_SISTEMA and actor_id is None:
            raise HoldActorRequeridoError(
                "un hold judicial/disciplinario/fiscal/administrativo exige X-User-Id"
            )
        async with legal_hold_exclusivo(self._conn, self._tenant_slug, payload.expediente_id):
            if payload.motivo_tipo == _MOTIVO_SISTEMA:
                existente = await self._holds.valoracion_activa(payload.expediente_id)
                if existente is not None:
                    # Idempotente: la barrida de archive reintenta (at-least-once).
                    return HoldFijarResponse(hold_id=existente["id"], creado=False, objetos_afectados=0)
            async with self._conn.transaction():
                hold = await self._holds.insert(
                    expediente_id=payload.expediente_id,
                    motivo_tipo=payload.motivo_tipo,
                    fundamento=payload.fundamento,
                    acta_ref=payload.acta_ref,
                    fijado_por=actor_id,
                )
                # El acto en sí, aunque no haya sellos que alcanzar (H2): la constancia del hold.
                await audit.append(
                    self._conn,
                    tenant_slug=self._tenant_slug,
                    service=_SERVICE,
                    action="preservacion.legal_hold_fijado",
                    object_type="expediente",
                    object_ref=payload.expediente_id,
                    actor=actor,
                    payload={
                        "hold_id": str(hold["id"]),
                        "motivo_tipo": payload.motivo_tipo,
                        "fundamento": payload.fundamento,
                        "acta_ref": payload.acta_ref,
                    },
                    canal=canal_del_acto(actor),
                )
            sellos = await self._sincronizar_sellos(payload.expediente_id, actor)
        return HoldFijarResponse(hold_id=hold["id"], creado=True, objetos_afectados=sellos)

    async def _sincronizar_sellos(self, expediente_id: str, actor: str | None) -> int:
        """Lleva el registro de holds a los sellos del expediente (ADR-050), con el lock
        exclusivo ya tomado. Devuelve cuántos sellos cambiaron. Un fallo no deshace el
        acto: el bucle `seal-pending` repara la diferencia en su pasada siguiente."""
        from storage.services.seal_service import SealService

        try:
            return await SealService(self._conn, self._tenant_slug).sync_legal_hold(
                expediente_id, actor=actor
            )
        except Exception:  # noqa: BLE001
            logger.warning(
                "No se pudo llevar el hold a los sellos del expediente %s", expediente_id, exc_info=True
            )
            return 0

    # -- levantar --------------------------------------------------------

    async def levantar(
        self,
        hold_id: uuid.UUID,
        payload: HoldLevantarRequest,
        *,
        actor: str | None,
        actor_id: uuid.UUID | None,
    ) -> HoldLevantarResponse:
        if not settings.preservation_enabled:
            raise PreservationDisabledError("el sellado está desactivado (PRESERVATION_ENABLED=false)")
        if payload.motivo_tipo_esperado != _MOTIVO_SISTEMA and actor_id is None:
            raise HoldActorRequeridoError(
                "levantar un hold judicial/disciplinario/fiscal/administrativo exige X-User-Id"
            )
        previo = await self._holds.get(hold_id)
        if previo is None:
            raise HoldNoEncontradoError(str(hold_id))
        async with legal_hold_exclusivo(self._conn, self._tenant_slug, previo["expediente_id"]):
            # Releído BAJO el lock: el estado que cuenta es el de ahora, no el de antes de esperarlo.
            hold = await self._holds.get(hold_id)
            if hold is None:
                raise HoldNoEncontradoError(str(hold_id))
            if hold["levantado_at"] is not None:
                raise HoldYaLevantadoError(str(hold_id))
            if hold["motivo_tipo"] != payload.motivo_tipo_esperado:
                raise HoldMotivoNoCoincideError(
                    f"el hold {hold_id} es de otro motivo que el confirmado"
                )
            expediente_id = hold["expediente_id"]
            restantes = await self._holds.contar_activos_excepto(expediente_id, hold_id)
            async with self._conn.transaction():
                levantado = await self._holds.levantar(
                    hold_id,
                    levantado_por=actor_id,
                    fundamento=payload.fundamento,
                    acta_ref=payload.acta_ref,
                )
                if levantado is None:  # pragma: no cover — bajo el lock exclusivo no debe ocurrir
                    raise HoldYaLevantadoError(str(hold_id))
                await audit.append(
                    self._conn,
                    tenant_slug=self._tenant_slug,
                    service=_SERVICE,
                    action="preservacion.legal_hold_levantado",
                    object_type="expediente",
                    object_ref=expediente_id,
                    actor=actor,
                    payload={
                        "hold_id": str(hold_id),
                        "motivo_tipo": hold["motivo_tipo"],
                        "fundamento": payload.fundamento,
                        "acta_ref": payload.acta_ref,
                        "holds_restantes": restantes,
                    },
                    canal=canal_del_acto(actor),
                )
            # Un sello solo se libera si no queda NINGÚN hold activo (ni retención diferida):
            # `sync_legal_hold` lo decide releyendo el registro.
            sellos = await self._sincronizar_sellos(expediente_id, actor)
        return HoldLevantarResponse(
            hold_id=hold_id, objetos_liberados_s3=sellos, holds_restantes=restantes
        )


def _item(r: asyncpg.Record) -> HoldItem:
    return HoldItem(
        hold_id=r["id"],
        expediente_id=r["expediente_id"],
        motivo_tipo=r["motivo_tipo"],
        fundamento=r["fundamento"],
        acta_ref=r["acta_ref"],
        fijado_por=r["fijado_por"],
        fijado_at=r["fijado_at"],
        levantado_por=r["levantado_por"],
        levantado_at=r["levantado_at"],
        levantado_fundamento=r["levantado_fundamento"],
        levantado_acta_ref=r["levantado_acta_ref"],
    )
