# OrpycaMCP — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
# Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
# Contacto: aurigadl@gmail.com
#
# Software libre: este archivo se distribuye bajo la Licencia Pública General
# Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
# conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
# SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.

"""El nivel caliente: los bytes en disco, direccionados por contenido (ADR-050 §1).

Cada blob vive en ``{DATA_DIR}/{slug}/{aa}/{sha256}``, con ``aa`` los dos primeros
caracteres del hash. PostgreSQL guarda lo demás (nombre, tipo, autor, auditoría)
en ``files``; aquí solo hay bytes. Dos filas con el mismo contenido comparten un
bloque, y por eso un blob solo se borra cuando ninguna fila lo nombra
(:func:`recolectar`).

La interfaz es la del ADR, ``put`` y ``get``, más lo que el borrado necesita. La
escritura es atómica (temporal en el mismo directorio, ``fsync``, ``os.replace``):
un lector ve el blob entero o no lo ve. El slug y el hash se validan antes de
formar la ruta, así que ninguna entrada sale de ``DATA_DIR``.
"""

from __future__ import annotations

import asyncio
import hashlib
import os
import re
import tempfile
import time
from collections.abc import AsyncIterator
from pathlib import Path

import asyncpg
from orpycamcp_common.tenant import slug_valido, tenant_schema

from docuboto.config import storage as settings

_HASH = re.compile(r"[0-9a-f]{64}")
_TROZO = 64 * 1024

#: Un blob más joven que esto no se recolecta aunque nadie lo nombre todavía: la
#: subida escribe el blob ANTES de que la transacción del llamante confirme su fila.
EDAD_MINIMA_S = 3600


def _tabla_files(slug: str) -> str:
    """``files`` del esquema de la entidad, calificada: no depende del ``search_path``
    de la conexión (el barrido usa una del pool, que vuelve con ``public``)."""
    return f'"{tenant_schema(slug)}".files'


class BlobNoEncontrado(FileNotFoundError):
    """El blob que una fila de ``files`` nombra no está en disco."""


def _ruta(sha256: str, slug: str) -> Path:
    if not slug_valido(slug):
        raise ValueError(f"slug inválido: {slug!r}")
    if not _HASH.fullmatch(sha256):
        raise ValueError(f"sha256 inválido: {sha256!r}")
    return Path(settings.data_dir) / slug / sha256[:2] / sha256


def _escribir(ruta: Path, blob: bytes) -> None:
    if ruta.exists():
        # Mismo hash, mismo contenido. Se renueva la fecha para que la recolección
        # no lo tome por huérfano mientras la fila nueva aún no ha confirmado.
        os.utime(ruta)
        return
    ruta.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=ruta.parent, prefix=".tmp-")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(blob)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, ruta)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


async def put(blob: bytes, *, slug: str, media_type: str | None = None) -> str:
    """Guarda ``blob`` y devuelve su sha256. Idempotente.

    ``media_type`` no cambia dónde se guarda (lo decide el contenido); está en la
    firma porque el ADR la fija así y la réplica a la nube (ADR-050, PR 2) lo usa.
    """
    del media_type
    sha256 = hashlib.sha256(blob).hexdigest()
    await asyncio.to_thread(_escribir, _ruta(sha256, slug), blob)
    return sha256


def _leer(ruta: Path) -> bytes:
    try:
        return ruta.read_bytes()
    except FileNotFoundError as exc:
        raise BlobNoEncontrado(str(ruta.name)) from exc


async def get(sha256: str, *, slug: str) -> bytes:
    """Los bytes del blob, enteros. ``BlobNoEncontrado`` si no está."""
    return await asyncio.to_thread(_leer, _ruta(sha256, slug))


