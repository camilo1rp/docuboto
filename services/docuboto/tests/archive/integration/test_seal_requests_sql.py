# OrpycaMCP — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
# Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
# Contacto: aurigadl@gmail.com
#
# Software libre: este archivo se distribuye bajo la Licencia Pública General
# Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
# conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
# SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.

"""La cola de peticiones de sello y su reintento manual (ADR-050 PR 2b-3) contra
Postgres REAL.

Lo que importa aquí es el SQL: la unión de las cinco tablas de seguimiento, el
recorte del expediente reservado y el UPDATE que devuelve una petición agotada al
principio del backoff. `storage_api.seal` se monkeypatchea, como en el resto del
directorio: el registro real del sello lo cubre `tests/storage/integration`.
"""

from __future__ import annotations

import uuid
from unittest.mock import AsyncMock, patch

import asyncpg
import pytest
from fastapi import HTTPException
from orpycamcp_common.database import tenant_schema

from archive.core.actor import Actor
from archive.repositories.seal_request_repository import EVENTS, SealRequestRepository
from archive.schemas.archive import ExpedienteCreate, TrdSerieCreate
from archive.services.archive_service import ArchiveService
from archive.services.seal_admin_service import SealAdminService
from storage.api import SealInvalidError, SealRequestOutcome

from .conftest import convalidate_for_test

pytestmark = pytest.mark.integration

#: Sin roles: clearance pública (1).
ACTOR = Actor(id=uuid.uuid4(), username="admin")


async def _cierre_firmado(
    conn: asyncpg.Connection, slug: str, *, nivel: int = 1, agotado: bool = False
) -> tuple[uuid.UUID, asyncpg.Record]:
    """Un expediente cerrado con su índice 'firmado' y el sello aún sin pedir (mismo
    atajo que `test_indice_seal_atomicity.py`)."""
    archive = ArchiveService(conn, slug)
    serie = await archive.create_trd_serie(
        TrdSerieCreate(
            code=f"SR{uuid.uuid4().hex[:6]}",
            name="itest cola de sellos",
            archivo_gestion_years=5,
            archivo_central_years=5,
        ),
        actor=None,
    )
    await convalidate_for_test(conn, serie.id)
    exp = await archive.create_expediente(
        payload=ExpedienteCreate(name="itest cola", nivel_seguridad=1, trd_serie_id=serie.id),
        opened_by=None,
    )
    if nivel != 1:  # crearlo reservado exige clearance; el atajo de los demás tests
        await conn.execute(
            f'UPDATE "{tenant_schema(slug)}".expedientes SET nivel_seguridad = $2 WHERE id = $1',
            exp.id,
            nivel,
        )
    await archive.close_expediente(exp.id)
    fila = await conn.fetchrow(
        f"""
        UPDATE "{tenant_schema(slug)}".expediente_indice
           SET estado = 'firmado', firma_id = $2, firmado_file_id = $3,
               seal_request_intentos = $4, seal_request_agotado = $5,
               seal_request_ultimo_error = CASE WHEN $5 THEN 'trd_sin_retencion' END
         WHERE id = (SELECT id FROM "{tenant_schema(slug)}".expediente_indice
                      WHERE expediente_id = $1 ORDER BY version DESC LIMIT 1)
        RETURNING id, expediente_id
        """,
        exp.id,
        uuid.uuid4(),
        uuid.uuid4(),
        8 if agotado else 0,
        agotado,
    )
    assert fila is not None
    return exp.id, fila


@pytest.mark.asyncio
async def test_la_cola_une_las_cinco_tablas_y_pone_las_agotadas_primero(tenant_ctx) -> None:
    slug, conn = tenant_ctx
    _, espera = await _cierre_firmado(conn, slug)
    _, agotada = await _cierre_firmado(conn, slug, agotado=True)
    repo = SealRequestRepository(conn)

    filas, total = await repo.list_backlog(only_exhausted=False, limit=10, offset=0)
    assert total == 2
    assert [f["request_id"] for f in filas] == [str(agotada["id"]), str(espera["id"])]
    assert filas[0]["exhausted"] and filas[0]["attempts"] == 8
    assert filas[0]["event"] == "expediente_closed"
    assert filas[0]["owner_id"] == str(agotada["expediente_id"])

    solo, total_agotadas = await repo.list_backlog(only_exhausted=True, limit=10, offset=0)
    assert ([f["request_id"] for f in solo], total_agotadas) == ([str(agotada["id"])], 1)
    cuenta = await repo.backlog_counts()
    assert (cuenta["waiting"], cuenta["exhausted"]) == (2, 1)


