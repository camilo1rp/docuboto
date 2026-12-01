# OrpycaMCP — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
# Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
# Contacto: aurigadl@gmail.com
#
# Software libre: este archivo se distribuye bajo la Licencia Pública General
# Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
# conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
# SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.

"""El nivel nube: la réplica de cada blob en el almacén de la entidad (ADR-050 §1).

Cada blob del disco (:mod:`storage.core.blobs`) se copia, de forma asíncrona, al
bucket versionado ``orpycamcp-{slug}-blobs`` del almacén de objetos, con el sha256
como clave y también como metadato (``x-amz-meta-sha256``). La réplica es mutable:
sirve para recuperar de la pérdida del disco, no para probar nada. Probar es del
sellado (ADR-050, PR 2b).

Un blob que se recolecta del disco se borra también de la réplica, con todas sus
versiones: si no, una eliminación ejecutada dejaría el documento en la nube.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime

from miniopy_async import Minio, S3Error  # type: ignore[attr-defined]
from miniopy_async.commonconfig import ENABLED
from miniopy_async.versioningconfig import VersioningConfig
from orpycamcp_common.tenant import slug_valido

from storage.core import blobs
from storage.core.minio_client import get_minio

logger = logging.getLogger(__name__)

_META_SHA256 = "x-amz-meta-sha256"
_NO_EXISTE = {"NoSuchKey", "NoSuchVersion", "NoSuchBucket", "NoSuchObject"}


def replica_bucket(slug: str) -> str:
    if not slug_valido(slug):
        raise ValueError(f"slug inválido: {slug!r}")
    return f"orpycamcp-{slug}-blobs"


async def _ensure_bucket(minio: Minio, bucket: str) -> None:
    """Crea el bucket con versionado si no existe. Idempotente."""
    if await minio.bucket_exists(bucket):
        return
    try:
        await minio.make_bucket(bucket)
    except S3Error as exc:
        if exc.code not in ("BucketAlreadyOwnedByYou", "BucketAlreadyExists"):
            raise
    await minio.set_bucket_versioning(bucket, VersioningConfig(ENABLED))
    logger.info("Bucket de réplica creado con versionado: %s", bucket)


def _sha_declarado(metadata) -> str | None:
    if not metadata:
        return None
    for clave, valor in metadata.items():
        if clave.lower() == _META_SHA256:
            return valor
    return None


@dataclass(frozen=True)
class ReplicaCheck:
    """Lo que dice el almacén de un blob: ``ok``, ``missing`` o ``mismatch``."""

    sha256: str
    status: str
    detail: str | None = None


async def _stat(minio: Minio, bucket: str, sha256: str):
    try:
        return await minio.stat_object(bucket, sha256)
    except S3Error as exc:
        if exc.code in _NO_EXISTE:
            return None
        raise


async def replicate(sha256: str, *, slug: str) -> str | None:
    """Copia el blob a la réplica y devuelve el ``version_id``. Idempotente: si ya
    está con la misma huella y el mismo tamaño, no lo vuelve a subir.

    ``BlobNoEncontrado`` si el blob no está en disco.
    """
    ruta = blobs.path(sha256, slug=slug)
    if not ruta.exists():
        raise blobs.BlobNoEncontrado(sha256)
    minio = get_minio()
    bucket = replica_bucket(slug)
    await _ensure_bucket(minio, bucket)
    actual = await _stat(minio, bucket, sha256)
    if (
        actual is not None
        and _sha_declarado(actual.metadata) == sha256
        and actual.size == ruta.stat().st_size
    ):
        return actual.version_id
    resultado = await minio.fput_object(bucket, sha256, str(ruta), metadata={"sha256": sha256})
    return resultado.version_id


async def check(sha256: str, *, slug: str, size: int) -> ReplicaCheck:
    """Comprueba que la réplica existe y declara la huella y el tamaño esperados.

    No descarga el objeto: la durabilidad de los bytes es del proveedor; lo que se
    comprueba aquí es que el almacén tiene ESTE blob y no otro.
    """
    actual = await _stat(get_minio(), replica_bucket(slug), sha256)
    if actual is None:
        return ReplicaCheck(sha256, "missing")
    declarado = _sha_declarado(actual.metadata)
    if declarado != sha256:
        return ReplicaCheck(sha256, "mismatch", f"sha256 declarado {declarado!r}")
    if actual.size != size:
        return ReplicaCheck(sha256, "mismatch", f"tamaño {actual.size} ≠ {size}")
    return ReplicaCheck(sha256, "ok")


async def delete(sha256: str, *, slug: str) -> int:
    """Borra el blob de la réplica, con todas sus versiones. Devuelve cuántas borró.

    Un bucket versionado conserva las versiones anteriores tras un borrado simple;
    por eso se borran una a una. Un bucket o blob que no existe es 0, no un error.
    """
    minio = get_minio()
    bucket = replica_bucket(slug)
    borradas = 0
    try:
        async for obj in minio.list_objects(bucket, prefix=sha256, include_version=True):
            if obj.object_name != sha256:
                continue
            await minio.remove_object(bucket, sha256, version_id=obj.version_id)
            borradas += 1
    except S3Error as exc:
        if exc.code in _NO_EXISTE:
            return borradas
        raise
    return borradas


async def listed(slug: str) -> dict[str, datetime | None]:
    """Las claves de la réplica (versión vigente) con su fecha. Para el barrido de
    huérfanos de la verificación de fixity."""
    minio = get_minio()
    bucket = replica_bucket(slug)
    claves: dict[str, datetime | None] = {}
    try:
        async for obj in minio.list_objects(bucket, recursive=True):
            claves[obj.object_name] = obj.last_modified
    except S3Error as exc:
        if exc.code in _NO_EXISTE:
            return {}
        raise
    return claves
