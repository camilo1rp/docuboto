# OrpycaMCP — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
# Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
# Contacto: aurigadl@gmail.com
#
# Software libre: este archivo se distribuye bajo la Licencia Pública General
# Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
# conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
# SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.

"""El guardián de ADR-052 §4: toda dependencia está fijada y se usa.

Antes, `pypdf` estaba declarado como dependencia de producción y solo lo
importaba una prueba, y los 23 requisitos de `requirements.txt` se declaraban
con `>=`. Nada de eso fallaba en ningún sitio.

Lo que se comprueba:

* **Fijación exacta.** Todo `requirements*.txt` declara `==`, y ningún
  `pip install` de un Dockerfile usa un rango. El lock es el archivo de
  restricciones de la imagen: el `.txt` y el `.lock` dicen la misma versión, y
  el `.lock` no cita archivos de fuera del árbol (el anterior citaba un
  `cons.txt` de un directorio temporal y no se podía regenerar igual).
* **Uso.** Cada dependencia del bloque de producción se importa en el código de
  producción de `services/docuboto/`, y cada una del bloque de pruebas en
  `services/docuboto/tests/`. Las pocas que se usan sin `import` están en
  `SIN_IMPORT`, cada una con la evidencia de su uso, que también se comprueba.
"""

from __future__ import annotations

import ast
import re
import tomllib
from pathlib import Path

from packaging.requirements import Requirement

from tests._compose import RAIZ

APP = RAIZ / "services" / "docuboto"
REQUISITOS = APP / "requirements.txt"
LOCK = APP / "requirements.lock"
SHARED = RAIZ / "shared"

#: Donde hay Dockerfiles. Un glob `**` recorrería `frontend/node_modules`.
DOCKERFILES = ("Dockerfile*", "*/Dockerfile*", "docs/templates/*/Dockerfile*")

#: Comentario que separa el bloque de producción del de pruebas en `requirements.txt`.
MARCA_PRUEBAS = "# Pruebas:"

#: Distribución → módulos que se importan, cuando no se deducen del nombre.
MODULOS = {
    "argon2-cffi": {"argon2"},
    "odfpy": {"odf"},
    "pyjwt": {"jwt"},
}

#: Se usan sin un `import` en el código. Cada una lleva un archivo y un texto
#: que demuestran el uso: si el texto desaparece, la exención cae.
SIN_IMPORT = {
    "python-multipart": (
        "document/routers/public.py",
        "UploadFile",
        "FastAPI lo carga para leer formularios y archivos subidos",
    ),
    "uvicorn": (
        "../../infra/Dockerfile.app",
        'CMD ["uvicorn"',
        "es el servidor que arranca la imagen",
    ),
    "pytest-timeout": (
        "pytest.ini",
        "--timeout=",
        "plugin de pytest activado por opción, no por import",
    ),
}


def _normaliza(nombre: str) -> str:
    return re.sub(r"[-_.]+", "-", nombre).lower()


def _requisitos(texto: str) -> list[Requirement]:
    reqs: list[Requirement] = []
    for linea in texto.splitlines():
        linea = linea.split("#", 1)[0].strip()
        if linea and not linea.startswith("-"):
            reqs.append(Requirement(linea))
    return reqs


def _bloques() -> tuple[list[Requirement], list[Requirement]]:
    lineas = REQUISITOS.read_text(encoding="utf-8").splitlines()
    marcas = [i for i, linea in enumerate(lineas) if linea.startswith(MARCA_PRUEBAS)]
    assert len(marcas) == 1, f"`{MARCA_PRUEBAS}` separa los dos bloques de {REQUISITOS.name}"
    corte = marcas[0]
    return _requisitos("\n".join(lineas[:corte])), _requisitos("\n".join(lineas[corte:]))


def _sin_fijar(req: Requirement) -> bool:
    specs = list(req.specifier)
    return len(specs) != 1 or specs[0].operator != "==" or specs[0].version.endswith(".*")


