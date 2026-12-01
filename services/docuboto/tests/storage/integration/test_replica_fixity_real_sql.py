# OrpycaMCP — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
# Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
# Contacto: aurigadl@gmail.com
#
# Software libre: este archivo se distribuye bajo la Licencia Pública General
# Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
# conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
# SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.

"""Réplica de blobs y verificación de fixity (ADR-050) contra Postgres REAL.

Lo que decide está en SQL (qué filas faltan por replicar, cuándo le toca a una
entidad, qué fila nombra qué blob), así que va contra la base de verdad. El disco
es real (`DATA_DIR` en `tmp_path`); el almacén es el S3 en memoria con versionado.
"""

from __future__ import annotations

import json
import os
import time
import uuid
from datetime import UTC, datetime, timedelta

import pytest
import pytest_asyncio
from orpycamcp_common.database import tenant_schema

from docuboto.config import storage as storage_settings
from storage.core import blobs, cloud
from storage.jobs import blob_replica, fixity
from storage.repositories.file_repository import FileRepository
from storage.services.storage_service import StorageService
from tests.storage.fakes.fake_s3 import FakeS3

pytestmark = pytest.mark.integration


@pytest_asyncio.fixture
async def ctx(tenant_ctx, monkeypatch: pytest.MonkeyPatch):
    slug, conn = tenant_ctx
    await conn.execute(f'SET search_path TO "{tenant_schema(slug)}"')
    s3 = FakeS3()
    monkeypatch.setattr(cloud, "get_minio", lambda: s3)
    return slug, conn, s3


async def _archivo(conn, slug: str, contenido: bytes, *, autor: uuid.UUID | None = None) -> uuid.UUID:
    sha = await blobs.put(contenido, slug=slug)
    fid = uuid.uuid4()
    await FileRepository(conn, slug).create(
        file_id=fid,
        filename="anexo.pdf",
        mime_type="application/pdf",
        file_size=len(contenido),
        sha256=sha,
        uploaded_by=autor or uuid.uuid4(),
    )
    return fid


def _bucket(slug: str) -> str:
    return cloud.replica_bucket(slug)


def _envejecer(sha: str, slug: str) -> None:
    viejo = time.time() - blobs.EDAD_MINIMA_S - 60
    os.utime(blobs.path(sha, slug=slug), (viejo, viejo))


async def _pendientes(conn) -> int:
    return await conn.fetchval("SELECT count(*) FROM files WHERE replicated_at IS NULL")


# ── réplica ──────────────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_la_replica_sube_cada_contenido_una_vez_y_marca_todas_sus_filas(ctx) -> None:
    slug, conn, s3 = ctx
    await _archivo(conn, slug, b"el mismo anexo")
    await _archivo(conn, slug, b"el mismo anexo")
    await _archivo(conn, slug, b"otro anexo")

    r = await blob_replica.replicate_tenant(conn, slug, batch_size=50)
    assert r == {"replicated": 2, "missing": 0, "failed": 0}
    assert s3.puts == 2, "dos contenidos distintos, dos subidas"
    assert await _pendientes(conn) == 0
    assert await conn.fetchval("SELECT count(DISTINCT replica_version_id) FROM files") == 2

    assert await blob_replica.replicate_tenant(conn, slug, batch_size=50) == {
        "replicated": 0,
        "missing": 0,
        "failed": 0,
    }


@pytest.mark.asyncio
async def test_una_fila_sin_blob_en_disco_se_cuenta_y_sigue_pendiente(ctx) -> None:
    slug, conn, s3 = ctx
    fid = await _archivo(conn, slug, b"se perdera")
    sha = await conn.fetchval("SELECT sha256 FROM files WHERE id = $1", fid)
    blobs.path(sha, slug=slug).unlink()
    r = await blob_replica.replicate_tenant(conn, slug, batch_size=50)
    assert r["missing"] == 1 and s3.puts == 0
    assert await _pendientes(conn) == 1


@pytest.mark.asyncio
async def test_la_tanda_respeta_el_tamano(ctx) -> None:
    slug, conn, _ = ctx
    for i in range(5):
        await _archivo(conn, slug, f"anexo {i}".encode())
    r = await blob_replica.replicate_tenant(conn, slug, batch_size=2)
    assert r["replicated"] == 2 and await _pendientes(conn) == 3


