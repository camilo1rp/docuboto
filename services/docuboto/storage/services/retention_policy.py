# OrpycaMCP — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
# Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
# Contacto: aurigadl@gmail.com
#
# Software libre: este archivo se distribuye bajo la Licencia Pública General
# Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
# conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
# SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.

"""
Validación de la retención de un sello (ADR-050): el piso y el techo de seguridad
que toda fecha de retención respeta antes de llegar al almacén.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from docuboto.config import storage as settings


class InvalidRetentionError(Exception):
    """``retain_until`` ausente, no futuro, o fuera de los límites configurados."""


def validate_retain_until(retain_until: datetime) -> None:
    now = datetime.now(tz=UTC)
    if retain_until <= now:
        raise InvalidRetentionError("retain_until debe ser una fecha futura")
    # Años CALENDARIO, igual que `RetentionMixin`: con 365 días por año, la retención
    # máxima legítima (p. ej. el acta de eliminación, 100 años) caía fuera por los bisiestos.
    anios = settings.preservation_max_retention_years
    try:
        max_dt = now.replace(year=now.year + anios)
    except ValueError:  # 29 de febrero
        max_dt = now.replace(month=2, day=28, year=now.year + anios)
    max_dt += timedelta(days=1)
    if retain_until > max_dt:
        raise InvalidRetentionError(
            f"retain_until excede el máximo configurado "
            f"({settings.preservation_max_retention_years} años)"
        )
    min_dt = now + timedelta(days=settings.preservation_min_retention_days)
    if retain_until < min_dt:
        raise InvalidRetentionError(
            "retain_until implica menos de "
            f"{settings.preservation_min_retention_days} días de retención "
            "(piso de seguridad del sellado)"
        )
