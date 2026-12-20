# OrpycaMCP — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
# Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
# Contacto: aurigadl@gmail.com
#
# Software libre: este archivo se distribuye bajo la Licencia Pública General
# Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
# conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
# SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.

"""Conteo de peticiones de sello con el reintento AGOTADO, para `/metrics` (C18, ADR-041).

Cada acto que se sella (ADR-050) PIDE su sello después de su commit, best-effort, con un
ciclo de reintento que al agotarse deja de reintentarse y queda a la espera de un humano.
Ese estado vive solo aquí (el sellado en sí lo reintenta storage sin tope), por eso la
señal `seal` la expone archive.

`COMBINACIONES` es la lista de admisión: (artefacto, tabla, predicado). Los
`reconcile_agotado` del SELLADO XAdES y `fixity_premis_agotado` no son peticiones de sello
y quedan fuera a propósito. Un guardián (`shared/tests/test_metricas_sello_censo.py`)
recalcula esta lista desde las migraciones de tenant: añadir una petición de sello sin su
métrica hace que caiga.

Todo va CALIFICADO por schema (sin `search_path`) y agregado en SQL, en una sola
consulta `UNION ALL`. Es un conteo sin contenido: no aplica clearance.
"""

from __future__ import annotations

import re
from collections.abc import Sequence

import asyncpg
from orpycamcp_common.metricas import Muestra

#: (artifact, tabla, predicado SQL). Orden estable.
COMBINACIONES: tuple[tuple[str, str, str], ...] = (
    ("expediente_indice", "expediente_indice", "seal_request_agotado IS TRUE"),
    ("acta_transferencia", "transferencia_acta_firma", "seal_request_agotado IS TRUE"),
    ("acto_transferencia", "transferencia_seal_request", "seal_request_agotado IS TRUE"),
    ("acta_eliminacion", "eliminacion_acta_firma", "seal_request_agotado IS TRUE"),
    ("lapidas_eliminacion", "eliminacion_lotes", "tombstones_seal_request_agotado IS TRUE"),
)

_SCHEMA_RE = re.compile(r"tenant_[a-z0-9_]+")


def sql_agotados(schemas: Sequence[str]) -> str:
    """UNION ALL (schema × combinación) agregado por artifact. Sin schemas ⇒ vacío."""
    ramas: list[str] = []
    for schema in schemas:
        if not _SCHEMA_RE.fullmatch(schema):
            raise ValueError(f"schema de tenant inválido: {schema!r}")
        for artifact, tabla, predicado in COMBINACIONES:
            ramas.append(
                f"SELECT '{artifact}' AS artifact, count(*) AS n "
                f'FROM "{schema}".{tabla} WHERE {predicado}'
            )
    union = " UNION ALL ".join(ramas)
    return f"SELECT artifact, sum(n)::bigint AS n FROM ({union}) u GROUP BY artifact"


async def contar_agotados(conn: asyncpg.Connection, schemas: Sequence[str]) -> list[Muestra]:
    """Una muestra por combinación admitida, también con 0 (aquí el 0 es verdad).

    Si una tabla falta en algún schema la excepción sube: el llamador declara la señal
    «no verificada» y no publica ninguna suma parcial.
    """
    conteos: dict[str, int] = {a: 0 for a, _t, _p in COMBINACIONES}
    if schemas:
        for fila in await conn.fetch(sql_agotados(schemas)):
            conteos[fila["artifact"]] = int(fila["n"])
    return [
        Muestra("orpycamcp_seal_request_exhausted", conteos[a], {"artifact": a})
        for a, _t, _p in COMBINACIONES
    ]
