# OrpycaMCP — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
# Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
# Contacto: aurigadl@gmail.com
#
# Software libre: este archivo se distribuye bajo la Licencia Pública General
# Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
# conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
# SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.

"""Retenciones legales por motivo (AREA-08-07, C-5/C7) contra Postgres REAL: el orden del acto, su
atomicidad, el lock y lo que el registro hace en los sellos (ADR-050) se prueban donde de verdad hay
transacciones.

Disco real (`DATA_DIR` en `tmp_path`), S3 en memoria con Object Lock (`fakes/fake_s3.py`) y un
firmante de mentira para el manifiesto, igual que `test_seal_real_sql.py`.
"""

from __future__ import annotations

import asyncio
import uuid
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import asyncpg
import pytest
import pytest_asyncio
from orpycamcp_common.database import tenant_schema

from docuboto.config import storage as storage_settings
from storage.core import blobs, cloud
from storage.core.hold_lock import hold_lock_key
from storage.repositories.file_repository import FileRepository
from storage.repositories.legal_hold_repository import LegalHoldRepository
from storage.repositories.seal_repository import SealArtifact, SealRepository
from storage.schemas.preservacion import HoldFijarRequest, HoldLevantarRequest
from storage.services import legal_hold_service as lhs
from storage.services.legal_hold_service import LegalHoldService
from storage.services.seal_service import SealService
from tests.storage.fakes.fake_s3 import FakeS3
from tests.storage.integration.conftest import _require_dsn

pytestmark = pytest.mark.integration


@pytest_asyncio.fixture
async def ctx(tenant_ctx, monkeypatch: pytest.MonkeyPatch):
    slug, conn = tenant_ctx
    await conn.execute(f'SET search_path TO "{tenant_schema(slug)}"')
    s3 = FakeS3()
    monkeypatch.setattr(cloud, "get_minio", lambda: s3)
    monkeypatch.setattr(storage_settings, "preservation_retention_mode", "COMPLIANCE")
    monkeypatch.setattr(storage_settings, "preservation_enabled", True)

    async def firmar(*, tenant_slug, payload_xml, objeto_id, indice_id, version, objeto_tipo):
        fid = await _archivo(conn, slug, payload_xml.encode())
        return SimpleNamespace(
            signed=SimpleNamespace(firma_id=uuid.uuid4(), firmado_file_id=fid), seal_absent=False
        )

    from signature import api as signature_api

    monkeypatch.setattr(signature_api, "sign_as_system", firmar)
    return SimpleNamespace(slug=slug, conn=conn, s3=s3)


async def _archivo(conn, slug: str, contenido: bytes) -> uuid.UUID:
    sha = await blobs.put(contenido, slug=slug)
    fid = uuid.uuid4()
    await FileRepository(conn, slug).create(
        file_id=fid,
        filename="indice.xml",
        mime_type="application/xml",
        file_size=len(contenido),
        sha256=sha,
        uploaded_by=uuid.uuid4(),
    )
    return fid


async def _sello(c, exp: str, *, procesar: bool = True, diferida: str | None = None) -> uuid.UUID:
    """El sello del contenido del expediente, sellado (o solo pedido)."""
    doc = await _archivo(c.conn, c.slug, f"<indice>{uuid.uuid4()}</indice>".encode())
    out = await SealService(c.conn, c.slug).request(
        event="expediente_closed",
        owner_type="expediente",
        owner_id=exp,
        artifacts=[SealArtifact(doc, "index")],
        retain_until=None if diferida else datetime.now(tz=UTC) + timedelta(days=365 * 5),
        deferred_reason=diferida,
        metadata={},
        requested_by="tester",
    )
    if procesar:
        assert await SealService(c.conn, c.slug).process(out.seal_id) == "sealed"
    return out.seal_id


async def _hold_del_sello(c, seal_id: uuid.UUID) -> bool:
    return (await SealRepository(c.conn).get(seal_id))["legal_hold"]


async def _hold_en_s3(c, seal_id: uuid.UUID) -> bool:
    bucket = cloud.sealed_bucket(c.slug)
    shas = {o["sha256"] for o in await SealRepository(c.conn).objects(seal_id)}
    return all(c.s3.current(bucket, sha).legal_hold for sha in shas)


