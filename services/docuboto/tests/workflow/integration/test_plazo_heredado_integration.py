# OrpycaMCP — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
# Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
# Contacto: aurigadl@gmail.com
#
# Software libre: este archivo se distribuye bajo la Licencia Pública General
# Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
# conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
# SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.

"""Los pasos heredan el plazo del radicado, y lo que depende de ello, contra Postgres real.

Un paso sin `due_at` no tiene semáforo, sale al final de la bandeja y el barrido de
vencidos no lo ve; sin `doc_type` no sale en ninguna bandeja tipada.
"""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import asyncpg
import pytest
from orpycamcp_common.database import tenant_schema

from docuboto.core.local_time import end_of_local_day
from tests.workflow.integration.test_deadline_integration import _semaforos
from tests.workflow.integration.test_estado_radicado_integration import (
    DEP_ARC,
    DEP_JUR,
    _assign,
    _paso,
    _radicado,
    _user,
    ctx,
)
from workflow.services.workflow_service import WorkflowService
from workflow.workers.document_consumer import alinear_vencimiento

pytestmark = pytest.mark.integration

__all__ = ["ctx"]

VENCE = date(2026, 3, 11)
BACKFILL = Path(__file__).resolve().parents[3] / "migrations/tenant/440_flow_steps_due_backfill.sql"


async def _con_plazo(
    conn: asyncpg.Connection, vence: date | None = VENCE, status: str = "registered"
) -> uuid.UUID:
    rid = await _radicado(conn, status)
    await conn.execute("UPDATE radicados SET due_date = $2 WHERE id = $1", rid, vence)
    return rid


async def _activo(conn: asyncpg.Connection, rid: uuid.UUID) -> tuple[datetime | None, str | None]:
    r = await conn.fetchrow(
        "SELECT due_at, doc_type FROM flow_steps WHERE radicado_id = $1 "
        "AND status IN ('pending', 'in_progress')",
        rid,
    )
    return r["due_at"], r["doc_type"]


# --- herencia -------------------------------------------------------------------


async def test_asignar_trasladar_devolver_y_revertir_conservan_plazo_y_tipo(ctx: Any) -> None:
    svc, conn, _ = ctx
    rid = await _con_plazo(conn)
    u1, u2 = await _user(conn, DEP_JUR[0]), await _user(conn, DEP_ARC[0])
    esperado = (end_of_local_day(VENCE), "E")

    await svc.assign(_assign(rid, DEP_JUR[1], u1), u1)
    assert await _activo(conn, rid) == esperado
    await svc.transfer(_assign(rid, DEP_ARC[1], u2, action="transfer"), u1)
    assert await _activo(conn, rid) == esperado
    await svc.devolver(rid, to_dept=DEP_JUR[1], causal="DEV-DEP", comentario=None, actor=u2)
    assert await _activo(conn, rid) == esperado

    # Un paso anterior a esta corrección, que quedó cerrado sin plazo ni tipo.
    await conn.execute(
        "UPDATE flow_steps SET due_at = NULL, doc_type = NULL WHERE radicado_id = $1 "
        "AND step_number = 2",
        rid,
    )
    await svc.rollback(rid, u1, motivo="Devuelto por error")
    assert await _activo(conn, rid) == esperado


async def test_la_fecha_propia_del_paso_gana_y_la_devolucion_no_la_arrastra(ctx: Any) -> None:
    svc, conn, _ = ctx
    rid, u1 = await _con_plazo(conn), await _user(conn, DEP_JUR[0])
    propia = datetime(2026, 3, 4, 12, tzinfo=UTC)
    await svc.assign(_assign(rid, DEP_JUR[1], u1, due_at=propia, doc_type="I"), u1)
    assert await _activo(conn, rid) == (propia, "I")

    await svc.devolver(rid, to_dept=DEP_ARC[1], causal="DEV-DEP", comentario=None, actor=u1)
    assert await _activo(conn, rid) == (end_of_local_day(VENCE), "E")


async def test_sin_plazo_en_el_radicado_el_paso_tampoco_tiene(ctx: Any) -> None:
    svc, conn, _ = ctx
    rid, u1 = await _con_plazo(conn, None), await _user(conn, DEP_JUR[0])
    await svc.assign(_assign(rid, DEP_JUR[1], u1), u1)
    assert await _activo(conn, rid) == (None, "E")


async def test_la_migracion_rellena_solo_los_pasos_activos_de_radicados_vivos(ctx: Any) -> None:
    _, conn, _ = ctx
    vivo, propio, cerrado, terminal = [
        await _con_plazo(conn, status=s) for s in ("distributed", "distributed", "distributed", "closed")
    ]
    fecha = datetime(2026, 1, 2, tzinfo=UTC)
    for rid, estado in ((vivo, "pending"), (propio, "in_progress"), (cerrado, "completed"), (terminal, "pending")):
        await _paso(conn, rid, 1, estado)
    await conn.execute("UPDATE flow_steps SET due_at = $2 WHERE radicado_id = $1", propio, fecha)

    await conn.execute(BACKFILL.read_text(encoding="utf-8"))

    filas = {
        r["radicado_id"]: (r["due_at"], r["doc_type"])
        for r in await conn.fetch("SELECT radicado_id, due_at, doc_type FROM flow_steps")
    }
    assert filas == {
        vivo: (end_of_local_day(VENCE), "E"),
        propio: (fecha, "E"),
        cerrado: (None, None),
        terminal: (None, None),
    }


