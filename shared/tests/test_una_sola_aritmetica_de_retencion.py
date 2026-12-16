# OrpycaMCP — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
# Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
# Contacto: aurigadl@gmail.com
#
# Software libre: este archivo se distribuye bajo la Licencia Pública General
# Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
# conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
# SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.

"""La retención suma años en un solo sitio (ADR-052 §2, «una función»).

Sumar años de calendario a una fecha estaba escrito cinco veces, en archivo y en
storage. Ahora vive en `orpycamcp_common.retencion.sumar_anios`, y este
guardián falla si reaparece fuera de allí, en el código de producción de
`services/docuboto/` o de `shared/orpycamcp_common/`, con cualquiera de sus dos
formas:

* `fecha.replace(year=fecha.year + n)`, la suma de calendario a mano;
* `timedelta(days=365 * n)`, la que se equivoca en los bisiestos.
"""

from __future__ import annotations

import ast
from datetime import UTC, date, datetime
from pathlib import Path

import pytest
from orpycamcp_common.retencion import MAX_ANIOS_RETENCION, MIN_ANIOS_RETENCION, sumar_anios

from tests._compose import RAIZ

LA_FUNCION = RAIZ / "shared" / "orpycamcp_common" / "retencion.py"


def _es_suma_de_anios(nodo: ast.AST) -> bool:
    """`x.replace(year=<algo>.year + n)` o `timedelta(days=365 * n)`."""
    if not isinstance(nodo, ast.Call):
        return False
    nombre = nodo.func.attr if isinstance(nodo.func, ast.Attribute) else getattr(nodo.func, "id", "")
    for kw in nodo.keywords:
        valor = kw.value
        if nombre == "replace" and kw.arg == "year" and isinstance(valor, ast.BinOp):
            lados = (valor.left, valor.right)
            if isinstance(valor.op, ast.Add) and any(
                isinstance(lado, ast.Attribute) and lado.attr == "year" for lado in lados
            ):
                return True
        if nombre == "timedelta" and kw.arg == "days" and isinstance(valor, ast.BinOp):
            if isinstance(valor.op, ast.Mult) and any(
                isinstance(lado, ast.Constant) and lado.value in (365, 365.25)
                for lado in (valor.left, valor.right)
            ):
                return True
    return False


def _sumas_en(archivo: Path) -> list[int]:
    arbol = ast.parse(archivo.read_text(encoding="utf-8"))
    return [n.lineno for n in ast.walk(arbol) if _es_suma_de_anios(n)]


def _fuentes_de_produccion() -> list[Path]:
    app = RAIZ / "services" / "docuboto"
    pruebas = app / "tests"
    fuentes = [f for f in app.rglob("*.py") if pruebas not in f.parents]
    return sorted(fuentes + list((RAIZ / "shared" / "orpycamcp_common").rglob("*.py")))


def test_solo_retencion_py_suma_anios() -> None:
    fuentes = _fuentes_de_produccion()
    assert len(fuentes) > 400, "el censo de fuentes se quedó corto"
    copias = [
        f"{f.relative_to(RAIZ)}:{linea}"
        for f in fuentes
        if f != LA_FUNCION
        for linea in _sumas_en(f)
    ]
    assert not copias, (
        "Suma de años escrita a mano fuera de orpycamcp_common.retencion: use "
        "sumar_anios (ADR-052).\n  " + "\n  ".join(copias)
    )


def test_el_guardian_ve_la_suma_de_verdad() -> None:
    """Control positivo: la propia función y las dos formas, escritas sueltas."""
    assert _sumas_en(LA_FUNCION), "el guardián no reconoce la suma de retencion.py"
    for codigo in (
        "fin = inicio.replace(year=inicio.year + anios)",
        "fin = inicio.replace(month=2, day=28, year=n + inicio.year)",
        "fin = inicio + timedelta(days=365 * anios)",
        "fin = inicio + timedelta(days=anios * 365)",
    ):
        assert any(_es_suma_de_anios(n) for n in ast.walk(ast.parse(codigo))), codigo
    for inocente in ("d = hoy.replace(year=2026)", "x = timedelta(days=365)", "x = timedelta(days=30 * n)"):
        assert not any(_es_suma_de_anios(n) for n in ast.walk(ast.parse(inocente))), inocente


@pytest.mark.parametrize(
    ("fecha", "anios", "esperada"),
    [
        (date(2026, 1, 1), 5, date(2031, 1, 1)),  # el bisiesto de 2028 no resta un día
        (date(2024, 2, 29), 1, date(2025, 2, 28)),  # 29 de febrero en año no bisiesto
        (date(2024, 2, 29), 4, date(2028, 2, 29)),
        (date(2026, 12, 31), 100, date(2126, 12, 31)),
    ],
)
def test_sumar_anios_es_de_calendario(fecha: date, anios: int, esperada: date) -> None:
    assert sumar_anios(fecha, anios) == esperada


def test_sumar_anios_conserva_hora_y_zona() -> None:
    inicio = datetime(2024, 2, 29, 13, 45, 7, 123, tzinfo=UTC)
    assert sumar_anios(inicio, 1) == datetime(2025, 2, 28, 13, 45, 7, 123, tzinfo=UTC)


def test_las_cotas() -> None:
    assert (MIN_ANIOS_RETENCION, MAX_ANIOS_RETENCION) == (1, 100)
