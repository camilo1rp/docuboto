# OrpycaMCP — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
# Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
# Contacto: aurigadl@gmail.com
#
# Software libre: este archivo se distribuye bajo la Licencia Pública General
# Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
# conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
# SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.

"""La réplica en la nube (`storage.core.cloud`, ADR-050), contra un S3 en memoria.

El disco es real (`DATA_DIR` en `tmp_path`, ver el `conftest` del dominio). El
almacén es `tests/storage/fakes/fake_s3.py`; la batería contra uno de verdad está
en `integration/test_cloud_real_s3.py`.
"""

from __future__ import annotations

import pytest

from storage.core import blobs, cloud
from tests.storage.fakes.fake_s3 import FakeS3

SLUG = "demo"
BUCKET = "orpycamcp-demo-blobs"


@pytest.fixture
def s3(monkeypatch: pytest.MonkeyPatch) -> FakeS3:
    fake = FakeS3()
    monkeypatch.setattr(cloud, "get_minio", lambda: fake)
    return fake


@pytest.mark.asyncio
async def test_replicate_crea_el_bucket_versionado_y_sube_con_la_huella(s3: FakeS3) -> None:
    sha = await blobs.put(b"anexo", slug=SLUG)
    version = await cloud.replicate(sha, slug=SLUG)
    assert version is not None
    assert BUCKET in s3.versioned, "la réplica es un bucket VERSIONADO"
    assert (await cloud.check(sha, slug=SLUG, size=5)).status == "ok"


@pytest.mark.asyncio
async def test_replicate_es_idempotente(s3: FakeS3) -> None:
    sha = await blobs.put(b"anexo", slug=SLUG)
    v1 = await cloud.replicate(sha, slug=SLUG)
    v2 = await cloud.replicate(sha, slug=SLUG)
    assert v1 == v2 and s3.puts == 1


@pytest.mark.asyncio
async def test_replicate_vuelve_a_subir_si_la_replica_no_coincide(s3: FakeS3) -> None:
    sha = await blobs.put(b"anexo", slug=SLUG)
    await cloud.replicate(sha, slug=SLUG)
    s3.tamper(BUCKET, sha, metadata={})
    await cloud.replicate(sha, slug=SLUG)
    assert s3.puts == 2
    assert (await cloud.check(sha, slug=SLUG, size=5)).status == "ok"


@pytest.mark.asyncio
async def test_replicate_sin_blob_en_disco_es_blob_no_encontrado(s3: FakeS3) -> None:
    with pytest.raises(blobs.BlobNoEncontrado):
        await cloud.replicate("a" * 64, slug=SLUG)
    assert s3.puts == 0


@pytest.mark.asyncio
async def test_check_distingue_ausente_y_distinto(s3: FakeS3) -> None:
    sha = await blobs.put(b"anexo", slug=SLUG)
    assert (await cloud.check(sha, slug=SLUG, size=5)).status == "missing"
    await cloud.replicate(sha, slug=SLUG)
    assert (await cloud.check(sha, slug=SLUG, size=6)).status == "mismatch"
    s3.tamper(BUCKET, sha, metadata={"x-amz-meta-sha256": "b" * 64})
    r = await cloud.check(sha, slug=SLUG, size=5)
    assert r.status == "mismatch" and "b" * 64 in (r.detail or "")


@pytest.mark.asyncio
async def test_delete_borra_todas_las_versiones(s3: FakeS3) -> None:
    """Un bucket versionado conserva lo borrado como versión anterior: una
    eliminación tiene que borrarlas todas o el documento sigue en la nube."""
    sha = await blobs.put(b"anexo", slug=SLUG)
    await cloud.replicate(sha, slug=SLUG)
    s3.tamper(BUCKET, sha, metadata={})
    await cloud.replicate(sha, slug=SLUG)  # segunda versión
    assert s3.versions(BUCKET, sha) == 2
    assert await cloud.delete(sha, slug=SLUG) == 2
    assert s3.versions(BUCKET, sha) == 0
    assert (await cloud.check(sha, slug=SLUG, size=5)).status == "missing"


@pytest.mark.asyncio
async def test_delete_de_lo_que_no_existe_es_cero(s3: FakeS3) -> None:
    assert await cloud.delete("a" * 64, slug=SLUG) == 0  # ni siquiera hay bucket
    sha = await blobs.put(b"x", slug=SLUG)
    await cloud.replicate(sha, slug=SLUG)
    assert await cloud.delete("b" * 64, slug=SLUG) == 0


@pytest.mark.asyncio
async def test_delete_no_toca_otra_clave_con_el_mismo_prefijo(s3: FakeS3) -> None:
    sha = await blobs.put(b"x", slug=SLUG)
    await cloud.replicate(sha, slug=SLUG)
    otro = sha[:10] + "0" * 54
    s3.buckets[BUCKET][otro] = list(s3.buckets[BUCKET][sha])
    await cloud.delete(sha[:10], slug=SLUG)
    assert s3.versions(BUCKET, sha) == 1 and s3.versions(BUCKET, otro) == 1


@pytest.mark.asyncio
async def test_listed_devuelve_las_claves_vigentes(s3: FakeS3) -> None:
    assert await cloud.listed(SLUG) == {}
    a = await blobs.put(b"a", slug=SLUG)
    b = await blobs.put(b"b", slug=SLUG)
    await cloud.replicate(a, slug=SLUG)
    await cloud.replicate(b, slug=SLUG)
    assert set(await cloud.listed(SLUG)) == {a, b}


def test_el_slug_se_valida_antes_de_nombrar_el_bucket() -> None:
    with pytest.raises(ValueError):
        cloud.replica_bucket("../x")


@pytest.mark.asyncio
async def test_rehash_detecta_bytes_alterados() -> None:
    sha = await blobs.put(b"original", slug=SLUG)
    assert await blobs.rehash(sha, slug=SLUG) == sha
    blobs.path(sha, slug=SLUG).write_bytes(b"alterado")
    assert await blobs.rehash(sha, slug=SLUG) != sha
    blobs.path(sha, slug=SLUG).unlink()
    with pytest.raises(blobs.BlobNoEncontrado):
        await blobs.rehash(sha, slug=SLUG)