# ── la eliminación alcanza la réplica ────────────────────────────────────────


@pytest.mark.asyncio
async def test_purgar_el_ultimo_que_nombra_un_blob_borra_tambien_su_replica(
    ctx, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Una eliminación ejecutada no puede dejar el documento en la nube."""
    slug, conn, s3 = ctx
    monkeypatch.setattr(storage_settings, "blob_replica_enabled", True)
    contenido = b"documento a eliminar"
    a = await _archivo(conn, slug, contenido)
    b = await _archivo(conn, slug, contenido)
    sha = await conn.fetchval("SELECT sha256 FROM files WHERE id = $1", a)
    await blob_replica.replicate_tenant(conn, slug, batch_size=50)
    _envejecer(sha, slug)
    desde = datetime.now(tz=UTC) - timedelta(minutes=5)
    svc = StorageService(conn, slug)

    await svc.purge_orphan(a, referencia="t", motivo="t", actor=None, subido_desde=desde)
    assert s3.versions(_bucket(slug), sha) == 1, "otra fila aún nombra el blob"

    await svc.purge_orphan(b, referencia="t", motivo="t", actor=None, subido_desde=desde)
    assert s3.versions(_bucket(slug), sha) == 0


@pytest.mark.asyncio
async def test_con_la_replica_apagada_la_purga_no_toca_la_nube(ctx, monkeypatch) -> None:
    slug, conn, s3 = ctx
    monkeypatch.setattr(storage_settings, "blob_replica_enabled", False)
    fid = await _archivo(conn, slug, b"x")
    sha = await conn.fetchval("SELECT sha256 FROM files WHERE id = $1", fid)
    await blob_replica.replicate_tenant(conn, slug, batch_size=50)
    _envejecer(sha, slug)
    await StorageService(conn, slug).purge_orphan(
        fid, referencia="t", motivo="t", actor=None, subido_desde=datetime.now(tz=UTC) - timedelta(minutes=5)
    )
    assert s3.versions(_bucket(slug), sha) == 1


# ── fixity ───────────────────────────────────────────────────────────────────


async def _asiento(conn, slug: str, run_id: uuid.UUID) -> dict | None:
    fila = await conn.fetchrow(
        "SELECT payload FROM public.audit_log WHERE tenant_slug = $1 "
        "AND action = 'fixity.checked' AND object_ref = $2",
        slug,
        str(run_id),
    )
    if fila is None:
        return None
    p = fila["payload"]
    return json.loads(p) if isinstance(p, str) else p


@pytest.mark.asyncio
async def test_una_pasada_limpia_deja_su_fila_y_su_asiento(ctx) -> None:
    slug, conn, _ = ctx
    await _archivo(conn, slug, b"uno")
    await _archivo(conn, slug, b"dos")
    await blob_replica.replicate_tenant(conn, slug, batch_size=50)

    r = await fixity.check_tenant(conn, slug, replica_enabled=True)
    assert (r["blobs_checked"], r["replicas_checked"]) == (2, 2)
    assert r["blobs_missing"] == r["blobs_corrupt"] == r["replicas_missing"] == 0
    fila = await conn.fetchrow("SELECT * FROM fixity_run WHERE id = $1", r["run_id"])
    assert fila["finished_at"] is not None and fila["blobs_checked"] == 2
    asiento = await _asiento(conn, slug, r["run_id"])
    assert asiento is not None and asiento["replicas_checked"] == 2


@pytest.mark.asyncio
async def test_detecta_un_blob_alterado_y_uno_ausente(ctx) -> None:
    slug, conn, _ = ctx
    alterado = await _archivo(conn, slug, b"original")
    ausente = await _archivo(conn, slug, b"se va")
    sha_alt = await conn.fetchval("SELECT sha256 FROM files WHERE id = $1", alterado)
    sha_aus = await conn.fetchval("SELECT sha256 FROM files WHERE id = $1", ausente)
    blobs.path(sha_alt, slug=slug).write_bytes(b"alterado")
    blobs.path(sha_aus, slug=slug).unlink()

    r = await fixity.check_tenant(conn, slug, replica_enabled=False)
    assert (r["blobs_corrupt"], r["blobs_missing"]) == (1, 1)
    estados = {(p["sha256"], p["where"], p["status"]) for p in r["problems"]}
    assert estados == {(sha_alt, "disk", "corrupt"), (sha_aus, "disk", "missing")}
    guardado = await conn.fetchval("SELECT problems FROM fixity_run WHERE id = $1", r["run_id"])
    assert len(json.loads(guardado) if isinstance(guardado, str) else guardado) == 2


@pytest.mark.asyncio
async def test_una_replica_que_falta_o_no_coincide_se_vuelve_a_encolar_y_se_repone(ctx) -> None:
    slug, conn, s3 = ctx
    falta = await _archivo(conn, slug, b"falta en la nube")
    distinta = await _archivo(conn, slug, b"distinta en la nube")
    await blob_replica.replicate_tenant(conn, slug, batch_size=50)
    sha_f = await conn.fetchval("SELECT sha256 FROM files WHERE id = $1", falta)
    sha_d = await conn.fetchval("SELECT sha256 FROM files WHERE id = $1", distinta)
    await cloud.delete(sha_f, slug=slug)
    s3.tamper(_bucket(slug), sha_d, metadata={"x-amz-meta-sha256": "0" * 64})

    r = await fixity.check_tenant(conn, slug, replica_enabled=True)
    assert (r["replicas_missing"], r["replicas_mismatch"]) == (1, 1)
    assert await _pendientes(conn) == 2, "las dos vuelven a la cola de réplica"

    await blob_replica.replicate_tenant(conn, slug, batch_size=50)
    r2 = await fixity.check_tenant(conn, slug, replica_enabled=True)
    assert r2["replicas_missing"] == r2["replicas_mismatch"] == 0


@pytest.mark.asyncio
async def test_borra_de_la_nube_lo_que_ninguna_fila_nombra_si_es_viejo(ctx) -> None:
    """Lo deja una recolección cuyo borrado remoto falló."""
    slug, conn, s3 = ctx
    viejo = await _archivo(conn, slug, b"huerfano viejo")
    joven = await _archivo(conn, slug, b"huerfano joven")
    vivo = await _archivo(conn, slug, b"sigue nombrado")
    await blob_replica.replicate_tenant(conn, slug, batch_size=50)
    sha = {
        f: await conn.fetchval("SELECT sha256 FROM files WHERE id = $1", f) for f in (viejo, joven, vivo)
    }
    await conn.execute("DELETE FROM files WHERE id = ANY($1::uuid[])", [viejo, joven])
    s3.tamper(_bucket(slug), sha[viejo], last_modified=datetime.now(tz=UTC) - timedelta(days=2))

    r = await fixity.check_tenant(conn, slug, replica_enabled=True)
    assert r["replica_orphans_deleted"] == 1
    assert s3.versions(_bucket(slug), sha[viejo]) == 0
    assert s3.versions(_bucket(slug), sha[joven]) == 1, "edad mínima: puede ser de una subida en curso"
    assert s3.versions(_bucket(slug), sha[vivo]) == 1


@pytest.mark.asyncio
async def test_le_toca_segun_el_plan_y_una_pasada_a_medias_se_repite(ctx) -> None:
    slug, conn, _ = ctx
    assert await fixity.is_due(conn), "sin pasadas, le toca"
    assert await fixity.period_days(conn) == storage_settings.fixity_default_period_days

    await conn.execute("INSERT INTO preservacion_plan (version, periodicidad_fixity_dias) VALUES (1, 2)")
    assert await fixity.period_days(conn) == 2

    await fixity.check_tenant(conn, slug, replica_enabled=False)
    ahora = datetime.now(tz=UTC)
    assert not await fixity.is_due(conn, now=ahora + timedelta(days=1))
    assert await fixity.is_due(conn, now=ahora + timedelta(days=2, minutes=1))

    # Una pasada que murió a medias (sin finished_at) no cuenta.
    await conn.execute("DELETE FROM fixity_run")
    await conn.execute("INSERT INTO fixity_run DEFAULT VALUES")
    assert await fixity.is_due(conn)
