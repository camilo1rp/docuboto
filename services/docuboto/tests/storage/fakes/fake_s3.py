# OrpycaMCP — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
# Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
# Contacto: aurigadl@gmail.com
#
# Software libre: este archivo se distribuye bajo la Licencia Pública General
# Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
# conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
# SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.

"""Un almacén S3 en memoria con versionado y Object Lock, para probar `storage.core.cloud`.

Solo lo que `cloud` usa. Imita lo que importa: cada escritura es una versión nueva,
borrar una versión no toca las demás, y en un bucket con Object Lock una versión con
retención vigente o con legal hold no se borra (``AccessDenied``). La prueba
contra un almacén real está en `tests/storage/integration/test_cloud_real_s3.py`.
"""

from __future__ import annotations

import itertools
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import MagicMock

from miniopy_async import S3Error  # type: ignore[attr-defined]


def _no_existe(code: str = "NoSuchKey") -> S3Error:
    return S3Error(code, "no existe", "r", "rid", "hid", MagicMock())


@dataclass
class _Version:
    version_id: str
    data: bytes
    metadata: dict[str, str]
    last_modified: datetime
    retention: object | None = None
    legal_hold: bool = False


@dataclass
class _Obj:
    object_name: str
    version_id: str
    size: int
    metadata: dict[str, str]
    last_modified: datetime
    is_delete_marker: bool = False


@dataclass
class FakeS3:
    buckets: dict[str, dict[str, list[_Version]]] = field(default_factory=dict)
    versioned: set[str] = field(default_factory=set)
    locked: set[str] = field(default_factory=set)
    puts: int = 0
    _ids: itertools.count = field(default_factory=lambda: itertools.count(1))

    async def bucket_exists(self, bucket: str) -> bool:
        return bucket in self.buckets

    async def make_bucket(self, bucket: str, object_lock: bool = False, **_: object) -> None:
        self.buckets.setdefault(bucket, {})
        if object_lock:
            self.locked.add(bucket)
            self.versioned.add(bucket)

    async def get_object_lock_config(self, bucket: str):
        if bucket not in self.locked:
            raise _no_existe("ObjectLockConfigurationNotFoundError")
        return MagicMock()

    async def set_bucket_versioning(self, bucket: str, _config: object) -> None:
        self.versioned.add(bucket)

    async def fput_object(
        self, bucket: str, key: str, path: str, metadata=None, retention=None, legal_hold=False, **_: object
    ):
        if bucket not in self.buckets:
            raise _no_existe("NoSuchBucket")
        self.puts += 1
        v = _Version(
            f"v{next(self._ids)}",
            Path(path).read_bytes(),
            {f"x-amz-meta-{k}": val for k, val in (metadata or {}).items()},
            datetime.now(tz=UTC),
            retention,
            legal_hold,
        )
        self.buckets[bucket].setdefault(key, []).append(v)
        return MagicMock(version_id=v.version_id)

    def _vigente(self, bucket: str, key: str) -> _Version:
        versiones = self.buckets.get(bucket, {}).get(key)
        if not versiones:
            raise _no_existe()
        return versiones[-1]

    async def stat_object(self, bucket: str, key: str) -> _Obj:
        v = self._vigente(bucket, key)
        return _Obj(key, v.version_id, len(v.data), v.metadata, v.last_modified)

    def list_objects(self, bucket: str, prefix: str = "", include_version: bool = False, **_: object):
        async def _gen():
            if bucket not in self.buckets:
                raise _no_existe("NoSuchBucket")
            for key, versiones in list(self.buckets[bucket].items()):
                if not key.startswith(prefix) or not versiones:
                    continue
                for v in versiones if include_version else versiones[-1:]:
                    yield _Obj(key, v.version_id, len(v.data), v.metadata, v.last_modified)

        return _gen()

    def _version(self, bucket: str, key: str, version_id: str | None) -> _Version:
        for v in self.buckets.get(bucket, {}).get(key, []):
            if version_id is None or v.version_id == version_id:
                return v
        raise _no_existe("NoSuchVersion")

    async def get_object_retention(self, bucket: str, key: str, version_id: str | None = None):
        return self._version(bucket, key, version_id).retention

    async def set_object_retention(self, bucket: str, key: str, config, version_id: str | None = None):
        v = self._version(bucket, key, version_id)
        actual = getattr(v.retention, "retain_until_date", None)
        if actual is not None and config.retain_until_date < actual:
            raise _no_existe("AccessDenied")  # COMPLIANCE no se acorta
        v.retention = config

    async def enable_object_legal_hold(self, bucket: str, key: str, version_id: str | None = None):
        self._version(bucket, key, version_id).legal_hold = True

    async def disable_object_legal_hold(self, bucket: str, key: str, version_id: str | None = None):
        self._version(bucket, key, version_id).legal_hold = False

    async def is_object_legal_hold_enabled(self, bucket: str, key: str, version_id: str | None = None):
        return self._version(bucket, key, version_id).legal_hold

    async def remove_object(self, bucket: str, key: str, version_id: str | None = None) -> None:
        if bucket in self.locked:
            v = self._version(bucket, key, version_id)
            hasta = getattr(v.retention, "retain_until_date", None)
            if v.legal_hold or (hasta is not None and hasta > datetime.now(tz=UTC)):
                raise _no_existe("AccessDenied")
        versiones = self.buckets.get(bucket, {}).get(key, [])
        self.buckets.get(bucket, {})[key] = [v for v in versiones if v.version_id != version_id]
        if not self.buckets[bucket][key]:
            del self.buckets[bucket][key]

    # Para las pruebas
    def current(self, bucket: str, key: str) -> _Version:
        return self.buckets[bucket][key][-1]

    def versions(self, bucket: str, key: str) -> int:
        return len(self.buckets.get(bucket, {}).get(key, []))

    def tamper(self, bucket: str, key: str, **cambios: object) -> None:
        v = self.buckets[bucket][key][-1]
        if "metadata" in cambios:
            v.metadata = cambios["metadata"]  # type: ignore[assignment]
        if "data" in cambios:
            v.data = cambios["data"]  # type: ignore[assignment]
        if "last_modified" in cambios:
            v.last_modified = cambios["last_modified"]  # type: ignore[assignment]
