# OrpycaMCP — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
# Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
# Contacto: aurigadl@gmail.com
#
# Software libre: este archivo se distribuye bajo la Licencia Pública General
# Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
# conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
# SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.

"""Schemas de configuración por tenant (E14)."""

import uuid
from datetime import date
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, StrictBool


class HolidayCreate(BaseModel):
    # Una descripción hecha de espacios no nombra el día: se recorta antes de
    # contar el mínimo (antes solo lo hacía el proxy del frontend, ADR-056).
    model_config = ConfigDict(str_strip_whitespace=True)

    fecha: date
    descripcion: str = Field(..., min_length=1, max_length=200)
    tipo: Literal["festivo", "puente", "especial"] = "festivo"
    is_national: bool = True


class HolidayResponse(BaseModel):
    id: uuid.UUID
    fecha: date
    descripcion: str
    tipo: str
    is_national: bool


class HolidaySeedRequest(BaseModel):
    year_from: int = Field(..., ge=2000, le=2100)
    year_to: int = Field(..., ge=2000, le=2100)


class BusinessDaysResult(BaseModel):
    from_date: date
    business_days: int
    due_date: date


class ParamResponse(BaseModel):
    key: str
    value: Any


class ParamUpdate(BaseModel):
    value: Any
    #: Justificación del cambio. OBLIGATORIA cuando el cambio relaja la política
    #: de firma (`firma_personal_require_xades`): `422 motivo_requerido`. Se
    #: asienta en `public.audit_log`. Para el resto de parámetros es opcional.
    motivo: str | None = Field(default=None, max_length=500)


class AsistenteUpdate(BaseModel):
    """Cuerpo de ``PUT /config/asistente``: encender o apagar el conocimiento (ADR-037).

    Encender exige ``declaracion_transmision: true`` y que la entidad tenga publicada su
    política de tratamiento. Apagar no pide nada.
    """

    # Booleanos estrictos: `"false"` o `0` no encienden ni apagan nada, y la
    # declaración legal no se da por hecha con un `"true"` de texto (antes solo
    # lo exigía el proxy del frontend, ADR-056).
    habilitado: StrictBool
    #: La entidad declara que la política de tratamiento publicada cubre la transmisión
    #: de datos al proveedor de inteligencia (ADR-045). Solo se exige al
    #: ENCENDER (``422 declaracion_requerida`` si falta).
    declaracion_transmision: StrictBool = False
    motivo: str | None = Field(default=None, max_length=500)


class AsistenteResponse(BaseModel):
    habilitado: bool
    #: ``False`` cuando el valor pedido ya era el vigente (no hubo acto ni asiento).
    cambiado: bool = False


class IntelligenceUpdate(BaseModel):
    """Cuerpo de ``PUT /config/intelligence`` (ADR-045 §4).

    Pasar a ``ppi`` exige ``transmission_statement``. Volver a ``local`` no.
    ``send_metadata`` es el interruptor de los metadatos de plantilla.
    """

    # La declaración se recorta antes de contar los 4000 (lo hacía solo el proxy
    # de la pantalla, ADR-056; el router ya la recortaba después de validarla).
    model_config = ConfigDict(str_strip_whitespace=True)

    provider: Literal["local", "ppi"] | None = None
    send_metadata: bool | None = None
    transmission_statement: str | None = Field(default=None, max_length=4000)


class IntelligenceLevelUpdate(BaseModel):
    """Habilita o deshabilita RESERVADA (2) o CLASIFICADA (3)."""

    model_config = ConfigDict(str_strip_whitespace=True)

    level: Literal[2, 3]
    enabled: bool
    statement: str | None = Field(default=None, max_length=4000)


class IntelligenceResponse(BaseModel):
    provider: Literal["local", "ppi"]
    levels: list[int]
    send_metadata: bool
    suspended: bool
    changed: bool = False
    purge: Literal["accepted", "pending", "not_applicable"] = "not_applicable"


class WithdrawResponse(BaseModel):
    purge_ref: str


class IntelligenceParty(BaseModel):
    id: str = Field(min_length=1, max_length=64)
    name: str = Field(min_length=1, max_length=200)


class IntelligenceRoute(BaseModel):
    """Una fila de la declaración firmada, tal como la devuelve la pasarela."""

    level: Literal["public", "reserved", "classified"]
    hosting: Literal["installation", "hosted"]
    model_aliases: list[str] = Field(min_length=1)
    subprocessors: list[str]
    prompt_and_output_retention: Literal["none", "limited"]
    trains_on_customer_data: bool


class IntelligenceCapabilities(BaseModel):
    """Lo que el administrador tiene que nombrar. Sin la firma."""

    provider: IntelligenceParty
    subprocessors: list[IntelligenceParty]
    routing: list[IntelligenceRoute]


class IntelligenceInventory(BaseModel):
    """Radicados que el proveedor aún conserva. ``complete`` es falso si el
    recorrido se detuvo antes del final."""

    records: int = Field(ge=0)
    complete: bool
