# OrpycaMCP — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
# Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
# Contacto: aurigadl@gmail.com
#
# Software libre: este archivo se distribuye bajo la Licencia Pública General
# Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
# conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
# SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.

"""El tipo de un anexo de la ventanilla sale de su contenido (ADR-052, `filetype`).

`tipo_por_contenido` dejó su tabla de firmas propia por los reconocedores de
`filetype`. Lo que no cambia: solo PDF, JPEG, PNG y TIFF; el MIME devuelto es el
que se guarda; cualquier otra cosa es `AnexoRechazado` con el mismo mensaje.
"""

from __future__ import annotations

import struct
import zlib

import pytest

from document.core.anexos_publicos import AnexoRechazado, tipo_por_contenido

MENSAJE = (
    "Solo se admiten archivos PDF, JPG, PNG o TIFF. El archivo enviado no "
    "corresponde a ninguno de esos formatos (se comprueba su contenido, no "
    "su extensión ni el tipo declarado)."
)


def _trozo_png(tipo: bytes, datos: bytes) -> bytes:
    crc = zlib.crc32(tipo + datos)
    return struct.pack(">I", len(datos)) + tipo + datos + struct.pack(">I", crc)


_FIRMA_PNG = b"\x89PNG\r\n\x1a\n"
_IHDR = _trozo_png(b"IHDR", struct.pack(">IIBBBBB", 1, 1, 8, 6, 0, 0, 0))

PDF = b"%PDF-1.7\n%\xe2\xe3\xcf\xd3\n1 0 obj\n<<>>\nendobj\n"
JPEG = b"\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00"
PNG = _FIRMA_PNG + _IHDR + _trozo_png(b"IDAT", b"\x00") + _trozo_png(b"IEND", b"")
TIFF_II = b"II*\x00\x08\x00\x00\x00\x00\x00\x00\x00"
TIFF_MM = b"MM\x00*\x00\x00\x00\x08\x00\x00\x00\x00"


@pytest.mark.parametrize(
    ("datos", "mime"),
    [
        (PDF, "application/pdf"),
        (JPEG, "image/jpeg"),
        (PNG, "image/png"),
        (TIFF_II, "image/tiff"),
        (TIFF_MM, "image/tiff"),
    ],
    ids=["pdf", "jpeg", "png", "tiff-little-endian", "tiff-big-endian"],
)
def test_los_cuatro_formatos_admitidos_devuelven_su_mime(datos: bytes, mime: str) -> None:
    assert tipo_por_contenido(datos) == mime


def test_un_png_animado_sigue_siendo_png() -> None:
    """`filetype.guess()` lo daría como `image/apng` (su reconocedor va antes que
    el de PNG). La tabla anterior lo admitía como `image/png`, y así sigue."""
    apng = _FIRMA_PNG + _IHDR + _trozo_png(b"acTL", struct.pack(">II", 1, 0)) + _trozo_png(b"IDAT", b"\x00")
    assert tipo_por_contenido(apng) == "image/png"


@pytest.mark.parametrize(
    "datos",
    [
        b"MZ\x90\x00\x03\x00\x00\x00ejecutable",  # EXE
        b"PK\x03\x04\x14\x00\x06\x00[Content_Types].xml",  # DOCX/ZIP
        b"GIF89a\x01\x00\x01\x00\x80\x00\x00",  # una imagen que no está en la lista
        b"<html><body>hola</body></html>",
        b"basura delante %PDF-1.7\n",  # la ventanilla exige la firma al principio
        b"",
    ],
    ids=["exe", "docx", "gif", "html", "pdf-con-prefijo", "vacio"],
)
def test_lo_demas_se_rechaza_con_el_mensaje_en_espanol(datos: bytes) -> None:
    with pytest.raises(AnexoRechazado) as exc:
        tipo_por_contenido(datos)
    assert str(exc.value) == MENSAJE
