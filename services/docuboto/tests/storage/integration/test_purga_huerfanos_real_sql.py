# OrpycaMCP — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
# Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
# Contacto: aurigadl@gmail.com
#
# Software libre: este archivo se distribuye bajo la Licencia Pública General
# Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
# conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
# SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.


"""Borrado seguro de binarios huérfanos de una importación fallida (AREA-09-14).

Postgres REAL: la seguridad del borrado es una comprobación de referencias dentro
de la transacción, y un doble la decidiría él mismo. storage deduplica por SHA-256:
el `file_id` que devolvió la subida de una importación puede ser un objeto que
sostiene anexos de OTROS radicados, y borrarlo dejaría esos anexos apuntando a
nada. Los bytes van al disco de verdad (`DATA_DIR` en `tmp_path`, ADR-050): la
fila se borra dentro de la transacción y el blob se recolecta después, solo si ya
ninguna fila nombra el mismo contenido.
"""

from __future__ import annotations

import asyncio
import hashlib
import os
import time
import uuid
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, patch

import asyncpg
import pytest
import pytest_asyncio
from orpycamcp_common.database import tenant_schema

from storage.core import blobs
from storage.repositories.file_repository import FileRepository
from storage.services.storage_service import StorageService
from tests.storage.integration.conftest import _require_dsn

pytestmark = pytest.mark.integration


async def _archivo(
    conn,
    slug: str,
    *,
    hace: timedelta = timedelta(0),
    contenido: bytes | None = None,
    uploaded_by: uuid.UUID | None = None,
) -> uuid.UUID:
    """Escribe el blob y su fila de `files`; `hace` envejece la fila (objeto preexistente)."""
    contenido = contenido if contenido is not None else uuid.uuid4().bytes
    sha256 = await blobs.put(contenido, slug=slug)
    fid = uuid.uuid4()
    await FileRepository(conn, slug).create(
        file_id=fid,
        filename="anexo.pdf",
        mime_type="application/pdf",
        file_size=len(contenido),
        sha256=sha256,
        uploaded_by=uploaded_by,
    )
    if hace:
        await conn.execute(
            "UPDATE files SET uploaded_at = uploaded_at - $2::interval WHERE id = $1",
            fid,
            hace,
        )
    return fid


async def _sha(conn, fid) -> str:
    return await conn.fetchval("SELECT sha256 FROM files WHERE id = $1", fid)


def _envejecer_blob(sha256: str, slug: str) -> None:
    """La recolección respeta `blobs.EDAD_MINIMA_S`; la prueba simula que pasó."""
    viejo = time.time() - blobs.EDAD_MINIMA_S - 60
    os.utime(blobs._ruta(sha256, slug), (viejo, viejo))


def _blob_existe(sha256: str, slug: str) -> bool:
    return blobs._ruta(sha256, slug).exists()


async def _purgar(conn, slug, fid, *, desde=None):
    desde = desde or (datetime.now(tz=UTC) - timedelta(minutes=5))
    return await StorageService(conn, slug).purge_orphan(
        fid, referencia="imp-1", motivo="importación revertida", actor=None, subido_desde=desde
    )


async def _existe(conn, fid) -> bool:
    return bool(await conn.fetchval("SELECT 1 FROM files WHERE id = $1", fid))


async def _asientos(conn, slug, fid) -> int:
    return await conn.fetchval(
        "SELECT count(*) FROM public.audit_log WHERE tenant_slug = $1 "
        "AND action = 'file.purgado_huerfano' AND object_ref = $2",
        slug,
        str(fid),
    )


@pytest_asyncio.fixture
async def ctx(tenant_ctx):
    slug, conn = tenant_ctx
    await conn.execute(f'SET search_path TO "{tenant_schema(slug)}"')
    return slug, conn


@pytest.mark.asyncio
async def test_sin_referencias_se_purga_fila_asiento_y_blob(ctx) -> None:
    slug, conn = ctx
    fid = await _archivo(conn, slug)
    sha = await _sha(conn, fid)
    _envejecer_blob(sha, slug)
    r = await _purgar(conn, slug, fid)
    assert r.resultado == "purgado"
    assert not await _existe(conn, fid)
    assert await _asientos(conn, slug, fid) == 1
    assert not _blob_existe(sha, slug)


