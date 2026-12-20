# OrpycaMCP — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
# Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
# Contacto: aurigadl@gmail.com
#
# Software libre: este archivo se distribuye bajo la Licencia Pública General
# Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
# conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
# SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.

"""El SQL de los sellos de la eliminación (ADR-050), contra Postgres REAL.

Los unit tests de la barrida comprueban el TEXTO del `SELECT`; no que Postgres devuelva
lo que debe. Aquí se siembran actas y lotes en cada estado posible y se comprueba QUÉ
filas elige la barrida (`run_once_elimination_seal_request`), qué hacen la marca y el
fallo con el backoff, que la marca es idempotente (sin asiento fantasma), que `ejecutar`
se niega sin el sello `elimination_act_signed` ya `sealed` SIN tocar el lote (el sello lo
lee storage de su tabla `seal` real), y que las lápidas del lote ejecutado se generan de
`expediente_lapida`, se suben una sola vez y piden su sello `elimination_executed`.

storage (`seal`, `upload_system_artifact`) se dobla: lo que se mide es el tramo de BD.

Mutación que debe tumbarlo: quitar `seal_request_agotado = FALSE` o la condición del
backoff de un listado; quitar `AND seal_requested_at IS NULL` de la marca o del fallo;
quitar la guarda `acta_sin_sello` de `ejecutar` o aceptar un sello `pending`.
"""

from __future__ import annotations

import uuid
import xml.etree.ElementTree as ET
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import asyncpg
import pytest
from fastapi import HTTPException
from orpycamcp_common.database import tenant_schema

from archive.repositories.archive_repository import ArchiveRepository
from archive.services.archive_service import ArchiveService
from archive.services.eliminacion_acta import NS_LAPIDAS
from docuboto.config import archive as settings
from storage import api as storage_api

from .test_eliminacion_atomicity import (
    AYER,
    _asientos,
    _avalar_por_sql,
    _estado,
    sembrar_sello,
    storage_en_esta_conexion,
)
from .test_eliminacion_lote_estados import _publicar

pytestmark = pytest.mark.integration


def _pedido(seal_id: uuid.UUID | None = None) -> storage_api.SealRequestOutcome:
    return storage_api.SealRequestOutcome(
        seal_id=seal_id or uuid.uuid4(), status="pending", created=True
    )


async def _acta(
    conn: asyncpg.Connection,
    slug: str,
    *,
    estado: str = "firmado",
    pedido: bool = False,
    agotado: bool = False,
    proximo_at: datetime | None = None,
    intentos: int = 0,
    avalado: bool = False,
) -> uuid.UUID:
    await conn.execute(f'SET search_path TO "{tenant_schema(slug)}"')
    lote_id = await conn.fetchval(
        "INSERT INTO eliminacion_lotes (codigo, creado_por) "
        "VALUES ($1, gen_random_uuid()) RETURNING id",
        f"LOTE-S-{uuid.uuid4().hex[:6]}",
    )
    if avalado:
        await _publicar(conn, lote_id, AYER)
        await _avalar_por_sql(conn, lote_id)
    await conn.execute(
        "INSERT INTO eliminacion_acta (lote_id, acta_xml, acta_sha256, metodo_borrado, "
        "generado_por) VALUES ($1, '<acta/>', $2, 'Borrado seguro y picado', gen_random_uuid())",
        lote_id,
        "b" * 64,
    )
    if estado == "firmado":
        await conn.execute(
            "INSERT INTO eliminacion_acta_firma (lote_id, estado, firma_id, firmado_file_id, "
            "firmado_at, seal_requested_at, seal_id, seal_request_agotado, "
            "seal_request_proximo_at, seal_request_intentos) "
            "VALUES ($1, 'firmado', gen_random_uuid(), gen_random_uuid(), now(), "
            "CASE WHEN $2 THEN now() END, CASE WHEN $2 THEN gen_random_uuid() END, $3, $4, $5)",
            lote_id,
            pedido,
            agotado,
            proximo_at,
            intentos,
        )
    else:
        await conn.execute(
            "INSERT INTO eliminacion_acta_firma (lote_id, estado) VALUES ($1, 'pendiente_firma')",
            lote_id,
        )
    return lote_id


# ── el acta: barrida, backoff, marca ─────────────────────────────────────────


