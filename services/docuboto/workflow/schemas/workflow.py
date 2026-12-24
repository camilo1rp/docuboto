# OrpycaMCP — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
# Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
# Contacto: aurigadl@gmail.com
#
# Software libre: este archivo se distribuye bajo la Licencia Pública General
# Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
# conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
# SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from tenant.api import Deadline


class FlowStepCreate(BaseModel):
    radicado_id: uuid.UUID
    tracking_number: str = Field(..., min_length=1, max_length=50)
    #: Destino por CÓDIGO (`dependencias.codigo`, ADR-032): el campo canónico.
    to_dept_code: int | None = Field(default=None, ge=1, le=999999)
    #: ALIAS deprecado de `to_dept_code`: se resuelve a código (422 si es ambiguo,
    #: desconocido o discordante) y el nombre guardado es el del catálogo.
    to_dept: str | None = Field(default=None, min_length=1, max_length=100)
    assigned_to: uuid.UUID | None = None
    action: Literal["assign", "transfer", "return", "close"]
    notes: str | None = None
    #: El ORIGEN lo deriva el servidor del paso activo; si el cliente lo envía y no
    #: coincide, 409 `origen_desactualizado` (control optimista), no se le cree.
    from_dept: str | None = None
    from_dept_code: int | None = Field(default=None, ge=1, le=999999)
    doc_type: str | None = None  # E/S/I del radicado, para bandejas tipadas (RF-FLU-03)
    due_at: datetime | None = None  # plazo del paso (RF-FLU-07)

    @model_validator(mode="after")
    def _destino_obligatorio(self) -> FlowStepCreate:
        if self.to_dept_code is None and self.to_dept is None:
            raise ValueError("Indique to_dept_code (o, deprecado, to_dept)")
        return self


class FlowStepComplete(BaseModel):
    notes: str | None = None


class FlowStepResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    radicado_id: uuid.UUID
    tracking_number: str
    step_number: int
    #: Instantánea del NOMBRE al momento del acto; la llave es el `*_code`.
    from_dept: str | None
    to_dept: str
    from_dept_code: int | None = None
    to_dept_code: int | None = None
    assigned_to: uuid.UUID | None
    assigned_by: uuid.UUID
    action: str
    notes: str | None
    status: str
    created_at: datetime
    completed_at: datetime | None
    doc_type: str | None = None
    due_at: datetime | None = None
    deadline: Deadline  # semáforo en días hábiles (ADR-057 §4)


class FlowHistoryResponse(BaseModel):
    radicado_id: uuid.UUID
    tracking_number: str
    steps: list[FlowStepResponse]


class FlowEventResponse(BaseModel):
    id: uuid.UUID
    radicado_id: uuid.UUID
    tracking_number: str
    tipo_tx: str
    from_dept: str | None
    to_dept: str | None
    from_dept_code: int | None = None
    to_dept_code: int | None = None
    actor: uuid.UUID | None
    comentario: str | None
    detalles: dict
    ts: datetime


class TransactionTypeResponse(BaseModel):
    code: str
    nombre: str
    descripcion: str | None = None
    requires_permission: str | None = None
    target_step_status: str | None = None
    # ADR-028: el tipo solo lo ejecuta el poseedor del paso activo.
    requires_holder: bool = False
    activo: bool = True


class TransactionRequest(BaseModel):
    tipo_tx: str = Field(..., min_length=1, max_length=40)
    comentario: str | None = None
    detalles: dict = Field(default_factory=dict)


class RollbackRequest(BaseModel):
    """Motivo de la reversión de la última asignación (RF-FLU-08).

    Obligatorio: el modal del frontend (`RevertirModal.svelte`) ya lo exige antes
    de habilitar el botón — hacerlo opcional en el backend dejaría esa exigencia
    sin efecto (el motivo se perdería en el camino, como pasaba antes de este
    contrato). A diferencia de `AnulacionDecision.observacion` (opcional, señalado
    como debilidad): aquí el invariante "toda reversión declara por qué" se fija
    donde manda, en el backend. Los 5 caracteres son de texto: se miden sin los
    blancos de los extremos (lo recortaba el proxy de la bandeja, ADR-056).
    """

    model_config = ConfigDict(str_strip_whitespace=True)

    motivo: str = Field(..., min_length=5, max_length=500)