@pytest.mark.asyncio
async def test_un_blob_reciente_sobrevive_a_la_purga_y_lo_recoge_el_barrido(ctx) -> None:
    """Un blob recién escrito puede ser el de una subida idéntica cuya fila aún no
    confirma: la purga no lo toca; el barrido lo recoge cuando ya es viejo."""
    slug, conn = ctx
    fid = await _archivo(conn, slug)
    sha = await _sha(conn, fid)
    assert (await _purgar(conn, slug, fid)).resultado == "purgado"
    assert _blob_existe(sha, slug)
    _envejecer_blob(sha, slug)
    assert await blobs.huerfanos(conn, slug=slug) == 1
    assert not _blob_existe(sha, slug)


@pytest.mark.asyncio
async def test_el_barrido_funciona_con_una_conexion_en_public(ctx) -> None:
    """El barrido recibe una conexión del pool con `search_path = public`: la consulta
    de `blobs` tiene que nombrar el esquema de la entidad, o falla con «files no
    existe» en cada pasada (visto en la pila de desarrollo)."""
    slug, conn = ctx
    fid = await _archivo(conn, slug)
    huerfano = await blobs.put(b"blob sin fila", slug=slug)
    _envejecer_blob(huerfano, slug)
    await conn.execute("SET search_path = public")
    try:
        assert await blobs.huerfanos(conn, slug=slug) == 1
        assert not _blob_existe(huerfano, slug)
        assert await blobs.recolectar(conn, await _sha_en(conn, slug, fid), slug=slug) is False
    finally:
        await conn.execute(f'SET search_path TO "{tenant_schema(slug)}"')


async def _sha_en(conn, slug, fid) -> str:
    return await conn.fetchval(
        f'SELECT sha256 FROM "{tenant_schema(slug)}".files WHERE id = $1', fid
    )


@pytest.mark.asyncio
async def test_dos_filas_con_el_mismo_contenido_comparten_el_blob_hasta_la_ultima(ctx) -> None:
    """ADR-050: el blob es del contenido, no de la fila. Purgar una de dos filas que
    lo nombran deja el blob; purgar la última lo recolecta."""
    slug, conn = ctx
    contenido = b"el mismo anexo, subido por dos funcionarios"
    a = await _archivo(conn, slug, contenido=contenido, uploaded_by=uuid.uuid4())
    b = await _archivo(conn, slug, contenido=contenido, uploaded_by=uuid.uuid4())
    sha = await _sha(conn, a)
    assert sha == await _sha(conn, b)
    _envejecer_blob(sha, slug)

    assert (await _purgar(conn, slug, a)).resultado == "purgado"
    assert _blob_existe(sha, slug), "la otra fila aún nombra el blob"
    assert await blobs.get(sha, slug=slug) == contenido

    assert (await _purgar(conn, slug, b)).resultado == "purgado"
    assert not _blob_existe(sha, slug)


@pytest.mark.asyncio
async def test_un_anexo_de_cualquier_radicado_lo_conserva(ctx) -> None:
    """La deduplicación hace que el archivo de una importación fallida sea el MISMO
    de un anexo de un radicado ajeno: borrarlo lo dejaría colgando."""
    slug, conn = ctx
    fid = await _archivo(conn, slug)
    sha = await _sha(conn, fid)
    _envejecer_blob(sha, slug)
    radicado_id = await conn.fetchval(
        "INSERT INTO radicados (tracking_number, doc_type, year, sequence, subject, tenant_code) "
        "VALUES ($1, 'E', 2026, 1, 'itest', 'ITEST') RETURNING id",
        f"2026-ITEST-E-{uuid.uuid4().hex[:8]}",
    )
    await conn.execute(
        "INSERT INTO anexos (radicado_id, file_id, filename) VALUES ($1, $2, 'x')", radicado_id, fid
    )
    r = await _purgar(conn, slug, fid)
    assert r.resultado == "referenciado"
    assert "anexos.file_id" in (r.detalle or "")
    assert await _existe(conn, fid)
    assert _blob_existe(sha, slug)
    assert await _asientos(conn, slug, fid) == 0