async def _acciones(conn: asyncpg.Connection, slug: str, ref: str) -> list[str]:
    rows = await conn.fetch(
        "SELECT action FROM public.audit_log WHERE tenant_slug = $1 AND object_ref = $2 "
        "ORDER BY id",
        slug,
        ref,
    )
    return [r["action"] for r in rows]


async def _locks_de_sesion(conn: asyncpg.Connection) -> int:
    return await conn.fetchval(
        "SELECT count(*) FROM pg_locks WHERE locktype = 'advisory' AND pid = pg_backend_pid()"
    )


def _fijar(exp: str, motivo: str = "judicial") -> HoldFijarRequest:
    return HoldFijarRequest(
        expediente_id=exp,
        motivo_tipo=motivo,  # type: ignore[arg-type]
        fundamento="Orden del juzgado 12 por proceso en curso",
        acta_ref="ACTA-1",
    )


def _levantar(motivo: str) -> HoldLevantarRequest:
    return HoldLevantarRequest(
        motivo_tipo_esperado=motivo,  # type: ignore[arg-type]
        fundamento="Se levanta por orden del juzgado 12",
        acta_ref="ACTA-L-1",
    )


@pytest.mark.asyncio
async def test_fijar_sobre_un_expediente_sin_sellos_deja_hold_y_asiento(ctx) -> None:
    exp = str(uuid.uuid4())

    res = await LegalHoldService(ctx.conn, ctx.slug).fijar(
        _fijar(exp), actor=str(uuid.uuid4()), actor_id=uuid.uuid4()
    )

    assert res.creado and res.objetos_afectados == 0
    assert await _acciones(ctx.conn, ctx.slug, exp) == ["preservacion.legal_hold_fijado"]
    # El gate de purga ve el hold aunque no exista NINGÚN sello (H2).
    assert await LegalHoldRepository(ctx.conn, ctx.slug).activo_del_expediente(exp) is not None
    # Y un sello que nazca después lo hereda.
    seal_id = await _sello(ctx, exp)
    assert await _hold_del_sello(ctx, seal_id) and await _hold_en_s3(ctx, seal_id)


@pytest.mark.asyncio
async def test_fijar_y_levantar_el_ultimo_hold_lo_pone_y_lo_quita_en_los_sellos(ctx) -> None:
    exp = str(uuid.uuid4())
    seal_id = await _sello(ctx, exp)
    assert not await _hold_en_s3(ctx, seal_id)
    svc = LegalHoldService(ctx.conn, ctx.slug)
    uid = uuid.uuid4()

    hold = await svc.fijar(_fijar(exp), actor=str(uid), actor_id=uid)
    assert hold.objetos_afectados == 1
    assert await _hold_del_sello(ctx, seal_id) and await _hold_en_s3(ctx, seal_id)

    res = await svc.levantar(hold.hold_id, _levantar("judicial"), actor=str(uid), actor_id=uid)

    assert (res.objetos_liberados_s3, res.holds_restantes) == (1, 0)
    assert not await _hold_del_sello(ctx, seal_id) and not await _hold_en_s3(ctx, seal_id)
    assert await _acciones(ctx.conn, ctx.slug, exp) == [
        "preservacion.legal_hold_fijado",
        "preservacion.legal_hold_levantado",
    ]
    acciones_sello = await _acciones(ctx.conn, ctx.slug, str(seal_id))
    assert acciones_sello[-2:] == ["seal.legal_hold_set", "seal.legal_hold_released"]
    assert await _locks_de_sesion(ctx.conn) == 0


@pytest.mark.asyncio
async def test_levantar_valoracion_con_un_judicial_vivo_no_libera_los_sellos(ctx) -> None:
    """H1 contra el SQL real: tras levantar la valoración sigue el hold judicial, y ningún sello
    (ni el diferido ni el de fecha) suelta el hold."""
    exp = str(uuid.uuid4())
    svc = LegalHoldService(ctx.conn, ctx.slug)
    uid = uuid.uuid4()
    valoracion = await svc.fijar(_fijar(exp, "valoracion_pendiente"), actor=None, actor_id=None)
    await svc.fijar(_fijar(exp, "judicial"), actor=str(uid), actor_id=uid)
    con_fecha = await _sello(ctx, exp)
    diferido = await SealService(ctx.conn, ctx.slug).request(
        event="transfer_received",
        owner_type="transferencia",
        owner_id=str(uuid.uuid4()),
        artifacts=[SealArtifact(await _archivo(ctx.conn, ctx.slug, b"<acta/>"), "acta")],
        retain_until=None,
        deferred_reason="valoracion_pendiente",
        metadata={},
        requested_by="tester",
        expediente_id=exp,
    )

    res = await svc.levantar(
        valoracion.hold_id, _levantar("valoracion_pendiente"), actor=None, actor_id=None
    )

    assert (res.objetos_liberados_s3, res.holds_restantes) == (0, 1)
    assert await _hold_del_sello(ctx, con_fecha) and await _hold_en_s3(ctx, con_fecha)
    assert await _hold_del_sello(ctx, diferido.seal_id)