@pytest.mark.asyncio
async def test_el_expediente_reservado_se_ve_pero_sin_nombre(tenant_ctx) -> None:
    slug, conn = tenant_ctx
    expediente_id, fila = await _cierre_firmado(conn, slug, nivel=3, agotado=True)

    items, total = await SealAdminService(conn, slug).list_requests(
        ACTOR, only_exhausted=False, page=1, size=10
    )

    assert total == 1
    (item,) = items
    assert item["reserved"] is True
    assert item["expediente_id"] is None and item["expediente_code"] is None
    assert item["owner_id"] is None, "el dueño del sello del cierre ES el expediente"
    assert item["request_id"] == str(fila["id"]), "la clave del reintento no nombra el expediente"
    assert "nivel_seguridad" not in item


@pytest.mark.asyncio
@pytest.mark.parametrize("event", EVENTS)
async def test_reiniciar_una_clave_inexistente_no_toca_nada(tenant_ctx, event: str) -> None:
    """Ejecuta el UPDATE de cada tabla contra el esquema real (columnas, tipos)."""
    slug, conn = tenant_ctx
    await conn.execute(f'SET search_path TO "{tenant_schema(slug)}"')
    clave = "x:abogado" if event == "transfer_signature" else str(uuid.uuid4())
    assert await SealRequestRepository(conn).reset(event, clave) is None
    assert await SealRequestRepository(conn).reset(event, "no-es-un-uuid") is None


@pytest.mark.asyncio
async def test_reintentar_una_agotada_la_reinicia_la_pide_y_deja_asiento(tenant_ctx) -> None:
    slug, conn = tenant_ctx
    expediente_id, fila = await _cierre_firmado(conn, slug, agotado=True)
    seal_id = uuid.uuid4()
    servicio = SealAdminService(conn, slug)

    with patch(
        "storage.api.seal",
        new=AsyncMock(return_value=SealRequestOutcome(seal_id=seal_id, status="pending", created=True)),
    ) as seal:
        resultado = await servicio.retry_request(ACTOR, "expediente_closed", str(fila["id"]))

    assert resultado == "pedido"
    seal.assert_awaited_once()
    assert seal.await_args.kwargs["requested_by"] == str(ACTOR.id)
    indice = await conn.fetchrow(
        f'SELECT seal_requested_at, seal_id, seal_request_intentos, seal_request_agotado '
        f'FROM "{tenant_schema(slug)}".expediente_indice WHERE id = $1',
        fila["id"],
    )
    assert indice["seal_requested_at"] is not None and indice["seal_id"] == seal_id
    assert (indice["seal_request_intentos"], indice["seal_request_agotado"]) == (0, False)
    asiento = await conn.fetchrow(
        "SELECT actor, payload FROM public.audit_log WHERE tenant_slug = $1 "
        "AND action = 'archive.seal_request_retried'",
        slug,
    )
    assert asiento["actor"] == str(ACTOR.id)
    assert '"previous_exhausted": true' in asiento["payload"].replace(": True", ": true")
    pedido = await conn.fetchval(
        "SELECT payload->>'origen' FROM public.audit_log WHERE tenant_slug = $1 "
        "AND action = 'archive.expediente_seal_requested'",
        slug,
    )
    assert pedido == "manual"

    with pytest.raises(HTTPException) as exc:
        await servicio.retry_request(ACTOR, "expediente_closed", str(fila["id"]))
    assert exc.value.status_code == 404


@pytest.mark.asyncio
async def test_si_vuelve_a_fallar_queda_en_espera_con_un_intento(tenant_ctx) -> None:
    slug, conn = tenant_ctx
    _, fila = await _cierre_firmado(conn, slug, agotado=True)

    with patch("storage.api.seal", new=AsyncMock(side_effect=SealInvalidError("rechazado"))):
        resultado = await SealAdminService(conn, slug).retry_request(
            ACTOR, "expediente_closed", str(fila["id"])
        )

    assert resultado == "pendiente"
    indice = await conn.fetchrow(
        f'SELECT seal_requested_at, seal_request_intentos, seal_request_agotado, '
        f'seal_request_proximo_at FROM "{tenant_schema(slug)}".expediente_indice WHERE id = $1',
        fila["id"],
    )
    assert indice["seal_requested_at"] is None
    assert (indice["seal_request_intentos"], indice["seal_request_agotado"]) == (1, False)
    assert indice["seal_request_proximo_at"] is not None, "la barrida la retoma"
