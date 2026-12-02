# OrpycaMCP — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
# Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
# Contacto: aurigadl@gmail.com
#
# Software libre: este archivo se distribuye bajo la Licencia Pública General
# Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
# conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
# SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.

"""El sellado (ADR-050 §1 y §4) contra Postgres REAL.

Disco real (`DATA_DIR` en `tmp_path`), S3 en memoria con Object Lock
(`fakes/fake_s3.py`) y un firmante de mentira que guarda el manifiesto como un
archivo de verdad: así el manifiesto se sella igual que los demás objetos.
"""

from __future__ import annotations

import os
import time
import uuid
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from xml.etree import ElementTree as ET

import asyncpg
import pytest
import pytest_asyncio
from orpycamcp_common.database import tenant_schema

from docuboto.config import storage as storage_settings
from storage.core import blobs, cloud
from storage.jobs import fixity
from storage.repositories.file_repository import FileRepository
from storage.repositories.seal_repository import SealArtifact, SealRepository
from storage.services import seal_manifest
from storage.services.seal_service import SealRequestError, SealService
from storage.services.storage_service import StorageService, WormLockActiveError
from tests.storage.fakes.fake_s3 import FakeS3

pytestmark = pytest.mark.integration

EXP = str(uuid.uuid4())


@pytest_asyncio.fixture
async def ctx(tenant_ctx, monkeypatch: pytest.MonkeyPatch):
    slug, conn = tenant_ctx
    await conn.execute(f'SET search_path TO "{tenant_schema(slug)}"')
    s3 = FakeS3()
    monkeypatch.setattr(cloud, "get_minio", lambda: s3)
    monkeypatch.setattr(storage_settings, "preservation_retention_mode", "COMPLIANCE")
    monkeypatch.setattr(storage_settings, "preservation_enabled", True)
    firmados: list[str] = []

    async def firmar(*, tenant_slug, payload_xml, objeto_id, indice_id, version, objeto_tipo):
        assert objeto_tipo == "seal_manifest"
        firmados.append(payload_xml)
        fid = await _archivo(conn, slug, payload_xml.encode(), nombre="seal-manifest.xml")
        return SimpleNamespace(
            signed=SimpleNamespace(firma_id=uuid.uuid4(), firmado_file_id=fid), seal_absent=False
        )

    from signature import api as signature_api

    monkeypatch.setattr(signature_api, "sign_as_system", firmar)
    return SimpleNamespace(slug=slug, conn=conn, s3=s3, firmados=firmados)


async def _archivo(conn, slug: str, contenido: bytes, *, nombre: str = "anexo.pdf") -> uuid.UUID:
    sha = await blobs.put(contenido, slug=slug)
    fid = uuid.uuid4()
    await FileRepository(conn, slug).create(
        file_id=fid,
        filename=nombre,
        mime_type="application/pdf",
        file_size=len(contenido),
        sha256=sha,
        uploaded_by=uuid.uuid4(),
    )
    return fid


def _en(anios: int = 5) -> datetime:
    return datetime.now(tz=UTC).replace(microsecond=0) + timedelta(days=365 * anios)


async def _pedir(c, artefactos, *, owner_id: str = EXP, retain_until=None, diferida=None):
    return await SealService(c.conn, c.slug).request(
        event="expediente_closed",
        owner_type="expediente",
        owner_id=owner_id,
        artifacts=artefactos,
        retain_until=retain_until if diferida else (retain_until or _en()),
        deferred_reason=diferida,
        metadata={"serie": "100.2", "expediente": "EXP-1"},
        requested_by="tester",
    )


async def _sha(conn, fid) -> str:
    return await conn.fetchval("SELECT sha256 FROM files WHERE id = $1", fid)


# ── petición y sellado ───────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_pedir_registra_pendiente_sin_tocar_la_nube_y_es_idempotente(ctx) -> None:
    indice = await _archivo(ctx.conn, ctx.slug, b"<indice/>", nombre="indice.xml")
    doc = await _archivo(ctx.conn, ctx.slug, b"anexo")
    arts = [SealArtifact(indice, "index"), SealArtifact(doc, "document")]
    out = await _pedir(ctx, arts)
    assert (out.status, out.created) == ("pending", True)
    assert ctx.s3.puts == 0, "pedir el sello no depende de la nube"
    assert len(await SealRepository(ctx.conn).objects(out.seal_id)) == 2

    otra = await _pedir(ctx, arts)
    assert (otra.seal_id, otra.created) == (out.seal_id, False)
    assert (
        await ctx.conn.fetchval(
            "SELECT count(*) FROM public.audit_log WHERE action = 'seal.requested' AND object_ref = $1",
            str(out.seal_id),
        )
        == 1
    )