@pytest.mark.asyncio
async def test_un_objeto_sellado_no_se_toca(ctx) -> None:
    """Un archivo que es objeto de un sello (aunque siga pendiente) es `protegido_sello`."""
    slug, conn = ctx
    fid = await _archivo(conn, slug)
    sha = await _sha(conn, fid)
    _envejecer_blob(sha, slug)
    seal_id = await conn.fetchval(
        "INSERT INTO seal (event, owner_type, owner_id, expediente_id, retain_until, retention_mode) "
        "VALUES ('expediente_closed', 'expediente', 'E-1', 'E-1', now() + interval '5 years', "
        "'COMPLIANCE') RETURNING id"
    )
    await conn.execute(
        "INSERT INTO seal_object (seal_id, file_id, sha256, role, name, size) "
        "VALUES ($1, $2, $3, 'index', 'indice.xml', 1)",
        seal_id,
        fid,
        sha,
    )
    r = await _purgar(conn, slug, fid)
    assert r.resultado == "protegido_sello"
    assert "seal_object" in (r.detalle or "")
    assert await _existe(conn, fid)
    assert _blob_existe(sha, slug)


@pytest.mark.asyncio
async def test_un_objeto_anterior_a_la_importacion_no_se_toca(ctx) -> None:
    """Una coincidencia de hash con algo que ya estaba ahí no lo creó esa importación."""
    slug, conn = ctx
    fid = await _archivo(conn, slug, hace=timedelta(days=3))
    sha = await _sha(conn, fid)
    _envejecer_blob(sha, slug)
    r = await _purgar(conn, slug, fid)
    assert r.resultado == "preexistente"
    assert await _existe(conn, fid)
    assert _blob_existe(sha, slug)


@pytest.mark.asyncio
async def test_si_falla_la_recoleccion_la_purga_ocurre_y_el_blob_queda_para_el_barrido(ctx) -> None:
    """La recolección va DESPUÉS del commit: si falla, la fila y el asiento ya están y
    el blob queda huérfano (nunca una fila sin bytes). El barrido lo recoge."""
    slug, conn = ctx
    fid = await _archivo(conn, slug)
    sha = await _sha(conn, fid)
    _envejecer_blob(sha, slug)
    with patch.object(blobs, "recolectar", AsyncMock(side_effect=OSError("disco"))):
        r = await _purgar(conn, slug, fid)
    assert r.resultado == "purgado"
    assert not await _existe(conn, fid)
    assert await _asientos(conn, slug, fid) == 1
    assert _blob_existe(sha, slug)
    assert await blobs.huerfanos(conn, slug=slug) == 1
    assert not _blob_existe(sha, slug)


@pytest.mark.asyncio
async def test_inexistente_es_no_encontrado_y_un_reintento_converge(ctx) -> None:
    slug, conn = ctx
    fid = await _archivo(conn, slug)
    assert (await _purgar(conn, slug, fid)).resultado == "purgado"
    assert (await _purgar(conn, slug, fid)).resultado == "no_encontrado"
    assert await _asientos(conn, slug, fid) == 1, "el reintento no duplica el asiento"


@pytest.mark.asyncio
async def test_si_falla_el_asiento_se_revierte_el_borrado_de_la_fila(ctx) -> None:
    """Fila y asiento son UN acto: sin asiento, la fila sigue y el blob no se toca."""
    slug, conn = ctx
    fid = await _archivo(conn, slug)
    sha = await _sha(conn, fid)
    _envejecer_blob(sha, slug)
    with patch(
        "storage.services.storage_service.audit.append", AsyncMock(side_effect=RuntimeError("boom"))
    ):
        with pytest.raises(RuntimeError):
            await _purgar(conn, slug, fid)
    assert await _existe(conn, fid)
    assert _blob_existe(sha, slug)