async def test_la_barrida_elige_solo_las_actas_firmadas_sin_sello_pedido_no_agotadas_y_vencidas(
    tenant_ctx,
) -> None:
    slug, conn = tenant_ctx
    ahora = datetime.now(tz=UTC)
    quiere = {
        "nunca_intentada": await _acta(conn, slug),
        "backoff_vencido": await _acta(conn, slug, proximo_at=ahora - timedelta(minutes=5)),
    }
    descarta = {
        "ya_pedida": await _acta(conn, slug, pedido=True),
        "agotada": await _acta(conn, slug, agotado=True),
        "backoff_futuro": await _acta(conn, slug, proximo_at=ahora + timedelta(hours=1)),
        "sin_firmar": await _acta(conn, slug, estado="pendiente_firma"),
    }

    filas = await ArchiveRepository(conn, slug).list_acta_eliminacion_seal_pending(50)
    elegidas = {f["lote_id"] for f in filas}

    assert elegidas == set(quiere.values()), (
        {k: v in elegidas for k, v in {**quiere, **descarta}.items()}
    )


async def test_un_fallo_programa_el_backoff_y_no_toca_un_acta_con_el_sello_ya_pedido(
    tenant_ctx,
) -> None:
    slug, conn = tenant_ctx
    pendiente = await _acta(conn, slug)
    pedida = await _acta(conn, slug, pedido=True)
    repo = ArchiveRepository(conn, slug)
    proximo = datetime.now(tz=UTC) + timedelta(minutes=10)

    await repo.bump_acta_eliminacion_seal_request(
        pendiente, motivo="sello_invalido", proximo_at=proximo, agotado=False
    )
    await repo.bump_acta_eliminacion_seal_request(
        pedida, motivo="no-debe-escribirse", proximo_at=proximo, agotado=True
    )

    p = await conn.fetchrow("SELECT * FROM eliminacion_acta_firma WHERE lote_id = $1", pendiente)
    assert (p["seal_request_intentos"], p["seal_request_ultimo_error"]) == (1, "sello_invalido")
    assert p["seal_request_proximo_at"] == proximo
    assert p["seal_request_agotado"] is False
    # Con el backoff programado, la barrida NO la vuelve a ver hasta que venza.
    assert pendiente not in {
        f["lote_id"] for f in await repo.list_acta_eliminacion_seal_pending(50)
    }
    q = await conn.fetchrow("SELECT * FROM eliminacion_acta_firma WHERE lote_id = $1", pedida)
    assert (q["seal_request_intentos"], q["seal_request_ultimo_error"], q["seal_request_agotado"]) == (
        0,
        None,
        False,
    )


async def test_la_marca_es_idempotente_y_limpia_el_backoff(tenant_ctx) -> None:
    slug, conn = tenant_ctx
    lote_id = await _acta(
        conn, slug, proximo_at=datetime.now(tz=UTC) - timedelta(minutes=1), intentos=2
    )
    repo = ArchiveRepository(conn, slug)
    primero, segundo = uuid.uuid4(), uuid.uuid4()

    assert await repo.mark_acta_eliminacion_seal_requested(lote_id, primero) == 1
    assert await repo.mark_acta_eliminacion_seal_requested(lote_id, segundo) == 0

    f = await conn.fetchrow("SELECT * FROM eliminacion_acta_firma WHERE lote_id = $1", lote_id)
    assert f["seal_id"] == primero  # la segunda escritura no pisa la primera
    assert f["seal_requested_at"] is not None
    assert f["seal_request_proximo_at"] is None
    assert lote_id not in {
        r["lote_id"] for r in await repo.list_acta_eliminacion_seal_pending(50)
    }


async def test_sellar_el_acta_marca_asienta_y_una_segunda_llamada_no_vuelve_a_pedir(
    tenant_ctx,
) -> None:
    slug, conn = tenant_ctx
    lote_id = await _acta(conn, slug)
    firmado_file_id = await conn.fetchval(
        "SELECT firmado_file_id FROM eliminacion_acta_firma WHERE lote_id = $1", lote_id
    )
    seal_id = uuid.uuid4()
    svc = ArchiveService(conn, slug)

    with patch("storage.api.seal", new=AsyncMock(return_value=_pedido(seal_id))) as seal:
        primero = await svc.sellar_acta_eliminacion(lote_id, actor=None)
        segundo = await svc.sellar_acta_eliminacion(lote_id, actor=None)

    assert (primero, segundo) == ("pedido", "omitido")
    seal.assert_awaited_once()
    kw = seal.await_args.kwargs
    assert (kw["event"], kw["owner_type"], kw["owner_id"]) == (
        "elimination_act_signed",
        "lote",
        str(lote_id),
    )
    assert kw["retencion_anios"] == 100
    assert [(a.file_id, a.role) for a in kw["artifacts"]] == [(firmado_file_id, "acta")]
    f = await conn.fetchrow(
        f'SELECT seal_id, seal_requested_at FROM "{tenant_schema(slug)}".eliminacion_acta_firma '
        "WHERE lote_id = $1",
        lote_id,
    )
    assert f["seal_id"] == seal_id and f["seal_requested_at"] is not None
    assert await _asientos(conn, slug, "archive.eliminacion_acta_seal_requested") == 1