@pytest.mark.asyncio
async def test_levantar_el_judicial_no_suelta_un_sello_diferido(ctx) -> None:
    """La retención diferida es un hold por sí misma: sin ningún hold en el registro, el sello
    diferido lo conserva hasta que la valoración fije la fecha."""
    exp = str(uuid.uuid4())
    diferido = await _sello(ctx, exp, diferida="valoracion_pendiente")
    svc = LegalHoldService(ctx.conn, ctx.slug)
    uid = uuid.uuid4()
    hold = await svc.fijar(_fijar(exp), actor=str(uid), actor_id=uid)
    assert hold.objetos_afectados == 0, "ya tenía hold por ser diferido"

    res = await svc.levantar(hold.hold_id, _levantar("judicial"), actor=str(uid), actor_id=uid)

    assert res.objetos_liberados_s3 == 0
    assert await _hold_del_sello(ctx, diferido) and await _hold_en_s3(ctx, diferido)


@pytest.mark.asyncio
async def test_si_falla_la_nube_al_levantar_el_acto_queda_y_el_sello_espera_la_reparacion(
    ctx, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Best-effort: el registro y su asiento ya están comprometidos; el sello conserva el hold
    (exceso seguro) hasta que `seal-pending` repare la diferencia. El lock se suelta."""
    exp = str(uuid.uuid4())
    seal_id = await _sello(ctx, exp)
    svc = LegalHoldService(ctx.conn, ctx.slug)
    uid = uuid.uuid4()
    hold = await svc.fijar(_fijar(exp), actor=str(uid), actor_id=uid)

    async def caida(*_a, **_k):
        raise ConnectionError("s3 caido")

    original = ctx.s3.disable_object_legal_hold
    monkeypatch.setattr(ctx.s3, "disable_object_legal_hold", caida)
    res = await svc.levantar(hold.hold_id, _levantar("judicial"), actor=str(uid), actor_id=uid)

    assert res.objetos_liberados_s3 == 0 and res.holds_restantes == 0
    assert await LegalHoldRepository(ctx.conn, ctx.slug).activo_del_expediente(exp) is None
    assert (await _acciones(ctx.conn, ctx.slug, exp))[-1] == "preservacion.legal_hold_levantado"
    assert await _hold_del_sello(ctx, seal_id) and await _hold_en_s3(ctx, seal_id)
    assert await _locks_de_sesion(ctx.conn) == 0

    # La reparación: con la nube de vuelta, sincronizar suelta el hold.
    monkeypatch.setattr(ctx.s3, "disable_object_legal_hold", original)
    assert await SealService(ctx.conn, ctx.slug).sync_legal_hold(exp, actor=None) == 1
    assert not await _hold_en_s3(ctx, seal_id)


@pytest.mark.asyncio
async def test_si_falla_el_asiento_el_hold_no_se_levanta_ni_se_toca_el_sello(
    ctx, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Atomicidad registro+asiento: si el asiento falla, NADA se levanta (misma tx) y no se llega
    a sincronizar los sellos."""
    exp = str(uuid.uuid4())
    seal_id = await _sello(ctx, exp)
    svc = LegalHoldService(ctx.conn, ctx.slug)
    uid = uuid.uuid4()
    hold = await svc.fijar(_fijar(exp), actor=str(uid), actor_id=uid)

    real_append = lhs.audit.append

    async def _falla_el_asiento(c, **kw):
        if kw["action"] == "preservacion.legal_hold_levantado":
            raise RuntimeError("audit caido")
        return await real_append(c, **kw)

    monkeypatch.setattr(lhs.audit, "append", _falla_el_asiento)

    with pytest.raises(RuntimeError, match="audit caido"):
        await svc.levantar(hold.hold_id, _levantar("judicial"), actor=str(uid), actor_id=uid)

    assert await LegalHoldRepository(ctx.conn, ctx.slug).activo_del_expediente(exp) is not None
    assert await _hold_del_sello(ctx, seal_id) and await _hold_en_s3(ctx, seal_id)
    assert await _locks_de_sesion(ctx.conn) == 0


@pytest.mark.asyncio
async def test_fijar_espera_al_escritor_de_sellos_que_tiene_el_lock_compartido(ctx) -> None:
    """Quien escribe un sello toma el lock del hold COMPARTIDO; fijar lo toma EXCLUSIVO y espera:
    no hay ventana entre «¿hay hold activo?» y escribir el sello."""
    exp = str(uuid.uuid4())
    otra = await asyncpg.connect(dsn=_require_dsn())
    try:
        clave = hold_lock_key(ctx.slug, exp)
        await otra.execute("SELECT pg_advisory_lock_shared($1)", clave)
        uid = uuid.uuid4()
        tarea = asyncio.create_task(
            LegalHoldService(ctx.conn, ctx.slug).fijar(_fijar(exp), actor=str(uid), actor_id=uid)
        )
        await asyncio.sleep(0.5)
        assert not tarea.done(), "fijar no esperó al lock compartido"
        await otra.execute("SELECT pg_advisory_unlock_shared($1)", clave)
        res = await asyncio.wait_for(tarea, timeout=10)
        assert res.creado
    finally:
        await otra.close()


# ── lo que la base impone aunque el código se equivoque ─────────────────────────────────


@pytest.mark.asyncio
async def test_la_base_rechaza_un_sello_diferido_sin_hold(ctx) -> None:
    """`seal_deferred_hold_check`: un sello sin retención y sin hold sería borrable."""
    with pytest.raises(asyncpg.CheckViolationError):
        await ctx.conn.execute(
            "INSERT INTO seal (event, owner_type, owner_id, expediente_id, deferred_reason, "
            "retention_mode, legal_hold) VALUES ('expediente_closed', 'expediente', $1, $1, "
            "'valoracion_pendiente', 'COMPLIANCE', false)",
            str(uuid.uuid4()),
        )


@pytest.mark.asyncio
async def test_el_registro_de_holds_es_append_only_salvo_levantar_una_vez(ctx) -> None:
    exp = str(uuid.uuid4())
    svc = LegalHoldService(ctx.conn, ctx.slug)
    uid = uuid.uuid4()
    hold = await svc.fijar(_fijar(exp), actor=str(uid), actor_id=uid)
    await ctx.conn.execute(f'SET search_path = "{tenant_schema(ctx.slug)}"')

    with pytest.raises(asyncpg.RaiseError):  # reescribir el fundamento
        await ctx.conn.execute(
            "UPDATE preservacion_legal_hold SET fundamento = 'otro fundamento largo' WHERE id = $1",
            hold.hold_id,
        )
    with pytest.raises(asyncpg.RaiseError):  # borrar
        await ctx.conn.execute("DELETE FROM preservacion_legal_hold WHERE id = $1", hold.hold_id)

    await svc.levantar(hold.hold_id, _levantar("judicial"), actor=str(uid), actor_id=uid)
    with pytest.raises(asyncpg.RaiseError):  # re-levantar / mutar lo ya levantado
        await ctx.conn.execute(
            "UPDATE preservacion_legal_hold SET levantado_at = now() WHERE id = $1", hold.hold_id
        )


@pytest.mark.asyncio
async def test_solo_puede_haber_un_hold_de_valoracion_activo_por_expediente(ctx) -> None:
    exp = str(uuid.uuid4())
    insertar = (
        "INSERT INTO preservacion_legal_hold (expediente_id, motivo_tipo, fundamento, acta_ref) "
        "VALUES ($1, 'valoracion_pendiente', 'fondo acumulado vencido', 'TVD S v1')"
    )
    await ctx.conn.execute(insertar, exp)
    with pytest.raises(asyncpg.UniqueViolationError):
        await ctx.conn.execute(insertar, exp)
