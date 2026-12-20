# OrpycaMCP — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
# Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
# Contacto: aurigadl@gmail.com
#
# Software libre: este archivo se distribuye bajo la Licencia Pública General
# Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
# conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
# SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.



"""El read-back de la retención está CABLEADO en el sellado (ADR-050).

`test_la_retencion_se_relee.py` prueba `verificar_retencion_aplicada` AISLADA (la pieza).
Con la llamada borrada de `cloud.seal_blob`, el resto de la suite unitaria seguiría en
verde: la batería contra un S3 real (`RUN_S3_SEAL=1`) es la única otra que lo vería.

Aquí el almacén doble ACEPTA la orden y al releer dice que no hay retención (el caso
SeaweedFS), o que no hay hold. `seal_blob` debe abortar, y `SealService.process` dejar
el sello `pending` con el fallo anotado: ni objeto marcado como sellado ni sello
`sealed`."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from storage.core import blobs, cloud
from storage.core.minio_client import RetencionNoVerificadaError
from storage.services.seal_service import SealService
from tests.storage.conftest import TENANT_SLUG

_HASTA = datetime(2031, 1, 1, tzinfo=UTC)


async def _blob(contenido: bytes = b"<indice>firmado</indice>") -> str:
    return await blobs.put(contenido, slug=TENANT_SLUG)


def _almacen(monkeypatch: pytest.MonkeyPatch, *, existente_sha: str | None = None, cumple: bool) -> MagicMock:
    """Un almacén con Object Lock que acepta toda orden. Si `cumple`, al releer devuelve lo
    que se le pidió; si no, ni retención ni hold."""
    minio = MagicMock()
    minio.bucket_exists = AsyncMock(return_value=True)
    minio.get_object_lock_config = AsyncMock(return_value=MagicMock())
    minio.stat_object = AsyncMock(
        return_value=SimpleNamespace(metadata={"X-Amz-Meta-Sha256": existente_sha}, version_id="v0")
        if existente_sha
        else None
    )
    pedido: dict[str, object] = {}

    async def _fput(*_a, **kw):
        pedido["retention"] = kw.get("retention")
        pedido["hold"] = kw.get("legal_hold")
        return SimpleNamespace(version_id="v1")

    async def _set_ret(_b, _k, retention, **_kw):
        pedido["retention"] = retention

    async def _hold_on(*_a, **_kw):
        pedido["hold"] = True

    minio.fput_object = AsyncMock(side_effect=_fput)
    minio.set_object_retention = AsyncMock(side_effect=_set_ret)
    minio.enable_object_legal_hold = AsyncMock(side_effect=_hold_on)

    async def _get_ret(*_a, **_kw):
        if not cumple or pedido.get("retention") is None:
            return None
        r = pedido["retention"]
        return SimpleNamespace(mode=r.mode, retain_until_date=r.retain_until_date)

    async def _get_hold(*_a, **_kw):
        return bool(pedido.get("hold")) if cumple else False

    minio.get_object_retention = AsyncMock(side_effect=_get_ret)
    minio.is_object_legal_hold_enabled = AsyncMock(side_effect=_get_hold)
    monkeypatch.setattr(cloud, "get_minio", lambda: minio)
    return minio


async def _sellar(sha: str, *, retain_until=_HASTA, legal_hold: bool = False) -> str | None:
    return await cloud.seal_blob(
        sha, slug=TENANT_SLUG, retain_until=retain_until, mode="COMPLIANCE", legal_hold=legal_hold
    )


@pytest.mark.asyncio
async def test_control_positivo_un_almacen_que_cumple_sella(monkeypatch) -> None:
    """Sin esto, un `seal_blob` que siempre falla «aprobaría» las pruebas de abajo."""
    sha = await _blob()
    _almacen(monkeypatch, cumple=True)
    assert await _sellar(sha) == "v1"
    assert await _sellar(sha, retain_until=None, legal_hold=True) == "v1"


@pytest.mark.asyncio
async def test_objeto_nuevo_aborta_si_al_releer_no_hay_retencion(monkeypatch) -> None:
    sha = await _blob()
    minio = _almacen(monkeypatch, cumple=False)
    with pytest.raises(RetencionNoVerificadaError):
        await _sellar(sha)
    minio.fput_object.assert_awaited_once()  # lo subió...
    minio.get_object_retention.assert_awaited()  # ...y lo releyó


@pytest.mark.asyncio
async def test_extender_un_objeto_ya_sellado_aborta_si_no_se_aplico(monkeypatch) -> None:
    """El mismo blob en un segundo sello solo extiende la retención: esa orden también se
    relee."""
    sha = await _blob()
    minio = _almacen(monkeypatch, existente_sha=sha, cumple=False)
    with pytest.raises(RetencionNoVerificadaError):
        await _sellar(sha)
    minio.fput_object.assert_not_awaited()
    minio.set_object_retention.assert_awaited_once()


@pytest.mark.asyncio
async def test_retencion_diferida_aborta_si_el_hold_no_quedo_puesto(monkeypatch) -> None:
    """Sin fecha, lo único que protege el objeto es el hold: también se relee."""
    sha = await _blob()
    minio = _almacen(monkeypatch, cumple=False)
    with pytest.raises(RetencionNoVerificadaError):
        await _sellar(sha, retain_until=None, legal_hold=True)
    minio.is_object_legal_hold_enabled.assert_awaited()
    minio.get_object_retention.assert_not_awaited()  # no hay fecha que releer


@pytest.mark.asyncio
async def test_el_sello_queda_pendiente_y_no_marca_el_objeto(monkeypatch) -> None:
    """`process` anota el fallo con backoff y no da por sellado ni el objeto ni el sello."""
    sha = await _blob()
    _almacen(monkeypatch, cumple=False)
    seal_id = uuid.uuid4()
    sello = {
        "id": seal_id,
        "status": "pending",
        "expediente_id": None,
        "retain_until": _HASTA,
        "retention_mode": "COMPLIANCE",
        "legal_hold": False,
        "manifest_file_id": None,
    }
    svc = SealService(AsyncMock(), TENANT_SLUG)
    repo = AsyncMock()
    repo.get.return_value = sello
    repo.objects.return_value = [{"file_id": uuid.uuid4(), "sha256": sha, "sealed_at": None}]
    repo.record_failure.return_value = 1
    svc._repo = repo

    assert await svc.process(seal_id) == "pending"

    repo.mark_object_sealed.assert_not_awaited()
    repo.mark_sealed.assert_not_awaited()
    repo.record_failure.assert_awaited_once()
    assert "RetencionNoVerificadaError" in repo.record_failure.await_args.args[1]
