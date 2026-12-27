# OrpycaMCP — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
# Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
# Contacto: aurigadl@gmail.com
#
# Software libre: este archivo se distribuye bajo la Licencia Pública General
# Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
# conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
# SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.

"""Lo que la entidad muestra de sí misma sin sesión (CR-001 §4.4)."""

from __future__ import annotations

from pydantic import BaseModel


class EntityIdentity(BaseModel):
    """Solo lo que la entidad declaró: un dato que falta llega en `null`, no se inventa."""

    #: El parámetro `entidad_nombre` o, si está vacío, el nombre con que se dio de alta.
    name: str
    acronym: str | None = None
    tax_id: str | None = None
    address: str | None = None
    phone: str | None = None
    email: str | None = None
    #: Solo una URL http(s): se puede poner en un `href`.
    website: str | None = None
    opening_hours: str | None = None
    #: `#rrggbb` con contraste AA contra blanco.
    color: str | None = None
    #: Ruta relativa al host. Cambia con cada escudo, así que se puede guardar en caché.
    shield_url: str | None = None


class ShieldResponse(BaseModel):
    shield_url: str | None = None