@pytest.mark.asyncio
async def test_procesar_sella_objetos_y_manifiesto_firmado(ctx) -> None:
    indice = await _archivo(ctx.conn, ctx.slug, b"<indice/>", nombre="indice.xml")
    doc = await _archivo(ctx.conn, ctx.slug, b"anexo")
    hasta = _en()
    out = await _pedir(ctx, [SealArtifact(indice, "index"), SealArtifact(doc, "document")], retain_until=hasta)

    assert await SealService(ctx.conn, ctx.slug).process(out.seal_id) == "sealed"

    sello = await SealRepository(ctx.conn).get(out.seal_id)
    assert sello["status"] == "sealed" and sello["manifest_file_id"] is not None
    objetos = await SealRepository(ctx.conn).objects(out.seal_id)
    assert {o["role"] for o in objetos} == {"index", "document", "manifest"}
    assert all(o["sealed_at"] is not None for o in objetos)
    bucket = cloud.sealed_bucket(ctx.slug)
    assert bucket in ctx.s3.locked, "el bucket sellado tiene Object Lock"
    for o in objetos:
        v = ctx.s3.current(bucket, o["sha256"])
        assert v.retention.mode == "COMPLIANCE" and v.retention.retain_until_date == hasta

    # El manifiesto enumera los objetos con su huella y lleva la retención y los metadatos.
    raiz = ET.fromstring(ctx.firmados[0])
    ns = {"m": seal_manifest.NAMESPACE}
    shas = {e.get("sha256") for e in raiz.findall("m:Objects/m:Object", ns)}
    assert shas == {await _sha(ctx.conn, indice), await _sha(ctx.conn, doc)}
    assert raiz.find("m:Retention", ns).get("retainUntil") == hasta.isoformat()
    assert {e.get("key") for e in raiz.findall("m:Metadata/m:Item", ns)} == {"serie", "expediente"}
    assert (
        await ctx.conn.fetchval(
            "SELECT count(*) FROM public.audit_log WHERE action = 'seal.sealed' AND object_ref = $1",
            str(out.seal_id),
        )
        == 1
    )


@pytest.mark.asyncio
async def test_si_la_nube_falla_queda_pendiente_con_backoff_y_luego_sella(ctx, monkeypatch) -> None:
    doc = await _archivo(ctx.conn, ctx.slug, b"anexo")
    out = await _pedir(ctx, [SealArtifact(doc, "document")])
    original = ctx.s3.fput_object

    async def caida(*a, **k):
        raise ConnectionError("nube caída")

    monkeypatch.setattr(ctx.s3, "fput_object", caida)
    assert await SealService(ctx.conn, ctx.slug).process(out.seal_id) == "pending"
    sello = await SealRepository(ctx.conn).get(out.seal_id)
    assert sello["attempts"] == 1 and "nube caída" in sello["last_error"]
    assert sello["next_attempt_at"] > datetime.now(tz=UTC)
    assert await SealRepository(ctx.conn).claim_due(10) == [], "respeta el backoff"

    monkeypatch.setattr(ctx.s3, "fput_object", original)
    await ctx.conn.execute("UPDATE seal SET next_attempt_at = now() WHERE id = $1", out.seal_id)
    assert await SealRepository(ctx.conn).claim_due(10) == [out.seal_id]
    assert await SealService(ctx.conn, ctx.slug).process(out.seal_id) == "sealed"


@pytest.mark.asyncio
async def test_sin_sello_institucional_queda_pendiente(ctx, monkeypatch) -> None:
    doc = await _archivo(ctx.conn, ctx.slug, b"anexo")
    out = await _pedir(ctx, [SealArtifact(doc, "document")])
    from signature import api as signature_api

    async def sin_sello(**_):
        return SimpleNamespace(signed=None, seal_absent=True)

    monkeypatch.setattr(signature_api, "sign_as_system", sin_sello)
    assert await SealService(ctx.conn, ctx.slug).process(out.seal_id) == "pending"
    sello = await SealRepository(ctx.conn).get(out.seal_id)
    assert "sin sello institucional" in sello["last_error"]
    objetos = await SealRepository(ctx.conn).objects(out.seal_id)
    assert all(o["sealed_at"] is not None for o in objetos), "lo ya sellado no se repite"


