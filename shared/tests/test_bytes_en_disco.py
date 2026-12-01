# OrpycaMCP — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
# Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
# Contacto: aurigadl@gmail.com
#
# Software libre: este archivo se distribuye bajo la Licencia Pública General
# Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
# conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
# SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.

"""Los bytes de trabajo viven en disco (ADR-050 §1).

Desde ADR-050 cada archivo está en ``{DATA_DIR}/{slug}/{aa}/{sha256}``
(``storage/core/blobs.py``) y los demás dominios guardan su ``file_id``. El
almacén S3 queda SOLO para la preservación (WORM, AIP, réplica, retención legal) y
para la réplica de cada blob en la nube (``storage/core/cloud.py``, ADR-050 PR 2a),
hasta que ADR-050 PR 2b reduzca todo a ``cloud.py``.

Este guardián falla si vuelve el bucket de documentos, si un módulo fuera de la
preservación habla con el cliente S3, o si reaparece una columna que guarda una
clave del almacén en vez de un id.
"""

from __future__ import annotations

import re
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[2]
APP = RAIZ / "services" / "docuboto"

#: Los únicos módulos de producción que pueden usar el cliente S3 hoy.
PRESERVACION = frozenset(
    {
        "storage/core/minio_client.py",
        # La réplica de cada blob en la nube de la entidad (ADR-050 PR 2a).
        "storage/core/cloud.py",
        "storage/services/aip_replica_service.py",
        "storage/services/aip_service.py",
        "storage/services/legal_hold_service.py",
        "storage/services/preservation_worm_service.py",
        # `/health` informa del almacén de preservación; no lee ni escribe objetos.
        "docuboto/routers/health.py",
    }
)

_CLIENTE = re.compile(r"\bget_minio\b|\.put_object\(|\.remove_object\(|presigned_get_object")


def _produccion() -> list[Path]:
    return [
        p
        for p in APP.rglob("*.py")
        if "tests" not in p.relative_to(APP).parts and "__pycache__" not in p.parts
    ]


def test_el_censo_ve_el_arbol() -> None:
    rutas = {str(p.relative_to(APP)) for p in _produccion()}
    assert "storage/core/blobs.py" in rutas
    assert PRESERVACION <= rutas, f"un permitido ya no existe: quítalo -> {sorted(PRESERVACION - rutas)}"


def test_solo_la_preservacion_habla_con_el_almacen() -> None:
    culpables = sorted(
        rel
        for p in _produccion()
        if (rel := str(p.relative_to(APP))) not in PRESERVACION
        and _CLIENTE.search(p.read_text(encoding="utf-8"))
    )
    assert not culpables, (
        f"ADR-050: los bytes de trabajo van por `storage.core.blobs`, no por S3: {culpables}"
    )


def test_no_vuelve_el_bucket_de_documentos() -> None:
    culpables = sorted(
        str(p.relative_to(APP))
        for p in _produccion()
        if "-documents" in p.read_text(encoding="utf-8")
    )
    assert not culpables, culpables


def test_nadie_guarda_claves_del_almacen() -> None:
    """Las columnas que nombraban un objeto (`minio_key*`) son ahora `*_file_id uuid`."""
    sql = list((APP / "migrations").rglob("*.sql"))
    culpables = sorted(
        str(p.relative_to(APP))
        for p in [*_produccion(), *sql]
        if "minio_key" in p.read_text(encoding="utf-8")
    )
    assert not culpables, culpables
    files = (APP / "migrations" / "tenant" / "300_files.sql").read_text(encoding="utf-8")
    tabla = files[files.index("CREATE TABLE files") : files.index(");", files.index("CREATE TABLE files"))]
    assert "bucket" not in tabla and "object_key" not in tabla
