# OrpycaMCP — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
# Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
# Contacto: aurigadl@gmail.com
#
# Software libre: este archivo se distribuye bajo la Licencia Pública General
# Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
# conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
# SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.

"""El manifiesto de un sello (ADR-050 §4): el AIP mínimo.

Un XML por sello que enumera cada artefacto con su huella, tamaño, tipo y papel,
la retención que fijó la TRD y los metadatos que aporta el dueño (serie, número
del expediente, huella del índice). Se firma con el sello institucional (XAdES,
el mismo que el índice electrónico) y queda sellado con los demás objetos.

**XML y no JSON**, que es lo que decía el ADR: el firmante del sistema es XAdES, y
firmar XML reutiliza el sello de la entidad, su asiento y su renovación LTA; un
JSON firmado necesitaría una clave nueva que no es el sello legal de la entidad.

Determinista: el mismo sello da siempre los mismos bytes antes de firmar (orden
fijo de objetos y metadatos). Si una entidad necesita exportar a otro repositorio,
el BagIt se genera en ese momento desde aquí.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from datetime import datetime
from typing import Any
from xml.etree import ElementTree as ET

NAMESPACE = "urn:orpycamcp:seal-manifest:1"
_ORDEN_ROLES = {"index": 0, "acta": 1, "tombstones": 2, "document": 3}


def _iso(valor: datetime | None) -> str:
    return valor.isoformat() if valor is not None else ""


def build(seal: Mapping[str, Any], objects: Iterable[Mapping[str, Any]]) -> str:
    """El XML del manifiesto, sin firmar. ``objects`` excluye el propio manifiesto."""
    ET.register_namespace("", NAMESPACE)
    raiz = ET.Element(f"{{{NAMESPACE}}}SealManifest", {"version": "1"})
    ET.SubElement(
        raiz,
        f"{{{NAMESPACE}}}Seal",
        {
            "id": str(seal["id"]),
            "event": seal["event"],
            "ownerType": seal["owner_type"],
            "ownerId": seal["owner_id"],
            "createdAt": _iso(seal["created_at"]),
        },
    )
    ET.SubElement(
        raiz,
        f"{{{NAMESPACE}}}Retention",
        {
            "mode": seal["retention_mode"],
            "retainUntil": _iso(seal["retain_until"]),
            "deferredReason": seal["deferred_reason"] or "",
            "legalHold": "true" if seal["legal_hold"] else "false",
        },
    )
    metadatos = ET.SubElement(raiz, f"{{{NAMESPACE}}}Metadata")
    for clave, valor in sorted((seal["metadata"] or {}).items()):
        ET.SubElement(metadatos, f"{{{NAMESPACE}}}Item", {"key": str(clave)}).text = str(valor)
    lista = ET.SubElement(raiz, f"{{{NAMESPACE}}}Objects")
    for o in sorted(
        (o for o in objects if o["role"] != "manifest"),
        key=lambda o: (_ORDEN_ROLES.get(o["role"], 9), o["name"], str(o["file_id"])),
    ):
        ET.SubElement(
            lista,
            f"{{{NAMESPACE}}}Object",
            {
                "role": o["role"],
                "fileId": str(o["file_id"]),
                "name": o["name"],
                "mimeType": o["mime_type"] or "",
                "size": str(o["size"]),
                "sha256": o["sha256"],
            },
        )
    return ET.tostring(raiz, encoding="unicode", xml_declaration=False)