@pytest.mark.asyncio
async def test_el_mismo_documento_en_dos_sellos_solo_extiende_la_retencion(ctx) -> None:
    doc = await _archivo(ctx.conn, ctx.slug, b"compartido")
    sha = await _sha(ctx.conn, doc)
    corto, largo = _en(3), _en(8)
    a = await _pedir(ctx, [SealArtifact(doc, "document")], owner_id=str(uuid.uuid4()), retain_until=largo)
    await SealService(ctx.conn, ctx.slug).process(a.seal_id)
    b = await _pedir(ctx, [SealArtifact(doc, "document")], owner_id=str(uuid.uuid4()), retain_until=corto)
    await SealService(ctx.conn, ctx.slug).process(b.seal_id)
    v = ctx.s3.current(cloud.sealed_bucket(ctx.slug), sha)
    assert v.retention.retain_until_date == largo, "un segundo sello más corto no acorta"


@pytest.mark.asyncio
async def test_la_peticion_valida_archivos_y_retencion(ctx) -> None:
    doc = await _archivo(ctx.conn, ctx.slug, b"x")
    with pytest.raises(SealRequestError):
        await _pedir(ctx, [SealArtifact(uuid.uuid4(), "document")])
    with pytest.raises(SealRequestError):
        await _pedir(ctx, [SealArtifact(doc, "document"), SealArtifact(doc, "index")])
    with pytest.raises(SealRequestError):
        await _pedir(ctx, [])


@pytest.mark.asyncio
async def test_un_sello_no_se_borra(ctx) -> None:
    doc = await _archivo(ctx.conn, ctx.slug, b"x")
    out = await _pedir(ctx, [SealArtifact(doc, "document")])
    with pytest.raises(asyncpg.RaiseError):
        await ctx.conn.execute("DELETE FROM seal_object WHERE seal_id = $1", out.seal_id)
    with pytest.raises(asyncpg.RaiseError):
        await ctx.conn.execute("DELETE FROM seal WHERE id = $1", out.seal_id)


# ── retención diferida, holds y renovación ───────────────────────────────────


@pytest.mark.asyncio
async def test_diferida_sella_con_hold_y_la_valoracion_fija_la_fecha(ctx) -> None:
    doc = await _archivo(ctx.conn, ctx.slug, b"fondo acumulado")
    sha = await _sha(ctx.conn, doc)
    out = await _pedir(ctx, [SealArtifact(doc, "document")], diferida="valoracion_pendiente")
    await SealService(ctx.conn, ctx.slug).process(out.seal_id)
    v = ctx.s3.current(cloud.sealed_bucket(ctx.slug), sha)
    assert v.legal_hold and v.retention is None, "nada irreversible hasta la valoración"

    hasta = _en(10)
    assert await SealService(ctx.conn, ctx.slug).resolve_deferred(EXP, hasta) == 1
    sello = await SealRepository(ctx.conn).get(out.seal_id)
    assert sello["retain_until"] == hasta and sello["deferred_reason"] is None
    assert v.retention.retain_until_date == hasta


@pytest.mark.asyncio
async def test_un_hold_activo_se_hereda_y_se_libera_sin_soltar_un_blob_ajeno(ctx) -> None:
    doc = await _archivo(ctx.conn, ctx.slug, b"en litigio")
    sha = await _sha(ctx.conn, doc)
    otro_exp = str(uuid.uuid4())
    await ctx.conn.execute(
        "INSERT INTO preservacion_legal_hold (expediente_id, motivo_tipo, fundamento, acta_ref, fijado_por) "
        "VALUES ($1, 'judicial', 'oficio 123', 'ACTA-1', $2)",
        EXP,
        uuid.uuid4(),
    )
    a = await _pedir(ctx, [SealArtifact(doc, "document")])
    assert (await SealRepository(ctx.conn).get(a.seal_id))["legal_hold"], "nace con el hold del expediente"
    await SealService(ctx.conn, ctx.slug).process(a.seal_id)
    assert ctx.s3.current(cloud.sealed_bucket(ctx.slug), sha).legal_hold

    # Otro expediente sin hold, con el MISMO blob y un sello que (por error) quedó con hold.
    b = await _pedir(ctx, [SealArtifact(doc, "document")], owner_id=otro_exp)
    await SealService(ctx.conn, ctx.slug).process(b.seal_id)
    await ctx.conn.execute("UPDATE seal SET legal_hold = true WHERE id = $1", b.seal_id)
    assert await SealService(ctx.conn, ctx.slug).sync_legal_hold(otro_exp, actor=None) == 1
    assert not (await SealRepository(ctx.conn).get(b.seal_id))["legal_hold"]
    assert ctx.s3.current(cloud.sealed_bucket(ctx.slug), sha).legal_hold, (
        "el blob sigue con hold: lo contiene un sello de un expediente en litigio"
    )


