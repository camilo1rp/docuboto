# OrpycaMCP — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
# Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
# Contacto: aurigadl@gmail.com
#
# Software libre: este archivo se distribuye bajo la Licencia Pública General
# Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
# conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
# SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.

"""Un radicado tiene un solo semáforo (ADR-057 §4), contra Postgres real.

El plazo vive dos veces: una fecha en `radicados.due_date` y un instante en
`flow_steps.due_at`. Bandeja, Tablero, detalle y búsqueda tienen que coincidir.
"""

from __future__ import annotations

import json
import uuid
from datetime import date
from typing import Any

import pytest

from document.services.document_service import DocumentService
from document.services.search_service import search_radicados
from tests.workflow.integration.test_estado_radicado_integration import (
    DEP_JUR,
    _assign,
    _radicado,
    _user,
    ctx,
)
from workflow.services.distribution import _due_at
from workflow.workers.document_consumer import alinear_vencimiento

pytestmark = pytest.mark.integration

__all__ = ["ctx"]

HOY = date(2026, 3, 4)


async def _semaforos(svc: Any, conn: Any, slug: str, rid: uuid.UUID) -> list[dict[str, Any]]:
    """El del paso, el del detalle, el de la lista y el de la búsqueda."""
    docs = DocumentService(conn, slug)
    lista, _ = await docs.list(doc_type=None, status=None, max_clearance=3, page=1, size=50)
    _, hits = await search_radicados(conn, tenant_slug=slug, caller_id=None, canal="system")
    return [
        (await svc.get_history(rid)).steps[-1].deadline.model_dump(),
        (await docs.get_by_id(rid)).deadline.model_dump(),
        next(d for d in lista if d.id == rid).deadline.model_dump(),
        next(h for h in hits if h.id == rid).deadline.model_dump(),
    ]


async def test_paso_detalle_lista_y_busqueda_dicen_lo_mismo(
    ctx: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    svc, conn, slug = ctx
    monkeypatch.setattr("tenant.api.local_today", lambda: HOY)
    rid, actor = await _radicado(conn), await _user(conn)
    vence = date(2026, 3, 11)
    await conn.execute("UPDATE radicados SET due_date = $2 WHERE id = $1", rid, vence)
    # Como lo crea el reparto automático a partir del evento de radicación.
    await svc.assign(
        _assign(rid, DEP_JUR[1], None, due_at=_due_at({"due_date": vence.isoformat()})), actor
    )

    # Los umbrales sembrados por la migración: 5 días hábiles es amarillo.
    assert await _semaforos(svc, conn, slug, rid) == [
        {"status": "yellow", "business_days_left": 5}
    ] * 4

    # Un día no hábil de la entidad acorta lo que queda.
    await conn.execute(
        "INSERT INTO non_business_days (fecha, descripcion, tipo, is_national) "
        "VALUES ('2026-03-05', 'Día cívico', 'especial', false), "
        "('2026-03-06', 'Día cívico', 'especial', false)"
    )
    assert await _semaforos(svc, conn, slug, rid) == [
        {"status": "orange", "business_days_left": 3}
    ] * 4

    # Los umbrales son de la entidad.
    await conn.execute(
        "UPDATE sgd_param_admin SET value = $1::jsonb WHERE key = 'deadline_thresholds'",
        json.dumps({"yellow": 2, "orange": 1}),
    )
    assert await _semaforos(svc, conn, slug, rid) == [
        {"status": "green", "business_days_left": 3}
    ] * 4

    # Corregir el vencimiento mueve los cuatro.
    await conn.execute("UPDATE radicados SET due_date = $2 WHERE id = $1", rid, date(2026, 3, 3))
    await alinear_vencimiento(conn, {"id": rid, "due_date": "2026-03-03"})
    assert await _semaforos(svc, conn, slug, rid) == [
        {"status": "red", "business_days_left": -1}
    ] * 4


async def test_sin_plazo_los_cuatro_dicen_none(ctx: Any) -> None:
    svc, conn, slug = ctx
    rid, actor = await _radicado(conn), await _user(conn)
    await svc.assign(_assign(rid, DEP_JUR[1], None), actor)
    assert await _semaforos(svc, conn, slug, rid) == [
        {"status": "none", "business_days_left": None}
    ] * 4