@pytest.mark.asyncio
async def test_la_lista_de_referencias_cubre_cada_columna_declarada(ctx) -> None:
    """Guardián: toda tabla/columna de `REFERENCIAS_DE_ARCHIVO` que EXISTE en el tenant
    protege de verdad (una entrada mal escrita sería una referencia que nunca se ve)."""
    from storage.repositories.file_repository import REFERENCIAS_DE_ARCHIVO

    slug, conn = ctx
    repo = FileRepository(conn, slug)
    fid = uuid.uuid4()
    probadas = 0
    for tabla, columna in REFERENCIAS_DE_ARCHIVO:
        if await conn.fetchval("SELECT to_regclass($1)", tabla) is None:
            continue
        # Columna válida en la tabla real (consulta de catálogo, no de datos).
        assert await conn.fetchval(
            "SELECT 1 FROM information_schema.columns WHERE table_schema = current_schema() "
            "AND table_name = $1 AND column_name = $2",
            tabla,
            columna,
        ), f"{tabla}.{columna} no existe: la comprobación de referencias lo ignoraría"
        probadas += 1
    assert probadas >= 3
    assert await repo.referencias(fid) == []


# ── carrera dedup <-> purga, y tabla ausente (auditoría, AREA-09-14) ─────────────


@pytest.mark.asyncio
async def test_un_objeto_reutilizado_por_dedup_no_se_purga(ctx) -> None:
    """Otra operación recibió ESTE archivo por deduplicación y aún no commitea su
    referencia: la purga no la ve. La marca `dedup_hit_at` es lo único que lo protege."""
    slug, conn = ctx
    contenido = b"contenido compartido por dedup"
    # La dedup es SOLO del mismo autor (AREA-08-09): la premisa de la prueba es que el MISMO
    # usuario sube dos veces el mismo contenido, que sigue reutilizando el archivo.
    autor = uuid.uuid4()
    fid = await _archivo(conn, slug, contenido=contenido, uploaded_by=autor)
    sha = await _sha(conn, fid)
    resp, created, _ = await StorageService(conn, slug).upload(
        "otro.pdf", "application/pdf", contenido, autor
    )
    assert (created, resp.id) == (False, fid), "premisa: la subida deduplicó"
    _envejecer_blob(sha, slug)
    r = await _purgar(conn, slug, fid)
    assert r.resultado == "referenciado"
    assert "dedup" in (r.detalle or "")
    assert await _existe(conn, fid)
    assert _blob_existe(sha, slug)
    assert await _asientos(conn, slug, fid) == 0


@pytest.mark.asyncio
async def test_carrera_purga_vs_dedup_con_dos_conexiones(ctx) -> None:
    """La purga tiene la fila bloqueada y ya pasó el control; una subida idéntica
    llega por OTRA conexión. La marca de dedup espera el bloqueo (no devuelve un
    `file_id` que la purga está a punto de borrar) y, al borrarse la fila, la subida
    crea una fila NUEVA cuyos bytes siguen en disco: nadie queda con un `file_id`
    colgante ni con una fila sin blob."""
    slug, conn = ctx
    contenido = b"contenido de la carrera"
    autor = uuid.uuid4()  # la dedup es solo del mismo autor (AREA-08-09)
    fid = await _archivo(conn, slug, contenido=contenido, uploaded_by=autor)
    sha = await _sha(conn, fid)
    conn2 = await asyncpg.connect(dsn=_require_dsn())
    tomado, seguir = asyncio.Event(), asyncio.Event()
    original = FileRepository.referencias

    async def referencias_detenida(self, file_id):
        tomado.set()  # la fila ya está bloqueada y el control de dedup ya se hizo
        await seguir.wait()
        return await original(self, file_id)

    try:
        with patch.object(FileRepository, "referencias", referencias_detenida):
            purga = asyncio.create_task(_purgar(conn, slug, fid))
            await asyncio.wait_for(tomado.wait(), 10)
            subida = asyncio.create_task(
                StorageService(conn2, slug).upload("otro.pdf", "application/pdf", contenido, autor)
            )
            await asyncio.sleep(0.7)
            assert not subida.done(), (
                "la subida devolvió el file_id de un archivo que la purga tiene bloqueado "
                "para borrar: la marca de dedup no toma el bloqueo de fila"
            )
            seguir.set()
            r = await asyncio.wait_for(purga, 10)
            resp, created, _ = await asyncio.wait_for(subida, 10)
    finally:
        seguir.set()
        await conn2.close()

    assert r.resultado == "purgado"
    assert created is True and resp.id != fid
    assert await _existe(conn, resp.id), "el file_id que recibió la subida tiene que existir"
    assert not await _existe(conn, fid)
    assert await blobs.get(sha, slug=slug) == contenido, "la fila nueva tiene que poder leerse"


