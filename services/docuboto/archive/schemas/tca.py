# OrpycaMCP — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
# Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
# Contacto: aurigadl@gmail.com
#
# Software libre: este archivo se distribuye bajo la Licencia Pública General
# Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
# conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
# SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.

"""La tabla de control de acceso (TCA) de una versión de serie (ADR-055 §2)."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

AccessCategory = Literal["publica", "reservada", "clasificada"]

#: La misma escala que `nivel_seguridad`: 1 pública, 2 reservada, 3 clasificada.
ACCESS_CATEGORIES: dict[int, AccessCategory] = {1: "publica", 2: "reservada", 3: "clasificada"}


class TcaUpsert(BaseModel):
    """Lo que el archivista declara. La coherencia entre campos la valida el servicio (y el CHECK)."""

    access_level: int = Field(..., ge=1, le=3)
    reserve_cause: str | None = Field(default=None, max_length=60)
    legal_norm: str | None = Field(default=None, max_length=160)
    reserve_term_months: int | None = Field(default=None, ge=1, le=180)


class TcaCause(BaseModel):
    code: str
    article: str
    literal: str
    description: str


class TcaEntry(BaseModel):
    serie_id: uuid.UUID
    access_level: int
    access_category: AccessCategory
    reserve_cause: TcaCause | None
    legal_norm: str | None
    reserve_term_months: int | None
    updated_at: datetime
