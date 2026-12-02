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
sirve para recuperar de la pérdida del disco, no para probar nada.

El sellado sí prueba: el bucket ``orpycamcp-{slug}-sealed`` tiene Object Lock, y
cada objeto lleva la retención que fija la TRD (:func:`seal_blob`). Misma clave,
el sha256: el documento sellado por dos hechos es un solo objeto.

Un blob que se recolecta del disco se borra también de la réplica, con todas sus
versiones: si no, una eliminación ejecutada dejaría el documento en la nube.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime

from miniopy_async import Minio, S3Error  # type: ignore[attr-defined]
from miniopy_async.commonconfig import ENABLED
from miniopy_async.retention import Retention
from miniopy_async.versioningconfig import VersioningConfig
from orpycamcp_common.tenant import slug_valido

from storage.core import blobs
from storage.core.minio_client import (
    ensure_object_lock_bucket,
    get_minio,
    verificar_legal_hold_aplicado,
    verificar_retencion_aplicada,
)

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


# ── Nivel nube — sellado (ADR-050 §1) ────────────────────────────────────────


def sealed_bucket(slug: str) -> str:
    if not slug_valido(slug):
        raise ValueError(f"slug inválido: {slug!r}")
    return f"orpycamcp-{slug}-sealed"


async def _retencion_actual(minio: Minio, bucket: str, sha256: str, version_id: str | None):
    try:
        return await minio.get_object_retention(bucket, sha256, version_id=version_id)
    except (S3Error, ValueError):
        # RustFS contesta 200 sin <Mode> cuando no hay retención (ValueError en el cliente).
        return None


async def seal_blob(
    sha256: str,
    *,
    slug: str,
    retain_until: datetime | None,
    mode: str,
    legal_hold: bool,
) -> str | None:
    """Pone el blob bajo Object Lock en el bucket ``-sealed`` y devuelve el ``version_id``.

    La clave es el sha256, así que el mismo documento sellado por dos hechos es un
    solo objeto: la retención solo se **extiende** (nunca se acorta) y el hold se pone
    si alguno lo pide. Relee la retención y el hold antes de volver: un almacén que
    acepta la orden y no la aplica levanta ``RetencionNoVerificadaError``.

    ``retain_until=None`` es la retención diferida: solo el hold (``legal_hold`` debe
    venir en ``True``). ``BlobNoEncontrado`` si el blob no está en disco.
    """
    if retain_until is None and not legal_hold:
        raise ValueError("un sello sin fecha de retención exige legal hold")
    ruta = blobs.path(sha256, slug=slug)
    if not ruta.exists():
        raise blobs.BlobNoEncontrado(sha256)
    minio = get_minio()
    bucket = sealed_bucket(slug)
    await ensure_object_lock_bucket(minio, bucket)

    actual = await _stat(minio, bucket, sha256)
    if actual is None or _sha_declarado(actual.metadata) != sha256:
        resultado = await minio.fput_object(
            bucket,
            sha256,
            str(ruta),
            metadata={"sha256": sha256},
            retention=Retention(mode, retain_until) if retain_until else None,
            legal_hold=legal_hold,
        )
        version_id = resultado.version_id
    else:
        version_id = actual.version_id
        if retain_until is not None:
            vigente = await _retencion_actual(minio, bucket, sha256, version_id)
            hasta = getattr(vigente, "retain_until_date", None)
            if hasta is None or hasta < retain_until:
                await minio.set_object_retention(
                    bucket, sha256, Retention(mode, retain_until), version_id=version_id
                )
        if legal_hold:
            await minio.enable_object_legal_hold(bucket, sha256, version_id=version_id)

    if retain_until is not None:
        await verificar_retencion_aplicada(
            minio,
            bucket,
            sha256,
            version_id=version_id,
            modo_esperado=mode,
            hasta_esperado=retain_until,
        )
    if legal_hold:
        await verificar_legal_hold_aplicado(minio, bucket, sha256, version_id=version_id)
    return version_id


async def set_sealed_legal_hold(sha256: str, *, slug: str, on: bool) -> None:
    """Pone o quita el hold de un objeto sellado (retención legal por motivo, ADR-043).
    Quitarlo no toca la retención por fecha."""
    minio = get_minio()
    bucket = sealed_bucket(slug)
    actual = await _stat(minio, bucket, sha256)
    if actual is None:
        return
    if on:
        await minio.enable_object_legal_hold(bucket, sha256, version_id=actual.version_id)
        await verificar_legal_hold_aplicado(minio, bucket, sha256, version_id=actual.version_id)
    else:
        await minio.disable_object_legal_hold(bucket, sha256, version_id=actual.version_id)


async def check_sealed(sha256: str, *, slug: str, size: int) -> ReplicaCheck:
    """Lo mismo que :func:`check`, contra el bucket sellado, y además que haya
    retención o hold: un objeto sellado sin ninguno de los dos no está sellado."""
    minio = get_minio()
    bucket = sealed_bucket(slug)
    actual = await _stat(minio, bucket, sha256)
    if actual is None:
        return ReplicaCheck(sha256, "missing")
    if _sha_declarado(actual.metadata) != sha256 or actual.size != size:
        return ReplicaCheck(sha256, "mismatch", "huella o tamaño distintos")
    retencion = await _retencion_actual(minio, bucket, sha256, actual.version_id)
    if retencion is None:
        try:
            hold = await minio.is_object_legal_hold_enabled(
                bucket, sha256, version_id=actual.version_id
            )
        except S3Error:
            hold = False
        if not hold:
            return ReplicaCheck(sha256, "mismatch", "sin retención ni legal hold")
    return ReplicaCheck(sha256, "ok")


async def delete_sealed(sha256: str, *, slug: str) -> int:
    """Borra el objeto sellado con todas sus versiones. Solo funciona cuando su
    retención venció y no tiene hold: es el paso final de una eliminación
    ejecutada. El almacén rechaza el resto, y ese rechazo se propaga."""
    minio = get_minio()
    bucket = sealed_bucket(slug)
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
