# OrpycaMCP — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
# Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
# Contacto: aurigadl@gmail.com
#
# Software libre: este archivo se distribuye bajo la Licencia Pública General
# Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
# conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
# SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.

"""
Guard de la taxonomía de `tipo` de `preservacion_worm_objeto` (E10, remedio del
gate de disposición). Convierte en fallo de CI la ÚNICA vía de deriva
peligrosa que los auditores de seguridad y conformidad señalaron: dos
allowlists sincronizadas a mano (el CHECK de `tipo` del esquema y las constantes
de `app.core.preservacion_tipos`).

Si alguien añade un `tipo` nuevo al CHECK sin clasificarlo como CONTENIDO o
INSTRUMENTO DE CONTROL, estos tests fallan → obliga a decidir explícitamente
(en vez de que un tipo de contenido caiga por accidente en el set de
exclusión, o un tipo nuevo quede sin política de gate).
"""

from __future__ import annotations

import pathlib
import re

from storage.core.preservacion_tipos import (
    ALL_WORM_TIPOS,
    CONTENT_TIPOS,
    CONTROL_INSTRUMENT_TIPOS,
)

_MIGRACIONES = pathlib.Path(__file__).resolve().parents[3] / "docuboto" / "migrations" / "tenant"


def _tipos_from_check() -> frozenset[str]:
    """Extrae los valores del CHECK `preservacion_worm_objeto_tipo_check`.

    Recorre TODA la cadena única (ADR-053) en vez de apuntar a un archivo por
    su nombre, y exige que el CHECK esté definido exactamente una vez: un
    guardián que apunta a un archivo fijo caduca el día que alguien mueve la
    tabla.
    """
    definiciones: list[list[str]] = []
    for archivo in sorted(_MIGRACIONES.glob("*.sql")):
        for linea in archivo.read_text(encoding="utf-8").splitlines():
            if linea.lstrip().startswith("--"):
                continue
            m = re.search(
                r"CONSTRAINT preservacion_worm_objeto_tipo_check CHECK "
                r"\(\(tipo = ANY \(ARRAY\[([^\]]*)\]\)\)\)",
                linea,
            )
            if m:
                definiciones.append(re.findall(r"'([^']+)'::text", m.group(1)))
    assert len(definiciones) == 1, "se esperaba exactamente un CHECK de `tipo` en la cadena"
    assert len(definiciones[0]) == len(set(definiciones[0]))
    return frozenset(definiciones[0])


def test_content_y_control_son_disjuntos():
    """Ningún tipo puede ser a la vez contenido e instrumento de control."""
    assert CONTENT_TIPOS.isdisjoint(CONTROL_INSTRUMENT_TIPOS)


def test_el_indice_nunca_se_excluye_del_gate():
    """El contenido documental JAMÁS debe estar en el set de exclusión del gate
    (excluirlo abriría un borrado prematuro del contenido)."""
    assert "indice" not in CONTROL_INSTRUMENT_TIPOS
    assert "firma_lta_renovada" not in CONTROL_INSTRUMENT_TIPOS
    assert "aip" not in ALL_WORM_TIPOS  # ADR-050: el AIP se retiró


def test_all_worm_tipos_coincide_con_el_check_de_la_migracion():
    """`ALL_WORM_TIPOS` debe reflejar EXACTAMENTE el CHECK vigente — un `tipo`
    nuevo en el CHECK sin clasificar (o una constante que el CHECK no admita)
    rompe aquí."""
    assert _tipos_from_check() == ALL_WORM_TIPOS


def test_todo_tipo_del_check_esta_clasificado_exhaustivamente():
    """Cada `tipo` válido debe caer en CONTENIDO o en CONTROL, sin huérfanos."""
    for tipo in _tipos_from_check():
        assert tipo in CONTENT_TIPOS or tipo in CONTROL_INSTRUMENT_TIPOS, (
            f"tipo '{tipo}' del CHECK sin clasificar como contenido/control"
        )
