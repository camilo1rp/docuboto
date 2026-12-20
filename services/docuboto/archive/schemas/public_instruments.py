# OrpycaMCP — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
# Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
# Contacto: aurigadl@gmail.com
#
# Software libre: este archivo se distribuye bajo la Licencia Pública General
# Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
# conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
# SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.


"""Esquemas de los instrumentos publicados (ADR-055 §1).

Cada respuesta pública tiene su propia **lista blanca**: no reutiliza el esquema de la
API autenticada (`TrdSerieResponse`, `PlanResponse`), para que un campo interno que se
añada allí no salga aquí sin que nadie lo decida. `tests/archive/test_public_instruments.py`
fija las claves exactas.

Lo que nunca sale: ids internos, autoría (`created_by`, `aprobado_por`), la deliberación del
Comité (`acta_comite`, `fecha_aprobacion_comite`), el radicado del RUSD, la justificación de
valoración de una TVD y, del PINAR, el responsable y el recurso de cada proyecto (texto libre
que puede nombrar a una persona) y el seguimiento.
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel, Field

InstrumentKind = Literal["ccd", "trd", "tvd", "tca", "pinar"]


class PublicEntity(BaseModel):
    #: `null` si la entidad no ha configurado su nombre (no se inventa con el slug).
    name: str | None = None
    acronym: str | None = None


class PublishedInstrument(BaseModel):
    kind: InstrumentKind
    #: Código de la serie TRD o de la agrupación TVD; `null` para el CCD y el PINAR.
    code: str | None = None
    name: str
    version: int | None = None
    administrative_act: str | None = None
    #: Convalidación (TRD/TVD) o aprobación (PINAR).
    adopted_on: date | None = None
    #: Ruta pública del documento, relativa al host del API.
    path: str


class InstrumentIndex(BaseModel):
    entity: PublicEntity
    instruments: list[PublishedInstrument] = Field(default_factory=list)
    generated_at: datetime


class PublicProducer(BaseModel):
    code: int
    name: str


class PublicDocumentType(BaseModel):
    code: str
    name: str


class PublicSubseries(BaseModel):
    code: str
    name: str
    description: str | None = None
    version: int
    management_years: int | None = None
    central_years: int | None = None
    disposition: str
    document_types: list[PublicDocumentType] = Field(default_factory=list)


class PublicSeries(BaseModel):
    """Una serie TRD o una agrupación TVD en su versión vigente, con sus subseries vigentes."""

    instrument_type: Literal["TRD", "TVD"]
    code: str
    name: str
    description: str | None = None
    version: int
    status: str
    valid_from: date | None = None
    administrative_act: str | None = None
    convalidated_on: date | None = None
    convalidating_body: str | None = None
    published_on: date | None = None
    management_years: int | None = None
    central_years: int | None = None
    disposition: str
    #: Solo TVD: el fondo acumulado y sus fechas extremas.
    fonds_name: str | None = None
    earliest_date: date | None = None
    latest_date: date | None = None
    producers: list[PublicProducer] = Field(default_factory=list)
    document_types: list[PublicDocumentType] = Field(default_factory=list)
    subseries: list[PublicSubseries] = Field(default_factory=list)


class PublicPinarObjective(BaseModel):
    description: str
    order: int


class PublicPinarProject(BaseModel):
    name: str
    goal: str | None = None
    indicator: str | None = None
    start_date: date | None = None
    end_date: date | None = None
    status: str
    progress_pct: int
    #: Descripción del objetivo al que aporta, si lo tiene.
    objective: str | None = None


class PublicPinarInstrumentRef(BaseModel):
    kind: str
    ref: str
    description: str | None = None


class PublicPinar(BaseModel):
    """El PINAR que rige: el que está en ejecución o, si no hay, el último aprobado."""

    version: int
    valid_from: date | None = None
    valid_to: date | None = None
    vision: str | None = None
    administrative_act: str | None = None
    status: Literal["aprobado", "en_ejecucion"]
    approved_at: datetime | None = None
    objectives: list[PublicPinarObjective] = Field(default_factory=list)
    projects: list[PublicPinarProject] = Field(default_factory=list)
    instruments: list[PublicPinarInstrumentRef] = Field(default_factory=list)


class PublicTcaCause(BaseModel):
    code: str
    article: str
    literal: str
    description: str


class PublicTcaEntry(BaseModel):
    """Una fila de la TCA (ADR-055 §2): la categoría de acceso declarada de una serie que rige."""

    instrument_type: Literal["TRD", "TVD"]
    code: str
    name: str
    version: int
    #: Código de la serie padre si la fila es de una subserie.
    parent_code: str | None = None
    access_category: Literal["publica", "reservada", "clasificada"]
    cause: PublicTcaCause | None = None
    #: La norma que sustenta la clasificación o la reserva (cita con patrón controlado).
    legal_norm: str | None = None
    reserve_term_months: int | None = None


class PublicTca(BaseModel):
    entity: PublicEntity
    entries: list[PublicTcaEntry] = Field(default_factory=list)
    generated_at: datetime