async def test_el_ultimo_intento_rechazado_agota_con_asiento_y_sale_de_la_barrida(
    tenant_ctx,
) -> None:
    slug, conn = tenant_ctx
    lote_id = await _acta(conn, slug, intentos=settings.indice_reconciliation_max_intentos - 1)

    with patch(
        "storage.api.seal", new=AsyncMock(side_effect=storage_api.SealInvalidError("no"))
    ):
        resultado = await ArchiveService(conn, slug).sellar_acta_eliminacion(lote_id, actor=None)

    assert resultado == "agotado"
    f = await conn.fetchrow(
        f'SELECT * FROM "{tenant_schema(slug)}".eliminacion_acta_firma WHERE lote_id = $1',
        lote_id,
    )
    assert f["seal_request_agotado"] is True
    assert f["seal_request_proximo_at"] is None
    assert f["seal_request_ultimo_error"] == "sello_invalido"
    assert f["seal_requested_at"] is None
    assert await _asientos(conn, slug, "archive.eliminacion_acta_seal_request_agotado") == 1
    assert lote_id not in {
        r["lote_id"]
        for r in await ArchiveRepository(conn, slug).list_acta_eliminacion_seal_pending(50)
    }


# ── ejecutar exige el sello sealed ───────────────────────────────────────────


async def test_ejecutar_sin_sello_del_acta_409_y_el_lote_sigue_avalado(tenant_ctx) -> None:
    slug, conn = tenant_ctx
    lote_id = await _acta(conn, slug, avalado=True)

    with storage_en_esta_conexion(conn, slug), pytest.raises(HTTPException) as exc:
        await ArchiveService(conn, slug).ejecutar_lote_eliminacion(lote_id, actor=uuid.uuid4())

    assert exc.value.status_code == 409
    assert exc.value.detail["error"] == "acta_sin_sello"
    assert await _estado(conn, slug, lote_id) == "avalado"


async def test_ejecutar_con_el_sello_aun_pending_409_y_el_lote_sigue_avalado(tenant_ctx) -> None:
    slug, conn = tenant_ctx
    lote_id = await _acta(conn, slug, avalado=True)
    await sembrar_sello(
        conn,
        slug,
        event="elimination_act_signed",
        owner_type="lote",
        owner_id=str(lote_id),
        status="pending",
    )

    with storage_en_esta_conexion(conn, slug), pytest.raises(HTTPException) as exc:
        await ArchiveService(conn, slug).ejecutar_lote_eliminacion(lote_id, actor=uuid.uuid4())

    assert exc.value.status_code == 409
    assert exc.value.detail["error"] == "acta_sin_sello"
    assert await _estado(conn, slug, lote_id) == "avalado"


async def test_un_sello_sealed_de_OTRO_hecho_del_lote_no_basta(tenant_ctx) -> None:
    """Solo cuenta el `elimination_act_signed`: el de las lápidas (u otro) no lo sustituye."""
    slug, conn = tenant_ctx
    lote_id = await _acta(conn, slug, avalado=True)
    await sembrar_sello(
        conn, slug, event="elimination_executed", owner_type="lote", owner_id=str(lote_id)
    )

    with storage_en_esta_conexion(conn, slug), pytest.raises(HTTPException) as exc:
        await ArchiveService(conn, slug).ejecutar_lote_eliminacion(lote_id, actor=uuid.uuid4())

    assert exc.value.detail["error"] == "acta_sin_sello"
    assert await _estado(conn, slug, lote_id) == "avalado"


# ── las lápidas del lote ejecutado ───────────────────────────────────────────


async def _lote_ejecutado(
    conn: asyncpg.Connection,
    slug: str,
    *,
    pedido: bool = False,
    agotado: bool = False,
    proximo_at: datetime | None = None,
    lapidas: tuple[str, ...] = (),
) -> uuid.UUID:
    lote_id = await _acta(conn, slug, pedido=True, avalado=True)
    await conn.execute(
        "UPDATE eliminacion_lotes SET estado = 'ejecutado', ejecutado_at = now(), "
        "ejecutado_por = gen_random_uuid(), "
        "tombstones_seal_requested_at = CASE WHEN $2 THEN now() END, "
        "tombstones_seal_request_agotado = $3, tombstones_seal_request_proximo_at = $4 "
        "WHERE id = $1",
        lote_id,
        pedido,
        agotado,
        proximo_at,
    )
    for code in lapidas:
        await conn.execute(
            "INSERT INTO expediente_lapida (expediente_id, expediente_code, trd_serie_code, "
            "radicados_eliminados, lote_id, lote_codigo, acta_comite, acto_administrativo, "
            "acta_sha256, eliminado_por) "
            "SELECT gen_random_uuid(), $2, '100', 3, l.id, l.codigo, 'Acta 07', 'Res. 512', $3, "
            "gen_random_uuid() FROM eliminacion_lotes l WHERE l.id = $1",
            lote_id,
            code,
            "b" * 64,
        )
    return lote_id


