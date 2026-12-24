# OrpycaMCP — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
# Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
# Contacto: aurigadl@gmail.com
#
# Software libre: este archivo se distribuye bajo la Licencia Pública General
# Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
# conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
# SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.

"""The legal "today": the calendar day in Colombia, not in the server's clock.

Deadlines, the radicado year and every archive date rule (loans, TRD and
disposition deadlines, the publicity window) are decided in Colombia time
(UTC-5 all year). Containers run in UTC, and so do PostgreSQL sessions, so
`date.today()` and SQL `CURRENT_DATE` roll over at 19:00 Bogotá: a loan due
today showed as overdue for the last five hours of the day.

Code asks this module for the day and passes it into SQL as a parameter
(`$n::date`) instead of reading `CURRENT_DATE`. The zone is the deployment's
(`Settings.tz_radicacion`), not the process TZ or the database session TZ.
"""

from __future__ import annotations

import logging
from datetime import UTC, date, datetime, time, tzinfo
from zoneinfo import ZoneInfo

from docuboto.config import common as settings

logger = logging.getLogger(__name__)


def local_zone() -> tzinfo:
    """The deployment's legal time zone (`TZ_RADICACION`).

    An invalid name is a deployment error, not a document's: it must not take
    radicación down, so it falls back to UTC and logs it. What it must not do is
    fail silently with the wrong zone.
    """
    nombre = settings.tz_radicacion
    try:
        return ZoneInfo(nombre)
    except Exception:  # noqa: BLE001 — every invalid name is the same case
        logger.warning(
            "TZ_RADICACION=%r no es una zona horaria válida; se usa UTC. "
            "Las fechas legales se decidirán en UTC.",
            nombre,
        )
        return UTC


def local_now() -> datetime:
    """Current instant, aware, in the legal zone."""
    return datetime.now(tz=local_zone())


def local_today() -> date:
    """Today's calendar day in the legal zone."""
    return local_now().date()


def local_date(valor: datetime) -> date:
    """Calendar day of an instant in the legal zone (naive means UTC)."""
    if valor.tzinfo is None:
        valor = valor.replace(tzinfo=UTC)
    return valor.astimezone(local_zone()).date()


def end_of_local_day(day: date) -> datetime:
    """Last second of `day` in the legal zone.

    For a due date stored as an instant: midnight UTC would be the evening before.
    """
    return datetime.combine(day, time(23, 59, 59), tzinfo=local_zone())