@pytest.mark.asyncio
async def test_renovar_extiende_y_nunca_acorta(ctx) -> None:
    doc = await _archivo(ctx.conn, ctx.slug, b"conservacion total")
    sha = await _sha(ctx.conn, doc)
    hasta = _en(5)
    out = await _pedir(ctx, [SealArtifact(doc, "document")], retain_until=hasta)
    svc = SealService(ctx.conn, ctx.slug)
    await svc.process(out.seal_id)
    assert not await svc.renew(out.seal_id, _en(4))
    nueva = _en(9)
    assert await svc.renew(out.seal_id, nueva)
    assert ctx.s3.current(cloud.sealed_bucket(ctx.slug), sha).retention.retain_until_date == nueva
    assert (await SealRepository(ctx.conn).get(out.seal_id))["renewed_at"] is not None


# ── purga y fixity ───────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_la_disposicion_espera_al_sello_y_luego_borra_la_copia_sellada(ctx) -> None:
    doc = await _archivo(ctx.conn, ctx.slug, b"a eliminar al vencer")
    sha = await _sha(ctx.conn, doc)
    out = await _pedir(ctx, [SealArtifact(doc, "document")])
    svc = StorageService(ctx.conn, ctx.slug)

    with pytest.raises(WormLockActiveError):
        await svc.purge_for_disposition(doc, EXP, "trd")  # pendiente
    await SealService(ctx.conn, ctx.slug).process(out.seal_id)
    with pytest.raises(WormLockActiveError):
        await svc.purge_for_disposition(doc, EXP, "trd")  # retención vigente

    # Venció la retención (en la base y en el almacén).
    pasado = datetime.now(tz=UTC) - timedelta(days=1)
    await ctx.conn.execute("UPDATE seal SET retain_until = $2 WHERE id = $1", out.seal_id, pasado)
    bucket = cloud.sealed_bucket(ctx.slug)
    ctx.s3.current(bucket, sha).retention = SimpleNamespace(mode="COMPLIANCE", retain_until_date=pasado)
    viejo = time.time() - blobs.EDAD_MINIMA_S - 60
    os.utime(blobs.path(sha, slug=ctx.slug), (viejo, viejo))

    assert await svc.purge_for_disposition(doc, EXP, "trd")
    assert ctx.s3.versions(bucket, sha) == 0, "vencida la retención, la eliminación alcanza la copia sellada"


@pytest.mark.asyncio
async def test_un_archivo_sellado_nunca_es_huerfano(ctx) -> None:
    doc = await _archivo(ctx.conn, ctx.slug, b"sellado")
    await _pedir(ctx, [SealArtifact(doc, "document")])
    r = await StorageService(ctx.conn, ctx.slug).purge_orphan(
        doc,
        referencia="imp",
        motivo="t",
        actor=None,
        subido_desde=datetime.now(tz=UTC) - timedelta(minutes=5),
    )
    assert r.resultado == "protegido_worm" and "seal_object" in (r.detalle or "")


@pytest.mark.asyncio
async def test_fixity_devuelve_a_pendiente_un_sello_cuyo_objeto_falta(ctx) -> None:
    doc = await _archivo(ctx.conn, ctx.slug, b"vigilado")
    sha = await _sha(ctx.conn, doc)
    out = await _pedir(ctx, [SealArtifact(doc, "document")])
    await SealService(ctx.conn, ctx.slug).process(out.seal_id)

    r = await fixity.check_tenant(ctx.conn, ctx.slug, replica_enabled=False, sealed_enabled=True)
    assert r["sealed_checked"] == 2 and r["sealed_missing"] == 0  # documento + manifiesto

    del ctx.s3.buckets[cloud.sealed_bucket(ctx.slug)][sha]
    r = await fixity.check_tenant(ctx.conn, ctx.slug, replica_enabled=False, sealed_enabled=True)
    assert r["sealed_missing"] == 1
    assert (await SealRepository(ctx.conn).get(out.seal_id))["status"] == "pending"
    assert await SealService(ctx.conn, ctx.slug).process(out.seal_id) == "sealed"
    assert ctx.s3.versions(cloud.sealed_bucket(ctx.slug), sha) == 1
