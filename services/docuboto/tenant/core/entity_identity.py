# OrpycaMCP — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
# Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
# Contacto: aurigadl@gmail.com
#
# Software libre: este archivo se distribuye bajo la Licencia Pública General
# Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
# conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
# SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.

"""Identidad pública de la entidad: escudo y color (CR-001 §4.4).

Módulo PURO (sin BD). El escudo se admite solo en PNG: un SVG puede llevar scripts, y
este archivo se sirve sin sesión.
"""

from __future__ import annotations

import hashlib
import re
import struct
import uuid
import zlib
from typing import Any, TypeGuard

#: Claves de `sgd_param_admin`. El escudo guarda el id de su archivo; vacío = sin escudo.
SHIELD_PARAM = "entidad_escudo"
COLOR_PARAM = "entidad_color"

SHIELD_MAX_BYTES = 200 * 1024
#: 200 KB comprimidos pueden abrirse en una imagen que agote la memoria del navegador.
SHIELD_MAX_SIDE = 4000

#: Contraste mínimo del texto normal (WCAG 2.1, 1.4.3, nivel AA).
MIN_CONTRAST = 4.5

_PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
_COLOR = re.compile(r"#[0-9a-fA-F]{6}")
_HTTP_URL = re.compile(r"https?://[^\s<>\"']+", re.IGNORECASE)


def shield_version(file_id: uuid.UUID) -> str:
    """Lo que cambia en la URL y el `ETag` con cada escudo.

    No es el id del archivo: con él, quien radica podría adjuntar el escudo a un radicado,
    y eliminar ese expediente borraría el escudo.
    """
    return hashlib.sha256(file_id.bytes).hexdigest()[:16]


def is_png(data: bytes) -> bool:
    """¿Es un PNG entero, de lado razonable y sin nada después del final?

    Recorre los bloques con su CRC. No descomprime la imagen.
    """
    if not data.startswith(_PNG_SIGNATURE):
        return False
    pos, first, has_pixels = len(_PNG_SIGNATURE), True, False
    while pos + 12 <= len(data):
        length = int.from_bytes(data[pos : pos + 4], "big")
        end = pos + 12 + length
        if end > len(data):
            return False
        kind, body = data[pos + 4 : pos + 8], data[pos + 8 : end - 4]
        if zlib.crc32(kind + body) != int.from_bytes(data[end - 4 : end], "big"):
            return False
        if first:
            if kind != b"IHDR" or length != 13:
                return False
            width, height = struct.unpack(">II", body[:8])
            if not (0 < width <= SHIELD_MAX_SIDE and 0 < height <= SHIELD_MAX_SIDE):
                return False
            first = False
        has_pixels = has_pixels or kind == b"IDAT"
        if kind == b"IEND":
            return has_pixels and end == len(data)
        pos = end
    return False


def _contrast_with_white(color: str) -> float:
    def linear(channel: int) -> float:
        c = channel / 255
        return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4

    r, g, b = (linear(int(color[i : i + 2], 16)) for i in (1, 3, 5))
    return 1.05 / (0.2126 * r + 0.7152 * g + 0.0722 * b + 0.05)


def http_url(value: str | None) -> str | None:
    """`value` si es una URL http(s). Se enlaza sin sesión: `javascript:` sería XSS."""
    return value if value and _HTTP_URL.fullmatch(value) else None


def is_valid_color(value: Any) -> TypeGuard[str]:
    """`#RRGGBB` sobre el que se lee texto blanco (y que se lee sobre blanco)."""
    return (
        isinstance(value, str)
        and _COLOR.fullmatch(value) is not None
        and _contrast_with_white(value) >= MIN_CONTRAST
    )