# --- orden de las bandejas ------------------------------------------------------


async def test_las_bandejas_van_por_vencimiento_y_paginan_sin_repetir(ctx: Any) -> None:
    svc, conn, _ = ctx
    u1 = await _user(conn, DEP_JUR[0])
    # El orden de creación es el contrario al esperado; dos comparten vencimiento.
    sin_plazo = await _con_plazo(conn, None)
    lejos = await _con_plazo(conn, VENCE + timedelta(days=30))
    empate_a, empate_b = await _con_plazo(conn), await _con_plazo(conn)
    vencido = await _con_plazo(conn, VENCE - timedelta(days=30))
    for rid in (sin_plazo, lejos, empate_a, empate_b, vencido):
        await svc.assign(_assign(rid, DEP_JUR[1], u1), u1)
    esperado = [vencido, empate_a, empate_b, lejos, sin_plazo]

    async def _paginas(listar: Any, **kw: Any) -> list[uuid.UUID]:
        ids = []
        for page in range(1, 6):
            pasos, total = await listar(assigned_to=None, page=page, size=1, user_id=u1, **kw)
            assert total == 5
            ids += [p.radicado_id for p in pasos]
        return ids

    assert await _paginas(svc.inbox, box="entrada") == esperado
    assert await _paginas(svc.list_pending) == esperado


# --- semáforo de lo terminado ---------------------------------------------------


@pytest.mark.parametrize("estado", ["closed", "anulado"])
async def test_un_radicado_terminado_no_tiene_semaforo_en_ninguna_pantalla(ctx: Any, estado: str) -> None:
    svc, conn, slug = ctx
    rid, u1 = await _con_plazo(conn, date(2020, 1, 2)), await _user(conn, DEP_JUR[0])
    await svc.assign(_assign(rid, DEP_JUR[1], u1), u1)
    assert [s["status"] for s in await _semaforos(svc, conn, slug, rid)] == ["red"] * 4

    await conn.execute("UPDATE flow_steps SET status = 'completed' WHERE radicado_id = $1", rid)
    # Un paso terminado de un radicado que sigue abierto conserva su semáforo.
    assert [s["status"] for s in await _semaforos(svc, conn, slug, rid)] == ["red"] * 4

    await conn.execute("UPDATE radicados SET status = $2 WHERE id = $1", rid, estado)
    assert await _semaforos(svc, conn, slug, rid) == [
        {"status": "none", "business_days_left": None}
    ] * 4


# --- barrido de vencidos --------------------------------------------------------


async def _avisos(conn: asyncpg.Connection) -> int:
    return await conn.fetchval(
        "SELECT count(*) FROM eventos WHERE sobre->>'event_type' = 'workflow.step.overdue'"
    )


async def test_contar_no_avisa_y_el_barrido_ve_el_plazo_heredado_una_sola_vez(ctx: Any) -> None:
    svc, conn, _ = ctx
    u1 = await _user(conn, DEP_JUR[0])
    rid = await _con_plazo(conn, date(2020, 1, 2))
    await svc.assign(_assign(rid, DEP_JUR[1], u1), u1)
    await svc.assign(_assign(await _con_plazo(conn, date(2999, 1, 2)), DEP_JUR[1], u1), u1)

    assert await svc.count_overdue() == 1
    assert await svc.count_overdue() == 1
    assert await _avisos(conn) == 0

    assert await svc.scan_overdue() == 1
    assert (await svc.count_overdue(), await svc.scan_overdue(), await _avisos(conn)) == (0, 0, 1)

    # Repetir la misma fecha no vuelve a avisar; una nueva que también vence, sí.
    await alinear_vencimiento(conn, {"id": rid, "due_date": "2020-01-02"})
    assert await svc.count_overdue() == 0
    await alinear_vencimiento(conn, {"id": rid, "due_date": "2020-02-03"})
    assert await svc.scan_overdue() == 1


async def test_dos_barridos_a_la_vez_no_avisan_dos_veces(ctx: Any, nueva_conexion: Any) -> None:
    svc, conn, slug = ctx
    u1 = await _user(conn, DEP_JUR[0])
    await svc.assign(_assign(await _con_plazo(conn, date(2020, 1, 2)), DEP_JUR[1], u1), u1)
    otra = await nueva_conexion()
    await otra.execute(f'SET search_path TO "{tenant_schema(slug)}"')

    async with conn.transaction():
        assert await svc.scan_overdue() == 1
        assert await WorkflowService(otra, slug).scan_overdue() == 0
    assert await WorkflowService(otra, slug).scan_overdue() == 0
    assert await _avisos(conn) == 1
