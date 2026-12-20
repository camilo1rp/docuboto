# OrpycaMCP — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
# Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
# Contacto: aurigadl@gmail.com
#
# Software libre: este archivo se distribuye bajo la Licencia Pública General
# Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
# conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
# SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.

"""Schemas de dependencias (organigrama) por tenant (E14)."""

import uuid
from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field, model_validator


class DependenciaCreate(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    codigo: int = Field(..., ge=1, le=999999, description="depe_codi (3-4 dígitos)")
    sigla: str = Field(..., min_length=1, max_length=20)
    nombre: str = Field(..., min_length=1, max_length=100)
    parent_id: uuid.UUID | None = None
    depe_rad_tp2: bool = False
    activo: bool = True


class DependenciaUpdate(BaseModel):
    """Actualización parcial: solo se aplican los campos presentes."""

    model_config = ConfigDict(str_strip_whitespace=True)

    codigo: int | None = Field(
        None, ge=1, le=999999, description="Inmutable: solo se acepta el valor actual (no-op)"
    )
    sigla: str | None = Field(None, min_length=1, max_length=20)
    nombre: str | None = Field(None, min_length=1, max_length=100)
    parent_id: uuid.UUID | None = None
    depe_rad_tp2: bool | None = None
    activo: bool | None = None
    motivo: str | None = Field(
        None,
        min_length=10,
        max_length=1000,
        description=(
            "Acto de reestructuración que motiva el cambio de nombre (opcional). "
            "Se guarda en el historial de nombres y en el asiento; no es un campo de la dependencia."
        ),
    )

    @model_validator(mode="after")
    def _sin_nulos_en_columnas_obligatorias(self) -> "DependenciaUpdate":
        # `parent_id: null` desanida a la raíz; estas columnas son NOT NULL y un
        # `null` explícito llegaba al UPDATE como un 500.
        nulos = [
            campo
            for campo in ("sigla", "nombre", "depe_rad_tp2", "activo")
            if campo in self.model_fields_set and getattr(self, campo) is None
        ]
        if nulos:
            raise ValueError(f"No pueden quedar vacíos: {', '.join(nulos)}")
        return self


class MapeoNombreCreate(BaseModel):
    """Decisión humana: este nombre (ambiguo/huérfano del backfill) ES esta dependencia."""

    model_config = ConfigDict(str_strip_whitespace=True)

    nombre: str = Field(..., min_length=1, max_length=500)
    motivo: str = Field(..., min_length=10, max_length=1000)


class MapeoNombreResponse(BaseModel):
    codigo: int
    nombre: str
    origen: str


class DependenciaResponse(BaseModel):
    id: uuid.UUID
    parent_id: uuid.UUID | None
    codigo: int
    sigla: str
    nombre: str
    depe_rad_tp2: bool
    activo: bool
    created_at: datetime
    updated_at: datetime


class DependenciaNode(DependenciaResponse):
    """Nodo del árbol jerárquico (incluye sus hijos)."""

    children: list["DependenciaNode"] = []
