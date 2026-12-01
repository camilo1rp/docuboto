# OrpycaMCP — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
# Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
# Contacto: aurigadl@gmail.com
#
# Software libre: este archivo se distribuye bajo la Licencia Pública General
# Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
# conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
# SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.

"""Un almacén S3 en memoria con versionado, para probar `storage.core.cloud`.

Solo lo que `cloud` usa. Imita lo que importa de un bucket versionado: cada
escritura es una versión nueva y borrar una versión no toca las demás. La prueba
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
    puts: int = 0
    _ids: itertools.count = field(default_factory=lambda: itertools.count(1))

    async def bucket_exists(self, bucket: str) -> bool:
        return bucket in self.buckets

    async def make_bucket(self, bucket: str, **_: object) -> None:
        self.buckets.setdefault(bucket, {})

    async def set_bucket_versioning(self, bucket: str, _config: object) -> None:
        self.versioned.add(bucket)

    async def fput_object(self, bucket: str, key: str, path: str, metadata=None, **_: object):
        if bucket not in self.buckets:
            raise _no_existe("NoSuchBucket")
        self.puts += 1
        v = _Version(
            f"v{next(self._ids)}",
            Path(path).read_bytes(),
            {f"x-amz-meta-{k}": val for k, val in (metadata or {}).items()},
            datetime.now(tz=UTC),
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

    async def remove_object(self, bucket: str, key: str, version_id: str | None = None) -> None:
        versiones = self.buckets.get(bucket, {}).get(key, [])
        self.buckets.get(bucket, {})[key] = [v for v in versiones if v.version_id != version_id]
        if not self.buckets[bucket][key]:
            del self.buckets[bucket][key]

    # Para las pruebas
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
