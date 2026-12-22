# OrpycaMCP — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
# Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
# Contacto: aurigadl@gmail.com
#
# Software libre: este archivo se distribuye bajo la Licencia Pública General
# Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
# conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
# SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.

"""Cada fila «demostrado» de conformidad.md nombra un test que existe (ADR-055 §6).

Una casilla no prueba que una obligación se cumple. Esta lista solo afirma
«demostrado» cuando nombra una prueba; el guardián exige que esa prueba esté
en el árbol. Una fila sin prueba dice `no demostrado`, aunque el código exista.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

_RAIZ = Path(__file__).resolve().parents[2]
_DOC = _RAIZ / "docs" / "es" / "conformidad.md"
_TESTS = (
    _RAIZ / "services" / "docuboto" / "tests",
    _RAIZ / "shared" / "tests",
)
_FILA = re.compile(
    r"^\| (?P<obligacion>[^|]+) \| (?P<norma>[^|]+) \| (?P<archivo>[^|]+) \| (?P<prueba>[^|]+) \|$"
)
_NO_DEMOSTRADO = "no demostrado"

pytestmark = pytest.mark.skipif(
    not _DOC.is_file(),
    reason="docs/es/conformidad.md no está en este árbol",
)


def _filas() -> list[dict[str, str]]:
    filas: list[dict[str, str]] = []
    for linea in _DOC.read_text(encoding="utf-8").splitlines():
        m = _FILA.match(linea)
        if not m:
            continue
        if m.group("obligacion").strip() in {"Obligación", "---"}:
            continue
        if set(m.group("obligacion").strip()) <= {"-"}:
            continue
        filas.append({k: v.strip() for k, v in m.groupdict().items()})
    return filas


def _prueba_existe(nombre: str) -> bool:
    patron = re.compile(rf"^(async )?def {re.escape(nombre)}\(", re.M)
    for raiz in _TESTS:
        if not raiz.is_dir():
            continue
        for path in raiz.rglob("test_*.py"):
            if patron.search(path.read_text(encoding="utf-8")):
                return True
    return False


def test_el_censo_de_conformidad_no_esta_vacio() -> None:
    filas = _filas()
    assert len(filas) >= 20, "conformidad.md no tiene filas de obligación"
    assert any(f["prueba"] != _NO_DEMOSTRADO for f in filas)
    assert any(f["prueba"] == _NO_DEMOSTRADO for f in filas)


def test_cada_archivo_citado_existe() -> None:
    faltan = []
    for fila in _filas():
        archivo = fila["archivo"].strip("`")
        if archivo in {"—", "-", ""}:
            assert fila["prueba"] == _NO_DEMOSTRADO, (
                f"{fila['obligacion']}: sin archivo y marcada como demostrada"
            )
            continue
        if not (_RAIZ / archivo).is_file():
            faltan.append(f"{fila['obligacion']}: no existe {archivo}")
    assert not faltan, "archivos citados que no están en el árbol:\n" + "\n".join(faltan)


def test_cada_fila_demostrada_nombra_un_test_que_existe() -> None:
    faltan = []
    for fila in _filas():
        prueba = fila["prueba"].strip("`")
        if prueba == _NO_DEMOSTRADO:
            continue
        assert prueba.startswith("test_"), (
            f"{fila['obligacion']}: la prueba debe ser un nombre `test_…` o `{_NO_DEMOSTRADO}`"
        )
        if not _prueba_existe(prueba):
            faltan.append(f"{fila['obligacion']}: no existe {prueba}")
    assert not faltan, "pruebas citadas que no están en el árbol:\n" + "\n".join(faltan)


def test_el_roadmap_vivo_remite_a_conformidad() -> None:
    for rel in ("docs/es/roadmap.md", "docs/en/roadmap.md"):
        texto = (_RAIZ / rel).read_text(encoding="utf-8")
        assert "conformidad.md" in texto
        assert "historia/roadmap.md" in texto