@pytest.mark.asyncio
async def test_si_falta_una_tabla_de_referencias_no_se_borra(ctx) -> None:
    """`anexos` ausente = no se puede saber si algo lo referencia. Fail-closed."""
    slug, conn = ctx
    await conn.execute("DROP TABLE anexos")
    fid = await _archivo(conn, slug)
    sha = await _sha(conn, fid)
    _envejecer_blob(sha, slug)
    assert "anexos(ausente)" in await FileRepository(conn, slug).referencias(fid)
    r = await _purgar(conn, slug, fid)
    assert r.resultado == "referenciado"
    assert "anexos" in (r.detalle or "")
    assert await _existe(conn, fid)
    assert _blob_existe(sha, slug)


@pytest.mark.asyncio
async def test_area_08_09_otro_autor_no_reutiliza_el_objeto_ni_ve_el_nombre_original(ctx) -> None:
    """AREA-08-09 contra la base real: el mismo contenido subido por OTRO usuario crea su
    propia fila (created=True, filename y autor propios) y no devuelve el `file_id` ni el
    nombre original del ajeno. Ni el anónimo (sin autor) deduplica. En disco, las tres
    filas comparten un solo blob (ADR-050)."""
    slug, conn = ctx
    contenido = b"anexo reservado de otro funcionario"
    dueno, otro = uuid.uuid4(), uuid.uuid4()
    fid = await _archivo(conn, slug, contenido=contenido, uploaded_by=dueno)
    await conn.execute("UPDATE files SET filename = 'ASUNTO-RESERVADO.pdf' WHERE id = $1", fid)
    svc = StorageService(conn, slug)
    resp, created, _ = await svc.upload("mio.pdf", "application/pdf", contenido, otro)
    anon, created_anon, _ = await svc.upload("anonimo.pdf", "application/pdf", contenido, None)
    # control positivo: el DUEÑO sí reutiliza lo suyo
    propio, created_propio, _ = await svc.upload(
        "otra-vez.pdf", "application/pdf", contenido, dueno
    )

    assert created is True and resp.id != fid and resp.filename == "mio.pdf"
    assert created_anon is True and anon.id != fid and anon.filename == "anonimo.pdf"
    assert created_propio is False and propio.id == fid
    # la marca de dedup solo se escribió sobre la fila DEL DUEÑO
    assert await conn.fetchval("SELECT dedup_hit_at IS NOT NULL FROM files WHERE id = $1", fid)
    assert not await conn.fetchval(
        "SELECT dedup_hit_at IS NOT NULL FROM files WHERE id = $1", resp.id
    )
    sha = hashlib.sha256(contenido).hexdigest()
    assert len(list(blobs._ruta(sha, slug).parent.iterdir())) == 1, (
        "un solo blob para las tres filas"
    )


@pytest.mark.asyncio
async def test_el_carril_crea_toda_tabla_ajena_que_la_purga_consulta(ctx) -> None:
    """Deriva de `REFERENCIAS_DE_ARCHIVO`: si alguien añade una referencia nueva (como
    `postal_shipment.acuse_file_id`) y la cadena de migraciones no crea su tabla, `referencias()` falla
    cerrado y TODA la suite de purga cae con «referenciado» sin decir por qué (6 rojos
    reales). Aquí cae UNA prueba y con el nombre de la tabla."""
    from storage.repositories.file_repository import REFERENCIAS_DE_ARCHIVO

    _, conn = ctx
    faltan = [
        t
        for t, _ in REFERENCIAS_DE_ARCHIVO
        if await conn.fetchval("SELECT to_regclass($1)", t) is None
    ]
    assert not faltan, (
        f"la cadena de migraciones no crea estas tablas de referencias: {sorted(set(faltan))}"
    )
