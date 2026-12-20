# OrpycaMCP — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
# Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
# Contacto: aurigadl@gmail.com
#
# Software libre: este archivo se distribuye bajo la Licencia Pública General
# Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
# conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
# SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.

"""Schemas de anulación de radicado en dos pasos (paridad legado)."""

from __future__ import annotations

import uuid
from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field, field_validator


class AnulacionSolicitud(BaseModel):
    # Una causal de solo espacios no es una causal (lo recortaba el proxy de la
    # bandeja; con el BFF único, ADR-056, se exige aquí).
    model_config = ConfigDict(str_strip_whitespace=True)

    causal: str = Field(..., min_length=1, max_length=15)
    motivo: str | None = Field(default=None, max_length=2000)


class AnulacionDecision(BaseModel):
    """Aprobar o rechazar una anulación: la decisión lleva SIEMPRE su motivo.

    Es un acto con efectos jurídicos y traza de auditoría (aprobar deja el radicado
    `anulado`, Ley 594/2000 art. 28; rechazar le dice al solicitante por qué no).
    Antes la exigencia vivía solo en el proxy del frontend y aquí era opcional:
    cualquier otro cliente podía decidir sin motivación registrada. Se fija donde
    manda (ADR-056: el BFF ya no valida por endpoint).
    """

    observacion: str = Field(..., max_length=2000)

    @field_validator("observacion")
    @classmethod
    def _motivada(cls, valor: str) -> str:
        valor = valor.strip()
        if not valor:
            raise ValueError("El motivo de la decisión es obligatorio.")
        return valor


class AnulacionResponse(BaseModel):
    id: uuid.UUID
    radicado_id: uuid.UUID
    estado: str
    causal: str
    motivo: str | None
    solicitado_por: uuid.UUID | None
    solicitado_at: datetime
    decidido_por: uuid.UUID | None
    decidido_at: datetime | None
    observacion: str | None


class AnulacionPendiente(BaseModel):
    """Una fila de la cola del aprobador (`GET /api/v1/anulaciones`).

    Lleva los datos del RADICADO —número, asunto, tipo— además de los de la
    solicitud, porque una cola que solo dijera «hay 7 pendientes» con sus UUID
    obligaría a abrir siete fichas para saber cuál es cuál. El recorte por
    clearance del repositorio es lo que hace seguro traer el asunto.

    `doc_type` viaja a propósito: sobre una Entrada la anulación **no existe**
    como acto (`document/core/reglas_tipo.py`), así que la pantalla necesita poder
    distinguirlo sin una segunda llamada por fila.
    """

    id: uuid.UUID
    radicado_id: uuid.UUID
    estado: str
    causal: str
    motivo: str | None
    solicitado_por: uuid.UUID | None
    solicitado_at: datetime
    tracking_number: str
    subject: str | None
    doc_type: str
    radicado_status: str