def _version_fijada(req: Requirement) -> str:
    return next(iter(req.specifier)).version


def _modulos_importados(archivos: list[Path]) -> set[str]:
    modulos: set[str] = set()
    for f in archivos:
        for n in ast.walk(ast.parse(f.read_text(encoding="utf-8"))):
            if isinstance(n, ast.Import):
                modulos |= {a.name.split(".")[0] for a in n.names}
            elif isinstance(n, ast.ImportFrom) and n.module and n.level == 0:
                modulos.add(n.module.split(".")[0])
    return modulos


def _modulos_de(nombre: str) -> set[str]:
    nombre = _normaliza(nombre)
    return MODULOS.get(nombre, {nombre.replace("-", "_")})


def _fuentes() -> tuple[list[Path], list[Path]]:
    todas = sorted(APP.rglob("*.py"))
    pruebas = [f for f in todas if (APP / "tests") in f.parents]
    produccion = sorted(set(todas) - set(pruebas))
    return produccion, pruebas


def _sin_uso(reqs: list[Requirement], importados: set[str]) -> list[str]:
    return sorted(
        r.name
        for r in reqs
        if _normaliza(r.name) not in SIN_IMPORT and not (_modulos_de(r.name) & importados)
    )


def _lock() -> dict[str, str]:
    return {_normaliza(r.name): _version_fijada(r) for r in _requisitos(LOCK.read_text(encoding="utf-8"))}


def _instalaciones_en_dockerfiles() -> list[tuple[Path, str]]:
    """Cada `pip install` de un Dockerfile, con sus líneas de continuación unidas."""
    hallados: list[tuple[Path, str]] = []
    for f in sorted({f for patron in DOCKERFILES for f in RAIZ.glob(patron)}):
        texto = f.read_text(encoding="utf-8").replace("\\\n", " ")
        hallados += [(f, m.group(0)) for m in re.finditer(r"pip install[^\n]*", texto)]
    return hallados


# ─── Fijación exacta ─────────────────────────────────────────────────────────


def test_todo_requirements_txt_fija_con_igual() -> None:
    archivos = sorted(RAIZ.glob("services/*/requirements*.txt")) + sorted(
        RAIZ.glob("docs/templates/*/requirements*.txt")
    )
    assert REQUISITOS in archivos, "el glob no encontró services/docuboto/requirements.txt"
    sueltos = [
        f"{a.relative_to(RAIZ)}: {r}"
        for a in archivos
        for r in _requisitos(a.read_text(encoding="utf-8"))
        if _sin_fijar(r)
    ]
    assert not sueltos, "ADR-052 §4: solo `==` en un requirements:\n  " + "\n  ".join(sueltos)


def test_el_txt_y_el_lock_dicen_la_misma_version() -> None:
    lock = _lock()
    produccion, pruebas = _bloques()
    distintas = [
        f"{r} y el lock dice {lock.get(_normaliza(r.name), 'nada')}"
        for r in produccion + pruebas
        if lock.get(_normaliza(r.name)) != _version_fijada(r)
    ]
    assert not distintas, (
        "requirements.txt y requirements.lock discrepan; regenera el lock con el "
        "comando de la cabecera de requirements.txt:\n  " + "\n  ".join(distintas)
    )


def test_el_lock_no_cita_archivos_de_fuera_del_arbol() -> None:
    citas = re.findall(r"^\s*#\s+(?:via\s+)?-[rc]\s+(\S+)", LOCK.read_text(encoding="utf-8"), re.M)
    assert citas, "el lock no cita ningún -r: ¿se regeneró sin anotaciones?"
    fuera = sorted({c for c in citas if c.startswith("/") or not (RAIZ / c).is_file()})
    assert not fuera, f"el lock no se puede regenerar desde el árbol; cita: {fuera}"


