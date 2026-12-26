# OrpycaMCP — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
# Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
# Contacto: aurigadl@gmail.com
#
# Software libre: este archivo se distribuye bajo la Licencia Pública General
# Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
# conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
# SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.

"""El semáforo de plazos en días hábiles (ADR-057 §4, CR-001 contrato §4.1)."""

from __future__ import annotations

import json
from datetime import date
from unittest.mock import AsyncMock

import pytest

from tenant import api
from tenant.core.calendar import colombian_holidays
from tenant.core.deadline import (
    FINISHED_STATUSES,
    Deadline,
    DeadlineThresholds,
    deadline_status,
    parse_thresholds,
    running_due_date,
)

FESTIVOS = set(colombian_holidays(2026))
MIERCOLES = date(2026, 3, 4)


@pytest.mark.parametrize(
    ("hoy", "vence", "estado", "quedan"),
    [
        # Umbrales por defecto (5 y 3): cada frontera, por los dos lados.
        (MIERCOLES, date(2026, 3, 12), "green", 6),
        (MIERCOLES, date(2026, 3, 11), "yellow", 5),
        (MIERCOLES, date(2026, 3, 10), "yellow", 4),
        (MIERCOLES, date(2026, 3, 9), "orange", 3),
        (MIERCOLES, MIERCOLES, "orange", 0),  # el día del vencimiento no está vencido
        (MIERCOLES, date(2026, 3, 3), "red", -1),
        # Fin de semana: vencía el viernes y es sábado. Cero días hábiles, y vencido.
        (date(2026, 3, 7), date(2026, 3, 6), "red", 0),
        # Festivos: del viernes 20 al viernes 27 hay 7 días calendario y 4 hábiles (San José).
        (date(2026, 3, 20), date(2026, 3, 27), "yellow", 4),
        # Semana Santa: del lunes 30 al martes 7 de abril, 8 días calendario y 4 hábiles.
        (date(2026, 3, 30), date(2026, 4, 7), "yellow", 4),
        (MIERCOLES, None, "none", None),
    ],
)
def test_estado_del_plazo(hoy: date, vence: date | None, estado: str, quedan: int | None) -> None:
    assert deadline_status(
        vence, today=hoy, non_business=FESTIVOS, thresholds=DeadlineThresholds()
    ) == Deadline(status=estado, business_days_left=quedan)


@pytest.mark.parametrize("vence", [None, date(2026, 3, 3), date(2026, 3, 12)])
def test_suspendido_gana_a_cualquier_fecha(vence: date | None) -> None:
    """Suspender deja `due_date` en nulo (plan de brechas §5): no es «sin plazo»."""
    assert deadline_status(
        vence, today=MIERCOLES, non_business=set(), thresholds=DeadlineThresholds(), paused=True
    ) == Deadline(status="paused", business_days_left=None)


def test_los_umbrales_son_de_la_entidad() -> None:
    umbrales = DeadlineThresholds(yellow=10, orange=0)
    estados = [
        deadline_status(d, today=MIERCOLES, non_business=set(), thresholds=umbrales).status
        for d in (MIERCOLES, date(2026, 3, 5), date(2026, 3, 18), date(2026, 3, 19))
    ]
    assert estados == ["orange", "yellow", "yellow", "green"]


@pytest.mark.parametrize(
    "valor",
    [
        None,
        "5",
        [5, 3],
        {},
        {"yellow": 5},
        {"yellow": 5, "orange": 3, "red": 1},
        {"yellow": 3, "orange": 3},
        {"yellow": 3, "orange": 5},
        {"yellow": 5, "orange": -1},
        {"yellow": 5.0, "orange": 3},
        {"yellow": True, "orange": False},
        {"yellow": 3651, "orange": 3},
    ],
)
def test_umbrales_invalidos(valor: object) -> None:
    assert parse_thresholds(valor) is None


def _conn(umbrales: object = None, festivos: tuple[date, ...] = ()) -> AsyncMock:
    conn = AsyncMock()
    conn.fetch.return_value = [{"fecha": d} for d in festivos]
    conn.fetchval.return_value = None if umbrales is None else json.dumps(umbrales)
    return conn


@pytest.mark.asyncio
async def test_sin_plazos_no_consulta_nada() -> None:
    conn = _conn()
    assert await api.load_deadlines(conn, [None, None]) == {None: Deadline(status="none")}
    conn.fetch.assert_not_awaited()
    conn.fetchval.assert_not_awaited()


@pytest.mark.asyncio
async def test_una_pagina_cuesta_dos_consultas(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(api, "local_today", lambda: MIERCOLES)
    conn = _conn({"yellow": 2, "orange": 1}, festivos=(date(2026, 3, 5),))
    vencido, viernes, lunes = date(2026, 2, 27), date(2026, 3, 6), date(2026, 3, 9)

    plazos = await api.load_deadlines(conn, [vencido, viernes, lunes, None, lunes])

    assert plazos[vencido] == Deadline(status="red", business_days_left=-3)
    assert plazos[viernes] == Deadline(status="orange", business_days_left=1)
    assert plazos[lunes] == Deadline(status="yellow", business_days_left=2)
    assert plazos[None].status == "none"
    assert conn.fetch.await_count == conn.fetchval.await_count == 1
    # El calendario se pide desde el vencido más antiguo hasta el último plazo.
    assert conn.fetch.await_args.args[1:] == (vencido, lunes)


@pytest.mark.asyncio
@pytest.mark.parametrize("valor", [None, "roto", {"yellow": 1, "orange": 9}])
async def test_sin_umbrales_validos_rigen_los_del_procedimiento(
    monkeypatch: pytest.MonkeyPatch, valor: object
) -> None:
    monkeypatch.setattr(api, "local_today", lambda: MIERCOLES)
    vence = date(2026, 3, 11)
    assert (await api.load_deadlines(_conn(valor), [vence]))[vence].status == "yellow"


def test_un_radicado_terminado_ya_no_corre_contra_su_plazo() -> None:
    from workflow.services.estado_radicado import ESTADOS_TERMINALES

    vence = date(2026, 3, 11)
    # La misma lista en los dos dominios: tenant no puede importar de workflow.
    assert FINISHED_STATUSES == ESTADOS_TERMINALES
    assert running_due_date(vence, "in_progress") == vence
    assert {running_due_date(vence, s) for s in FINISHED_STATUSES} == {None}
