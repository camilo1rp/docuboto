# OrpycaMCP — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
# Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
# Contacto: aurigadl@gmail.com
#
# Software libre: este archivo se distribuye bajo la Licencia Pública General
# Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
# conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
# SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.

"""Schemas de catálogos de referencia por tenant (E14)."""

import uuid
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

# Ámbito = a qué acto pertenece una causal. Solo `causales` lo tiene (ver
# CON_AMBITO en el repositorio); en el resto de catálogos viaja como None.
Ambito = Literal[
    "devolucion",
    "anulacion",
    "reasignacion",
    "devolucion_postal",
    "general",
]


class CatalogoItemCreate(BaseModel):
    # Código y nombre se recortan antes de contar el mínimo: uno hecho de
    # espacios no identifica nada (antes solo lo hacía el proxy, ADR-056).
    model_config = ConfigDict(str_strip_whitespace=True)

    codigo: str = Field(..., min_length=1, max_length=10)
    nombre: str = Field(..., min_length=1, max_length=100)
    activo: bool = True
    ambito: Ambito | None = None


class CatalogoItemUpdate(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    nombre: str | None = Field(None, min_length=1, max_length=100)
    activo: bool | None = None
    ambito: Ambito | None = None

    @model_validator(mode="after")
    def _sin_null(self) -> "CatalogoItemUpdate":
        # Las tres columnas son `NOT NULL`: se pueden omitir en un `PATCH`, pero un
        # `null` explícito llegaría al `UPDATE` como un 500.
        nulos = [c for c in ("nombre", "activo", "ambito") if c in self.model_fields_set
                 and getattr(self, c) is None]
        if nulos:
            raise ValueError(f"No admiten null: {', '.join(nulos)}")
        return self


class CatalogoItemResponse(BaseModel):
    id: uuid.UUID
    codigo: str
    nombre: str
    activo: bool
    # None en los catálogos que no distinguen acto — el campo existe siempre en
    # la respuesta para que el cliente no tenga que saber cuál es cuál.
    ambito: Ambito | None = None
