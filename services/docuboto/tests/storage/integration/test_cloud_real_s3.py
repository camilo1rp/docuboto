# OrpycaMCP — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
# Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
# Contacto: aurigadl@gmail.com
#
# Software libre: este archivo se distribuye bajo la Licencia Pública General
# Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
# conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
# SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.

"""La réplica de blobs (`storage.core.cloud`, ADR-050) contra un almacén S3 REAL.

Lo que el doble en memoria no puede probar: que el almacén acepta el versionado,
guarda el metadato de la huella y lo devuelve al releer, y que borrar versión a
versión deja el bucket sin rastro del blob. Mismo gate y misma allowlist de host
que la batería WORM (`test_worm_object_lock_real_s3.py`): corre en el job
`storage-worm-real` con `RUN_S3_WORM=1`.
"""

from __future__ import annotations

import os
import uuid

import pytest
from miniopy_async import Minio  # type: ignore[attr-defined]

from storage.core import blobs, cloud
from tests.storage.integration.test_worm_object_lock_real_s3 import _endpoint, gate  # noqa: F401

pytestmark = pytest.mark.asyncio


@pytest.fixture
async def s3(gate, monkeypatch: pytest.MonkeyPatch):  # noqa: F811
    c = Minio(
        _endpoint(),
        access_key=os.environ.get("MINIO_ACCESS_KEY", "orpycamcp"),
        secret_key=os.environ.get("MINIO_SECRET_KEY", "orpycamcp_dev"),
        secure=os.environ.get("MINIO_SECURE", "false").lower() == "true",
        region=os.environ.get("MINIO_REGION") or None,
    )
    monkeypatch.setattr(cloud, "get_minio", lambda: c)
    slug = f"itest{uuid.uuid4().hex[:8]}"
    yield c, slug
    bucket = cloud.replica_bucket(slug)
    if await c.bucket_exists(bucket):
        async for obj in c.list_objects(bucket, recursive=True, include_version=True):
            await c.remove_object(bucket, obj.object_name, version_id=obj.version_id)
        await c.remove_bucket(bucket)


async def test_replica_en_bucket_versionado_con_la_huella_como_metadato(s3) -> None:
    c, slug = s3
    sha = await blobs.put(b"anexo real", slug=slug)
    version = await cloud.replicate(sha, slug=slug)
    assert version, "un bucket versionado devuelve version_id"
    cfg = await c.get_bucket_versioning(cloud.replica_bucket(slug))
    assert cfg.status == "Enabled"
    assert (await cloud.check(sha, slug=slug, size=len(b"anexo real"))).status == "ok"
    assert await cloud.replicate(sha, slug=slug) == version, "idempotente: no crea otra versión"


async def test_delete_borra_todas_las_versiones_en_un_almacen_real(s3) -> None:
    c, slug = s3
    sha = await blobs.put(b"a eliminar", slug=slug)
    await cloud.replicate(sha, slug=slug)
    # Una segunda versión del mismo objeto, como la que dejaría una re-réplica.
    await c.fput_object(cloud.replica_bucket(slug), sha, str(blobs.path(sha, slug=slug)))
    versiones = [
        o async for o in c.list_objects(cloud.replica_bucket(slug), prefix=sha, include_version=True)
    ]
    assert len(versiones) == 2

    assert await cloud.delete(sha, slug=slug) == 2
    quedan = [
        o async for o in c.list_objects(cloud.replica_bucket(slug), prefix=sha, include_version=True)
    ]
    assert quedan == [], "ni versiones ni marcas de borrado: el documento ya no está en la nube"
    assert (await cloud.check(sha, slug=slug, size=10)).status == "missing"


async def test_listed_ve_lo_replicado(s3) -> None:
    _, slug = s3
    a = await blobs.put(b"a", slug=slug)
    b = await blobs.put(b"b", slug=slug)
    await cloud.replicate(a, slug=slug)
    await cloud.replicate(b, slug=slug)
    assert set(await cloud.listed(slug)) == {a, b}