async def stream(sha256: str, *, slug: str, trozo: int = _TROZO) -> AsyncIterator[bytes]:
    """Los bytes del blob en trozos, sin cargarlo entero en memoria.

    El fichero se abre al llamar (no al primer trozo), para que un blob ausente
    falle antes de que el llamante empiece a responder.
    """
    ruta = _ruta(sha256, slug)
    try:
        f = await asyncio.to_thread(open, ruta, "rb")
    except FileNotFoundError as exc:
        raise BlobNoEncontrado(ruta.name) from exc

    async def _trozos() -> AsyncIterator[bytes]:
        try:
            while datos := await asyncio.to_thread(f.read, trozo):
                yield datos
        finally:
            f.close()

    return _trozos()


def path(sha256: str, *, slug: str) -> Path:
    """La ruta del blob, validada. Para quien sube o relee el fichero sin cargarlo
    entero en memoria (la réplica a la nube, la verificación de fixity)."""
    return _ruta(sha256, slug)


def _hash_de(ruta: Path, trozo: int) -> str:
    h = hashlib.sha256()
    with ruta.open("rb") as f:
        while datos := f.read(trozo):
            h.update(datos)
    return h.hexdigest()


async def rehash(sha256: str, *, slug: str, trozo: int = _TROZO) -> str:
    """El sha256 de lo que hay en disco ahora, leído por trozos. ``BlobNoEncontrado``
    si no está. Igual a ``sha256`` mientras nadie haya tocado el fichero."""
    ruta = _ruta(sha256, slug)
    try:
        return await asyncio.to_thread(_hash_de, ruta, trozo)
    except FileNotFoundError as exc:
        raise BlobNoEncontrado(ruta.name) from exc


async def exists(sha256: str, *, slug: str) -> bool:
    return await asyncio.to_thread(_ruta(sha256, slug).exists)


def _borrar_si_viejo(ruta: Path, edad_minima_s: float) -> bool:
    try:
        if time.time() - ruta.stat().st_mtime < edad_minima_s:
            return False
        ruta.unlink()
        return True
    except FileNotFoundError:
        return False


async def recolectar(
    conn: asyncpg.Connection,
    sha256: str,
    *,
    slug: str,
    edad_minima_s: float = EDAD_MINIMA_S,
) -> bool:
    """Borra el blob si ninguna fila de ``files`` lo nombra y no es reciente.

    ``conn`` es cualquier conexión: la tabla va calificada con el esquema. Va FUERA de la transacción que borró
    la fila: si el borrado del blob falla o la recolección no llega a correr, el
    blob queda huérfano y el barrido lo toma (:func:`huerfanos`), nunca al revés.
    La edad mínima cierra la carrera con una subida del mismo contenido cuya fila
    aún no ha confirmado (``put`` renueva la fecha del blob existente).
    """
    ruta = _ruta(sha256, slug)
    if await conn.fetchval(f"SELECT 1 FROM {_tabla_files(slug)} WHERE sha256 = $1 LIMIT 1", sha256):
        return False
    return await asyncio.to_thread(_borrar_si_viejo, ruta, edad_minima_s)


def _listar(slug: str) -> list[str]:
    raiz = Path(settings.data_dir) / slug
    if not raiz.is_dir():
        return []
    return [p.name for p in raiz.glob("??/*") if _HASH.fullmatch(p.name)]


async def huerfanos(
    conn: asyncpg.Connection, *, slug: str, edad_minima_s: float = EDAD_MINIMA_S
) -> int:
    """Recolecta todos los blobs de la entidad que ninguna fila nombra. Devuelve cuántos.

    Fase del barrido: recoge lo que dejaron una subida revertida, una purga cuya
    recolección falló o un proceso que murió entre las dos.
    """
    if not slug_valido(slug):
        raise ValueError(f"slug inválido: {slug!r}")
    en_disco = await asyncio.to_thread(_listar, slug)
    if not en_disco:
        return 0
    nombrados = {
        r["sha256"]
        for r in await conn.fetch(
            f"SELECT DISTINCT sha256 FROM {_tabla_files(slug)} WHERE sha256 = ANY($1::text[])",
            en_disco,
        )
    }
    borrados = 0
    for sha256 in en_disco:
        if sha256 not in nombrados and await asyncio.to_thread(
            _borrar_si_viejo, _ruta(sha256, slug), edad_minima_s
        ):
            borrados += 1
    return borrados
