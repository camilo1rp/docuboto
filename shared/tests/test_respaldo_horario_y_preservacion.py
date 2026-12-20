# OrpycaMCP — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
# Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
# Contacto: aurigadl@gmail.com
#
# Software libre: este archivo se distribuye bajo la Licencia Pública General
# Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
# conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
# SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.

"""Respaldo horario dump-then-files y política de la credencial S3 de la app (ADR-050)."""

from __future__ import annotations

import ast
import json
import re
from pathlib import Path

from tests._compose import RAIZ

BACKUP = RAIZ / "infra" / "backup.sh"
POLITICA = RAIZ / "infra" / "politica-s3-app.json"
STORAGE_API = RAIZ / "services" / "docuboto" / "storage" / "api.py"


def _sin_comentarios(ruta: Path) -> str:
    return "\n".join(
        linea
        for linea in ruta.read_text(encoding="utf-8").splitlines()
        if not linea.lstrip().startswith("#")
    )


def _metodo(ruta: Path, nombre: str) -> ast.AST:
    arbol = ast.parse(ruta.read_text(encoding="utf-8"), filename=str(ruta))
    for nodo in ast.walk(arbol):
        if isinstance(nodo, (ast.FunctionDef, ast.AsyncFunctionDef)) and nodo.name == nombre:
            return nodo
    raise AssertionError(f"no está {nombre} en {ruta}")


def _nombres(nodo: ast.AST) -> set[str]:
    return {n.id for n in ast.walk(nodo) if isinstance(n, ast.Name)}


def test_el_cron_del_respaldo_es_horario_y_la_prueba_semanal_existe() -> None:
    texto = BACKUP.read_text(encoding="utf-8")
    assert "0 * * * *" in texto
    assert "verify-restore-semanal.sh" in texto
    assert (RAIZ / "infra" / "verify-restore-semanal.sh").is_file()


def test_el_volcado_termina_antes_de_copiar_archivos() -> None:
    t = _sin_comentarios(BACKUP)
    assert t.index("pg_dump") < t.index("s3 sync")
    assert t.index("pg_dump") < t.index("tar -C /data/blobs -cf -")
    etapa_pg = t.index("PostgreSQL (pg_dump")
    etapa_obj = t.index("Almacén de objetos")
    assert etapa_pg < etapa_obj


def test_la_politica_no_deja_saltarse_el_sellado_ni_cambiar_el_cubo() -> None:
    """ADR-050: lo que impide borrar el archivo sellado antes de tiempo es Object Lock
    en COMPLIANCE (`test_seal_object_lock_real_s3.py`), no la política. La credencial de
    la app SÍ borra en `-sealed` —la eliminación ejecutada termina ahí, con la retención
    vencida— y en `-blobs`; lo que se le niega es debilitar el bloqueo: saltarse la
    retención, tocar la configuración de Object Lock o la política, borrar el bucket."""
    politica = json.loads(POLITICA.read_text(encoding="utf-8"))
    deny = [s for s in politica["Statement"] if s["Effect"] == "Deny"]
    acciones = {a for s in deny for a in s["Action"]}
    assert "s3:BypassGovernanceRetention" in acciones
    assert "s3:DeleteBucket" in acciones
    assert "s3:PutBucketPolicy" in acciones
    assert "s3:PutObjectLockConfiguration" in acciones or "s3:PutBucketObjectLockConfiguration" in acciones
    recursos_deny = " ".join(r for s in deny for r in s["Resource"])
    assert "-sealed" in recursos_deny
    allow = [s for s in politica["Statement"] if s["Effect"] == "Allow"]
    assert allow, "tiene que poder escribir y retener"
    permitidas = {a for s in allow for a in s["Action"]}
    assert {"s3:PutObjectRetention", "s3:PutObjectLegalHold", "s3:DeleteObjectVersion"} <= permitidas
    recursos_allow = " ".join(r for s in allow for r in s["Resource"])
    assert "orpycamcp-*-sealed" in recursos_allow and "orpycamcp-*-blobs" in recursos_allow
    assert "preservation" not in POLITICA.read_text(encoding="utf-8"), "el bucket -preservation ya no existe"


def test_la_descarga_lee_el_disco() -> None:
    """ADR-050: los bytes de trabajo viven en disco; el almacén S3 es la réplica y el sellado."""
    for nombre in ("open_file_stream", "_read_bytes"):
        nombres = _nombres(_metodo(STORAGE_API, nombre))
        assert "blobs" in nombres, nombre
        assert "get_minio" not in nombres, nombre


def test_restore_para_el_proceso_unificado() -> None:
    t = _sin_comentarios(RAIZ / "infra" / "restore.sh")
    i = t.index(" stop \\")
    bloque = t[i : i + 500]
    assert re.search(r"\bapp\b", bloque)
    assert "auth.ops.verify_audit_chains" in t
    assert "auth.ops.registrar_restauracion" in t


def test_la_prueba_semanal_usa_el_app_unificado() -> None:
    t = _sin_comentarios(RAIZ / "infra" / "verify-restore-semanal.sh")
    assert "auth.ops.verify_audit_chains" in t
    assert " app python -m auth.ops.verify_audit_chains" in t.replace("\n", " ")
    assert "@sha256:" in t