async def test_la_barrida_de_lapidas_elige_solo_lotes_ejecutados_sin_sello_no_agotados_y_vencidos(
    tenant_ctx,
) -> None:
    slug, conn = tenant_ctx
    ahora = datetime.now(tz=UTC)
    quiere = {
        "nunca_intentado": await _lote_ejecutado(conn, slug),
        "backoff_vencido": await _lote_ejecutado(conn, slug, proximo_at=ahora - timedelta(minutes=1)),
    }
    descarta = {
        "ya_pedido": await _lote_ejecutado(conn, slug, pedido=True),
        "agotado": await _lote_ejecutado(conn, slug, agotado=True),
        "backoff_futuro": await _lote_ejecutado(conn, slug, proximo_at=ahora + timedelta(hours=1)),
        "solo_avalado": await _acta(conn, slug, pedido=True, avalado=True),
    }

    filas = await ArchiveRepository(conn, slug).list_tombstones_seal_pending(50)
    elegidas = {f["lote_id"] for f in filas}

    assert elegidas == set(quiere.values()), (
        {k: v in elegidas for k, v in {**quiere, **descarta}.items()}
    )


async def test_las_lapidas_salen_de_expediente_lapida_se_suben_una_vez_y_piden_su_sello(
    tenant_ctx,
) -> None:
    slug, conn = tenant_ctx
    schema = tenant_schema(slug)
    lote_id = await _lote_ejecutado(conn, slug, lapidas=("EXP-B", "EXP-A"))
    file_id, seal_id = uuid.uuid4(), uuid.uuid4()
    svc = ArchiveService(conn, slug)
    subida = AsyncMock(return_value=SimpleNamespace(file_id=file_id))

    # Primer intento: el almacén rechaza el sello. El XML ya quedó subido y anotado.
    with (
        patch("storage.api.upload_system_artifact", new=subida),
        patch("storage.api.seal", new=AsyncMock(side_effect=storage_api.SealInvalidError("x"))),
    ):
        assert await svc.sellar_lapidas(lote_id, actor=None) == "pendiente"
    lote = await conn.fetchrow(f'SELECT * FROM "{schema}".eliminacion_lotes WHERE id = $1', lote_id)
    assert lote["tombstones_file_id"] == file_id
    assert lote["tombstones_seal_request_intentos"] == 1
    assert lote["tombstones_seal_request_ultimo_error"] == "sello_invalido"
    assert lote["tombstones_seal_request_proximo_at"] is not None

    # El XML: una `lapida` por fila, en orden de código, en su espacio de nombres.
    xml = ET.fromstring(subida.await_args.kwargs["data"])
    assert xml.tag == f"{{{NS_LAPIDAS}}}lapidas" and xml.get("total") == "2"
    codigos = [e.findtext(f"{{{NS_LAPIDAS}}}expedienteCode") for e in xml.iter(f"{{{NS_LAPIDAS}}}lapida")]
    assert codigos == ["EXP-A", "EXP-B"]

    # Reintento: NO se vuelve a subir; el sello se pide sobre el MISMO archivo.
    with (
        patch("storage.api.upload_system_artifact", new=subida),
        patch("storage.api.seal", new=AsyncMock(return_value=_pedido(seal_id))) as seal,
    ):
        assert await svc.sellar_lapidas(lote_id, actor=None) == "pedido"
        assert await svc.sellar_lapidas(lote_id, actor=None) == "omitido"

    subida.assert_awaited_once()
    seal.assert_awaited_once()
    kw = seal.await_args.kwargs
    assert (kw["event"], kw["owner_type"], kw["owner_id"]) == (
        "elimination_executed",
        "lote",
        str(lote_id),
    )
    assert [(a.file_id, a.role) for a in kw["artifacts"]] == [(file_id, "tombstones")]
    lote = await conn.fetchrow(f'SELECT * FROM "{schema}".eliminacion_lotes WHERE id = $1', lote_id)
    assert lote["tombstones_seal_id"] == seal_id
    assert lote["tombstones_seal_requested_at"] is not None
    assert lote["tombstones_seal_request_proximo_at"] is None
    assert await _asientos(conn, slug, "archive.eliminacion_lapidas_seal_requested") == 1


async def test_las_lapidas_de_un_lote_no_ejecutado_no_se_piden(tenant_ctx) -> None:
    slug, conn = tenant_ctx
    lote_id = await _acta(conn, slug, pedido=True, avalado=True)

    with patch("storage.api.seal", new=AsyncMock()) as seal:
        assert await ArchiveService(conn, slug).sellar_lapidas(lote_id, actor=None) == "omitido"

    seal.assert_not_awaited()
