# OrpycaMCP — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
# Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
# Contacto: aurigadl@gmail.com
#
# Software libre: este archivo se distribuye bajo la Licencia Pública General
# Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
# conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
# SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.

"""El nivel caliente en disco (`storage.core.blobs`, ADR-050), contra un `DATA_DIR` real.

El `conftest` del dominio apunta `DATA_DIR` a `tmp_path` y envuelve `get`/`stream`
con un puente hacia el doble del almacén; aquí se prueban las funciones REALES,
así que se usan las originales (`BLOBS_REALES`).
"""

from __future__ import annotations

import hashlib
import os
import time
from pathlib import Path

import pytest

from storage.core import blobs
from tests.storage.conftest import BLOBS_REALES

SLUG = "demo"
DATOS = b"contenido del anexo" * 1000
SHA = hashlib.sha256(DATOS).hexdigest()


@pytest.fixture
def reales(monkeypatch: pytest.MonkeyPatch, _disco: Path):
    """`get` y `stream` sin el puente del conftest: solo el disco."""
    get, stream = BLOBS_REALES
    monkeypatch.setattr(blobs, "get", get)
    monkeypatch.setattr(blobs, "stream", stream)
    return _disco


class _Conn:
    """Lo mínimo de asyncpg: qué huellas nombra la tabla `files`."""

    def __init__(self, nombradas: set[str] = frozenset()) -> None:  # type: ignore[assignment]
        self.nombradas = set(nombradas)

    async def fetchval(self, _sql: str, sha256: str):
        return 1 if sha256 in self.nombradas else None

    async def fetch(self, _sql: str, lista: list[str]):
        return [{"sha256": s} for s in lista if s in self.nombradas]


def _ruta(raiz: Path, sha: str = SHA) -> Path:
    return raiz / SLUG / sha[:2] / sha


def _envejecer(ruta: Path, segundos: float = 2 * blobs.EDAD_MINIMA_S) -> None:
    antes = time.time() - segundos
    os.utime(ruta, (antes, antes))


async def test_put_escribe_direccionado_por_contenido_sin_temporales(reales: Path) -> None:
    assert await blobs.put(DATOS, slug=SLUG, media_type="application/pdf") == SHA
    ruta = _ruta(reales)
    assert ruta.read_bytes() == DATOS
    assert [p.name for p in ruta.parent.iterdir()] == [SHA], "no queda ningún .tmp-"


async def test_volver_a_subir_no_reescribe_y_renueva_la_fecha(reales: Path) -> None:
    await blobs.put(DATOS, slug=SLUG)
    ruta = _ruta(reales)
    _envejecer(ruta)
    viejo = ruta.stat().st_mtime
    inode = ruta.stat().st_ino

    assert await blobs.put(DATOS, slug=SLUG) == SHA
    assert ruta.stat().st_ino == inode, "el mismo fichero, no uno nuevo"
    assert ruta.stat().st_mtime > viejo, "la recolección no debe tomarlo por huérfano"


@pytest.mark.parametrize("slug", ["../fuera", "Demo", "demo/../x", "", "a" * 200])
async def test_un_slug_invalido_no_forma_ruta(reales: Path, slug: str) -> None:
    with pytest.raises(ValueError):
        await blobs.put(DATOS, slug=slug)
    with pytest.raises(ValueError):
        await blobs.get(SHA, slug=slug)


@pytest.mark.parametrize("huella", ["../../etc/passwd", SHA.upper(), SHA[:-1], SHA + "0", ""])
async def test_una_huella_invalida_no_forma_ruta(reales: Path, huella: str) -> None:
    with pytest.raises(ValueError):
        await blobs.get(huella, slug=SLUG)
    with pytest.raises(ValueError):
        await blobs.stream(huella, slug=SLUG)


async def test_get_devuelve_los_bytes_y_el_ausente_es_blob_no_encontrado(reales: Path) -> None:
    await blobs.put(DATOS, slug=SLUG)
    assert await blobs.get(SHA, slug=SLUG) == DATOS
    with pytest.raises(blobs.BlobNoEncontrado):
        await blobs.get("0" * 64, slug=SLUG)


async def test_stream_entrega_por_trozos(reales: Path) -> None:
    await blobs.put(DATOS, slug=SLUG)
    trozos = [t async for t in await blobs.stream(SHA, slug=SLUG, trozo=4096)]
    assert len(trozos) > 1
    assert all(len(t) <= 4096 for t in trozos)
    assert b"".join(trozos) == DATOS


async def test_stream_de_un_ausente_falla_al_abrir_no_a_mitad(reales: Path) -> None:
    with pytest.raises(blobs.BlobNoEncontrado):
        await blobs.stream("0" * 64, slug=SLUG)


async def test_recolectar_no_borra_lo_que_una_fila_nombra(reales: Path) -> None:
    await blobs.put(DATOS, slug=SLUG)
    _envejecer(_ruta(reales))
    assert await blobs.recolectar(_Conn({SHA}), SHA, slug=SLUG) is False
    assert _ruta(reales).exists()


async def test_recolectar_no_borra_un_blob_reciente_sin_fila(reales: Path) -> None:
    """La subida escribe el blob antes de que confirme su fila: la edad lo protege."""
    await blobs.put(DATOS, slug=SLUG)
    assert await blobs.recolectar(_Conn(), SHA, slug=SLUG) is False
    assert _ruta(reales).exists()


async def test_recolectar_borra_el_viejo_que_nadie_nombra(reales: Path) -> None:
    await blobs.put(DATOS, slug=SLUG)
    _envejecer(_ruta(reales))
    assert await blobs.recolectar(_Conn(), SHA, slug=SLUG) is True
    assert not _ruta(reales).exists()
    # Idempotente: lo ya borrado no es un error.
    assert await blobs.recolectar(_Conn(), SHA, slug=SLUG) is False


async def test_recolectar_con_edad_cero_borra_al_momento(reales: Path) -> None:
    await blobs.put(DATOS, slug=SLUG)
    assert await blobs.recolectar(_Conn(), SHA, slug=SLUG, edad_minima_s=0) is True


async def test_huerfanos_cuenta_solo_lo_viejo_y_sin_fila(reales: Path) -> None:
    nombrado = b"nombrado"
    viejo = b"huerfano viejo"
    nuevo = b"huerfano reciente"
    for datos in (nombrado, viejo, nuevo):
        await blobs.put(datos, slug=SLUG)
    sha = {d: hashlib.sha256(d).hexdigest() for d in (nombrado, viejo, nuevo)}
    _envejecer(_ruta(reales, sha[nombrado]))
    _envejecer(_ruta(reales, sha[viejo]))

    assert await blobs.huerfanos(_Conn({sha[nombrado]}), slug=SLUG) == 1
    assert _ruta(reales, sha[nombrado]).exists()
    assert not _ruta(reales, sha[viejo]).exists()
    assert _ruta(reales, sha[nuevo]).exists()


async def test_huerfanos_de_una_entidad_sin_directorio_es_cero(reales: Path) -> None:
    assert await blobs.huerfanos(_Conn(), slug="otra") == 0


async def test_huerfanos_rechaza_un_slug_invalido(reales: Path) -> None:
    with pytest.raises(ValueError):
        await blobs.huerfanos(_Conn(), slug="../x")