class FinalizarRequest(BaseModel):
    """«Finalizar trámite» (ADR-028): cierra el radicado. El comentario es
    obligatorio —el cierre es irreversible—, mismo rango que el motivo del
    rollback, y como él se mide sin los blancos de los extremos."""

    model_config = ConfigDict(str_strip_whitespace=True)

    comentario: str = Field(..., min_length=5, max_length=500)
    # Por qué se cierra. Tipificado y OBLIGATORIO: «Finalizar» es el único acto que
    # cierra y no se deshace, y quien audite el cierre necesita saber en qué
    # consistió sin leer prosa libre. `nrr` = «no requiere respuesta» (el trámite
    # no genera respuesta; NO es la transacción `nrr` del catálogo, que no cierra
    # nada). `traslado_competencia` = se remite a la entidad competente.
    motivo_cierre: Literal["respondido", "nrr", "traslado_competencia", "otro"]


class DevolucionRequest(BaseModel):
    # Una causal de solo espacios no es una causal (ADR-056: lo recortaba el proxy).
    model_config = ConfigDict(str_strip_whitespace=True)

    to_dept_code: int | None = Field(default=None, ge=1, le=999999)
    #: ALIAS deprecado de `to_dept_code` (ADR-032).
    to_dept: str | None = Field(default=None, min_length=1, max_length=100)
    causal: str = Field(..., min_length=1, max_length=15)
    comentario: str | None = None

    @model_validator(mode="after")
    def _destino_obligatorio(self) -> DevolucionRequest:
        if self.to_dept_code is None and self.to_dept is None:
            raise ValueError("Indique to_dept_code (o, deprecado, to_dept)")
        return self


#: Frase que confirma una reasignación en cascada; la pantalla la muestra igual
#: (`frontend/src/lib/utils/reassignConfirm.js`).
REASSIGN_CONFIRM_PHRASE = "REASIGNAR"


class CascadeReassignRequest(BaseModel):
    from_assigned_to: uuid.UUID | None = None
    from_dept_code: int | None = Field(default=None, ge=1, le=999999)
    #: ALIAS deprecado de `from_dept_code` (ADR-032).
    from_dept: str | None = None
    to_assigned_to: uuid.UUID
    #: Acto masivo e irreversible: quien lo pide TECLEA esta frase (RF-FLU-08).
    #: Antes la exigía solo el proxy del frontend (ADR-056); un cliente que
    #: llamara a la app directamente se la saltaba.
    confirm: str

    @field_validator("confirm")
    @classmethod
    def _confirmacion_escrita(cls, valor: str) -> str:
        if valor.strip() != REASSIGN_CONFIRM_PHRASE:
            raise ValueError(
                f'Escriba "{REASSIGN_CONFIRM_PHRASE}" para confirmar la reasignación masiva'
            )
        return REASSIGN_CONFIRM_PHRASE

    @model_validator(mode="after")
    def _at_least_one_source(self) -> CascadeReassignRequest:
        if (
            self.from_assigned_to is None
            and self.from_dept_code is None
            and self.from_dept is None
        ):
            raise ValueError("Indique from_assigned_to o from_dept_code")
        return self


class CascadeReassignResponse(BaseModel):
    reassigned: int
    # Pasos NO reasignados porque su radicado es terminal (closed/anulado), ADR-028.
    skipped_terminal: int = 0


class PendingListResponse(BaseModel):
    items: list[FlowStepResponse]
    total: int


class HealthResponse(BaseModel):
    status: str
    database: str