def test_ningun_dockerfile_instala_con_rango() -> None:
    lock = _lock()
    instalaciones = _instalaciones_en_dockerfiles()
    assert len(instalaciones) >= 3, "no se encontraron los `pip install` de los Dockerfiles"
    fallos: list[str] = []
    for f, linea in instalaciones:
        if re.search(r"[<>]|~=|!=", linea):
            fallos.append(f"{f.relative_to(RAIZ)}: rango en `{linea}`")
        for nombre, version in re.findall(r"[\"']([A-Za-z0-9_.\-\[\]]+)==([^\"']+)[\"']", linea):
            fijada = lock.get(_normaliza(Requirement(nombre).name))
            if fijada is not None and fijada != version:
                fallos.append(f"{f.relative_to(RAIZ)}: {nombre}=={version} y el lock dice {fijada}")
    assert not fallos, "\n  ".join(fallos)


# ─── Uso ─────────────────────────────────────────────────────────────────────


def test_cada_dependencia_de_produccion_se_importa_en_produccion() -> None:
    produccion, _ = _bloques()
    fuentes, _ = _fuentes()
    assert len(fuentes) > 400, "el censo de fuentes de producción se quedó corto"
    sobrantes = _sin_uso(produccion, _modulos_importados(fuentes))
    assert not sobrantes, (
        "Declaradas como producción y sin ningún import de producción (ADR-052 §4). "
        "Si solo las usa una prueba, van al bloque de pruebas; si nada las usa, "
        f"fuera: {sobrantes}"
    )


def test_cada_dependencia_de_pruebas_se_importa_en_las_pruebas() -> None:
    _, pruebas = _bloques()
    _, fuentes = _fuentes()
    assert len(fuentes) > 500, "el censo de fuentes de prueba se quedó corto"
    sobrantes = _sin_uso(pruebas, _modulos_importados(fuentes))
    assert not sobrantes, f"Declaradas para pruebas y ninguna prueba las importa: {sobrantes}"


def test_las_exenciones_siguen_teniendo_su_evidencia() -> None:
    produccion, pruebas = _bloques()
    declaradas = {_normaliza(r.name) for r in produccion + pruebas}
    fallos: list[str] = []
    for nombre, (archivo, texto, razon) in SIN_IMPORT.items():
        if nombre not in declaradas:
            fallos.append(f"{nombre}: exenta y ya no declarada; quítala de SIN_IMPORT")
        elif texto not in (APP / archivo).resolve().read_text(encoding="utf-8"):
            fallos.append(f"{nombre}: «{razon}», pero `{texto}` ya no está en {archivo}")
    assert not fallos, "\n  ".join(fallos)


def test_shared_importa_lo_que_declara() -> None:
    proyecto = tomllib.loads((SHARED / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    extras = [d for grupo in proyecto.get("optional-dependencies", {}).values() for d in grupo]
    declaradas = [Requirement(d) for d in proyecto["dependencies"] + extras]
    assert {_normaliza(r.name) for r in declaradas} >= {"asyncpg", "starlette", "cryptography"}
    importados = _modulos_importados(sorted((SHARED / "orpycamcp_common").rglob("*.py")))
    assert not _sin_uso(declaradas, importados)


# ─── Controles positivos del propio guardián ─────────────────────────────────


def test_el_guardian_ve_un_rango_y_una_dependencia_sin_uso() -> None:
    assert _sin_fijar(Requirement("pypdf>=4.2.0"))
    assert _sin_fijar(Requirement("pypdf==4.*"))
    assert _sin_fijar(Requirement("pypdf>=4,<5"))
    assert not _sin_fijar(Requirement("PyJWT[crypto]==2.15.0"))
    assert _sin_uso([Requirement("pypdf==6.21.4")], {"fastapi"}) == ["pypdf"]
    assert _sin_uso([Requirement("argon2-cffi==23.1.0")], {"argon2"}) == []
