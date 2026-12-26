# OrpycaMCP — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
# Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
# Contacto: aurigadl@gmail.com
#
# Software libre: este archivo se distribuye bajo la Licencia Pública General
# Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
# conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
# SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.

"""El semáforo de un plazo, en días hábiles (ADR-057 §4, SG-GD-PRO-02).

Módulo PURO (sin BD). Es la única regla de color del sistema: document y workflow
la piden por `tenant.api.load_deadlines` y ninguna pantalla la recalcula.
"""

from __future__ import annotations

from datetime import date
from typing import Any, Literal, NamedTuple

from pydantic import BaseModel

from tenant.core.calendar import business_days_between

#: Clave del parámetro de entidad (`sgd_param_admin`).
THRESHOLDS_PARAM = "deadline_thresholds"

#: Tope de un umbral: el mismo de `calculate_due_date`.
_MAX_THRESHOLD = 3650


class DeadlineThresholds(NamedTuple):
    """Días hábiles que quedan, o menos, para cada color."""

    yellow: int = 5
    orange: int = 3


class Deadline(BaseModel):
    """`red` es «pasó la fecha»; el día del vencimiento todavía es `orange`.

    `business_days_left` es negativo si el plazo venció, y nulo sin plazo o suspendido.
    """

    status: Literal["green", "yellow", "orange", "red", "paused", "none"]
    business_days_left: int | None = None


NO_DEADLINE = Deadline(status="none")

#: Un radicado en estos estados ya no corre contra ningún plazo.
FINISHED_STATUSES = frozenset({"closed", "anulado"})


def running_due_date(due_date: date | None, radicado_status: str) -> date | None:
    """El vencimiento que todavía corre: ninguno si el radicado está cerrado o anulado.

    Si se cerró fuera de plazo lo dice el asiento de `finalizar` (`fuera_de_plazo`).
    """
    return None if radicado_status in FINISHED_STATUSES else due_date


def parse_thresholds(value: Any) -> DeadlineThresholds | None:
    """`{"yellow": n, "orange": m}` con ``0 <= m < n``, o `None` si no lo es."""
    if not isinstance(value, dict) or set(value) != {"yellow", "orange"}:
        return None
    yellow, orange = value["yellow"], value["orange"]
    # `type is int`: un booleano JSON también es `int` para isinstance.
    if type(yellow) is not int or type(orange) is not int:
        return None
    if not 0 <= orange < yellow <= _MAX_THRESHOLD:
        return None
    return DeadlineThresholds(yellow=yellow, orange=orange)


def deadline_status(
    due_date: date | None,
    *,
    today: date,
    non_business: set[date],
    thresholds: DeadlineThresholds,
    paused: bool = False,
) -> Deadline:
    """Estado del plazo que vence en ``due_date``, visto desde ``today``."""
    if paused:
        # Va primero: suspender deja `due_date` en nulo, y eso no es «sin plazo».
        return Deadline(status="paused")
    if due_date is None:
        return NO_DEADLINE
    left = business_days_between(today, due_date, non_business)
    if due_date < today:
        return Deadline(status="red", business_days_left=left)
    if left <= thresholds.orange:
        return Deadline(status="orange", business_days_left=left)
    if left <= thresholds.yellow:
        return Deadline(status="yellow", business_days_left=left)
    return Deadline(status="green", business_days_left=left)
