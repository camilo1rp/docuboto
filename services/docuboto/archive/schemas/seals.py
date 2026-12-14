# OrpycaMCP — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
# Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
# Contacto: aurigadl@gmail.com
#
# Software libre: este archivo se distribuye bajo la Licencia Pública General
# Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
# conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
# SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.

"""La pantalla de sellos (ADR-050 PR 2b-3): contrato de ``/api/v1/seals``.

Ningún modelo lleva contenido: ni nombres de archivo ni metadatos del sello. Lo que
identifica un expediente (``expediente_id``, su código y, en el sello del cierre,
``owner_id``) sale en ``null`` con ``reserved=true`` cuando el expediente supera el
nivel de quien mira: la fila no se oculta, porque un administrador que no viera que
un sello reservado no avanza perdería la prueba sin saberlo.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

SealEvent = Literal[
    "expediente_closed",
    "transfer_received",
    "transfer_signature",
    "transfer_exception",
    "elimination_act_signed",
    "elimination_executed",
    "signature_renewed",
]


class SealListItem(BaseModel):
    """Un sello de la entidad: su estado, su retención y cuántos objetos ya están
    bajo Object Lock."""

    id: uuid.UUID
    event: SealEvent
    owner_type: str
    owner_id: str | None = None
    expediente_id: str | None = None
    expediente_code: str | None = None
    reserved: bool = False
    status: Literal["pending", "sealed"]
    retain_until: datetime | None = None
    deferred_reason: str | None = None
    legal_hold: bool
    attempts: int
    next_attempt_at: datetime | None = None
    last_error: str | None = None
    created_at: datetime
    sealed_at: datetime | None = None
    renewed_at: datetime | None = None
    objects_total: int
    objects_sealed: int


class SealRequestItem(BaseModel):
    """Una petición de sello que archive aún no registró en storage. ``exhausted``:
    se agotaron los reintentos automáticos y solo un reintento manual la mueve.
    ``request_id`` es la clave para reintentarla."""

    event: SealEvent
    request_id: str
    owner_id: str | None = None
    expediente_id: str | None = None
    expediente_code: str | None = None
    transferencia_id: uuid.UUID | None = None
    lote_codigo: str | None = None
    reserved: bool = False
    attempts: int
    last_error: str | None = None
    next_attempt_at: datetime | None = None
    exhausted: bool


class SealsSummary(BaseModel):
    """Los recuentos de arriba de la pantalla."""

    pending: int
    pending_failing: int = Field(description="Sellos pendientes que ya fallaron algún intento.")
    sealed: int
    legal_hold: int
    oldest_pending_at: datetime | None = None
    requests_waiting: int = Field(description="Peticiones aún sin registrar, agotadas incluidas.")
    requests_exhausted: int


class SealRetryResponse(BaseModel):
    """El sello pendiente vuelve a la cola: el bucle lo toma en su próxima pasada."""

    id: uuid.UUID
    scheduled: bool


class SealRequestRetry(BaseModel):
    event: Literal[
        "expediente_closed",
        "transfer_received",
        "transfer_signature",
        "transfer_exception",
        "elimination_act_signed",
        "elimination_executed",
    ]
    request_id: str = Field(min_length=1, max_length=200)


class SealRequestRetryResponse(BaseModel):
    """``result`` es lo que devolvió la petición repetida ahora mismo: ``pedido``
    (storage la registró), ``pendiente`` (falló otra vez y quedó con backoff),
    ``agotado`` u ``omitido`` (ya no había nada que pedir)."""

    event: str
    request_id: str
    result: Literal["pedido", "pendiente", "agotado", "omitido"]
