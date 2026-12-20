# OrpycaMCP — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
# Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
# Contacto: aurigadl@gmail.com
#
# Software libre: este archivo se distribuye bajo la Licencia Pública General
# Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
# conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
# SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.

"""El advisory lock del hold de un expediente (C-5/C7, ADR-043).

Fijar y levantar un hold toman la clave en modo EXCLUSIVO; quien escribe un sello o
un objeto sellado del expediente la toma COMPARTIDA desde que lee «¿hay hold activo?»
hasta que escribe la fila. Sin esto, un hold fijado entre la lectura y la escritura
dejaba un sello sin hold, y uno levantado en esa ventana, uno con hold de más.
Compartida y no exclusiva: varios sellos del mismo expediente no se esperan entre sí.
"""

from __future__ import annotations

import contextlib
import hashlib
from collections.abc import AsyncIterator

import asyncpg


def hold_lock_key(tenant_slug: str, expediente_id: str) -> int:
    """Clave estable (bigint con signo) del lock del hold de ``(tenant, expediente)``.
    SHA-256 y no ``hash()``, que varía por proceso."""
    digest = hashlib.sha256(f"legal_hold:{tenant_slug}:{expediente_id}".encode()).digest()
    return int.from_bytes(digest[:8], "big", signed=True)


@contextlib.asynccontextmanager
async def legal_hold_compartido(
    conn: asyncpg.Connection, tenant_slug: str, expediente_id: str
) -> AsyncIterator[None]:
    """Lock de SESIÓN compartido sobre el hold del expediente (escritores de sellos)."""
    key = hold_lock_key(tenant_slug, expediente_id)
    await conn.fetch("SELECT pg_advisory_lock_shared($1)", key)
    try:
        yield
    finally:
        await conn.fetch("SELECT pg_advisory_unlock_shared($1)", key)


@contextlib.asynccontextmanager
async def legal_hold_exclusivo(
    conn: asyncpg.Connection, tenant_slug: str, expediente_id: str
) -> AsyncIterator[None]:
    """Lock de SESIÓN exclusivo sobre el hold del expediente (fijar, levantar,
    reparar la diferencia entre los sellos y el registro)."""
    key = hold_lock_key(tenant_slug, expediente_id)
    await conn.execute("SELECT pg_advisory_lock($1)", key)
    try:
        yield
    finally:
        await conn.execute("SELECT pg_advisory_unlock($1)", key)
