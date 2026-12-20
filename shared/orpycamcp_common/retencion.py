# OrpycaMCP — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
# Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
# Contacto: aurigadl@gmail.com
#
# Software libre: este archivo se distribuye bajo la Licencia Pública General
# Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
# conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
# SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.

"""La aritmética de la retención, una sola vez (ADR-052 §2, ADR-050).

Archivo calcula la fecha base y el total de años de la TRD; storage resuelve y
valida la fecha hasta la que el objeto queda protegido. Las dos partes suman
años de calendario a una fecha, y esa suma estaba escrita cinco veces. Ahora
todas llaman a :func:`sumar_anios`, y el techo y el piso de años son las dos
constantes de aquí.
"""

from __future__ import annotations

from datetime import date, datetime
from typing import TypeVar

#: Menos de un año no es una retención: es un error del dato.
MIN_ANIOS_RETENCION = 1

#: Techo de la retención en años. Es también el valor por omisión de
#: `PRESERVATION_MAX_RETENTION_YEARS`, el techo configurable que aplica storage.
MAX_ANIOS_RETENCION = 100

_Fecha = TypeVar("_Fecha", date, datetime)


def sumar_anios(fecha: _Fecha, anios: int) -> _Fecha:
    """``fecha`` más ``anios`` años de CALENDARIO, no ``365 * anios`` días.

    Un plazo de cinco años desde el 2026-01-01 vence el 2031-01-01, y no un día
    antes por el bisiesto de en medio. El 29 de febrero que cae en un año no
    bisiesto pasa al 28 de febrero (la convención civil para ese desbordamiento).
    Devuelve el mismo tipo que recibe: con un ``datetime``, conserva la hora y la
    zona.
    """
    try:
        return fecha.replace(year=fecha.year + anios)
    except ValueError:
        return fecha.replace(month=2, day=28, year=fecha.year + anios)
