# OrpycaMCP — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
# Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
# Contacto: aurigadl@gmail.com
#
# Software libre: este archivo se distribuye bajo la Licencia Pública General
# Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
# conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
# SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.

"""Lo que otros dominios piden a tenant: plazos, parámetros y organigrama.

Eran tres rutas que document llamaba por HTTP al mismo proceso. Las rutas
siguen (las usa el frontend); document llama aquí (ADR-047 §1).
Los nombres de las funciones son los que document ya inyecta como
`tenant_client` (`document.core.database.get_tenant_client`).
"""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator, Iterable
from contextlib import asynccontextmanager
from datetime import date, timedelta
from typing import Any

import asyncpg
from fastapi import HTTPException
from orpycamcp_common.database import acquire_tenant

from docuboto.core.local_time import local_today
from tenant.core.calendar import add_business_days
from tenant.core.deadline import (
    NO_DEADLINE,
    THRESHOLDS_PARAM,
    Deadline,
    DeadlineThresholds,
    deadline_status,
    parse_thresholds,
    running_due_date,
)
from tenant.repositories.config_repository import ConfigRepository
from tenant.repositories.dependencias_repository import DependenciaRepository
from tenant.repositories.pinar_repository import PinarRepository
from tenant.schemas.dependencias import DependenciaResponse

logger = logging.getLogger("tenant.api")

#: Sin festivos el plazo sale corto y nada más lo delata.
_NO_HOLIDAYS = (
    "La entidad %r no tiene festivos cargados para %s: sus plazos los cuentan como días "
    "hábiles. Cárguelos en Administración → Parámetros o con POST /api/v1/config/holidays/seed."
)

# Lo que usan document y workflow al responder un plazo.
__all__ = ["NO_DEADLINE", "Deadline", "running_due_date"]


class TenantUnavailableError(Exception):
    """No se pudo leer el calendario, los parámetros o el organigrama."""


@asynccontextmanager
async def _tenant_conn(tenant_slug: str) -> AsyncIterator[asyncpg.Connection]:
    try:
        async with acquire_tenant(tenant_slug) as conn:
            yield conn
    except (asyncpg.PostgresError, OSError, HTTPException) as exc:
        # `HTTPException`: slug inválido (`tenant_schema`), que tampoco es «sin datos».
        raise TenantUnavailableError(str(exc)) from exc


async def calculate_due_date(*, tenant_slug: str, from_date: date, business_days: int) -> date:
    """Vencimiento a `business_days` hábiles de `from_date`, con el calendario del tenant."""
    if not 0 <= business_days <= 3650:
        raise TenantUnavailableError(f"plazo fuera de rango: {business_days}")
    async with _tenant_conn(tenant_slug) as conn:
        # Ventana amplia para cubrir fines de semana y festivos del intervalo.
        window_end = from_date + timedelta(days=business_days * 2 + 60)
        repo = ConfigRepository(conn)
        non_business = await repo.non_business_dates(from_date, window_end)
        due = add_business_days(from_date, business_days, non_business)
        missing = await repo.years_without_holidays(range(from_date.year, due.year + 1))
    if missing:
        logger.warning(_NO_HOLIDAYS, tenant_slug, _years(missing))
    return due


def _years(years: list[int]) -> str:
    return ", ".join(map(str, years))


async def warn_missing_holidays(pool: asyncpg.Pool) -> None:
    """Al arrancar: avisa en el log de cada entidad sin festivos este año o el siguiente.

    Nunca impide el arranque: es un aviso, no una condición."""
    year = local_today().year
    try:
        async with pool.acquire() as conn:
            slugs = [r["slug"] for r in await conn.fetch("SELECT slug FROM public.tenants")]
    except (asyncpg.PostgresError, OSError):
        logger.warning("No se pudo comprobar el calendario de festivos", exc_info=True)
        return
    for slug in slugs:
        try:
            async with _tenant_conn(slug) as conn:
                missing = await ConfigRepository(conn).years_without_holidays((year, year + 1))
        except TenantUnavailableError:
            logger.warning("No se pudo comprobar el calendario de festivos de %r", slug)
            continue
        if missing:
            logger.warning(_NO_HOLIDAYS, slug, _years(missing))


async def load_deadlines(
    conn: asyncpg.Connection, due_dates: Iterable[date | None]
) -> dict[date | None, Deadline]:
    """El semáforo de cada vencimiento, con el calendario y los umbrales de la entidad.

    Recibe la conexión del llamante (con el `search_path` del tenant ya puesto) en vez
    de abrir otra: se llama en cada lista, y dos conexiones por petición agotan el pool.
    Una página entera cuesta dos consultas, y ninguna si nada en ella tiene plazo.
    """
    out: dict[date | None, Deadline] = {None: NO_DEADLINE}
    fechas = {d for d in due_dates if d is not None}
    if not fechas:
        return out
    hoy = local_today()
    repo = ConfigRepository(conn)
    non_business = await repo.non_business_dates(min(fechas | {hoy}), max(fechas | {hoy}))
    # Un valor que no se entiende no deja la bandeja sin colores: rige el del procedimiento.
    umbrales = parse_thresholds(await repo.get_param(THRESHOLDS_PARAM)) or DeadlineThresholds()
    for d in fechas:
        out[d] = deadline_status(d, today=hoy, non_business=non_business, thresholds=umbrales)
    return out


async def get_dependencia(*, tenant_slug: str, codigo: int) -> dict[str, Any] | None:
    """La dependencia por código (organigrama, E14), o `None` si no existe."""
    async with _tenant_conn(tenant_slug) as conn:
        row = await DependenciaRepository(conn).get_by_codigo(codigo)
    if row is None:
        return None
    return DependenciaResponse(**dict(row)).model_dump(mode="json")


async def get_params_strict(*, tenant_slug: str) -> dict[str, Any]:
    """Parámetros de la entidad (`sgd_param_admin`), **lanzando** ante un fallo.

    Para una política de tratamiento, «no se pudo leer» no es «no hay
    política» (B2, ADR-031): quien la lea responde 503.
    """
    async with _tenant_conn(tenant_slug) as conn:
        return await ConfigRepository(conn).get_params()


async def get_params(*, tenant_slug: str) -> dict[str, Any]:
    """Parámetros de la entidad; `{}` ante cualquier fallo, sin lanzar.

    La asimetría con `get_params_strict` es deliberada: del membrete depende
    que el oficio salga con el nombre de la entidad, no un vencimiento legal.
    Tumbar una radicación por eso sería peor que la falta, que la interfaz
    declara en `faltantes`.
    """
    try:
        return await get_params_strict(tenant_slug=tenant_slug)
    except TenantUnavailableError:
        logger.warning(
            "No se pudieron leer los parametros de la entidad %r: el documento "
            "se produce sin membrete y el campo se reporta como faltante.",
            tenant_slug,
        )
        return {}


async def published_pinar(*, tenant_slug: str) -> dict[str, Any] | None:
    """El PINAR que rige, con solo lo que se publica (ADR-055 §1), o `None` si no hay.

    Devuelve ya la lista blanca: ni ids, ni quién aprobó, ni el responsable o el recurso
    de cada proyecto (texto libre que puede nombrar a una persona), ni el seguimiento.
    Lanza `TenantUnavailableError` si no se puede leer: «no se pudo leer» no es «no hay».
    """
    async with _tenant_conn(tenant_slug) as conn:
        repo = PinarRepository(conn)
        plan = await repo.get_published_plan()
        if plan is None:
            return None
        objetivos = await repo.list_objetivos(plan["id"])
        proyectos = await repo.list_proyectos(plan["id"])
        instrumentos = await repo.list_instrumentos(plan["id"])
    objetivo_de = {o["id"]: o["descripcion"] for o in objetivos}
    return {
        "version": plan["version"],
        "valid_from": plan["vigencia_desde"],
        "valid_to": plan["vigencia_hasta"],
        "vision": plan["vision"],
        "administrative_act": plan["acto_administrativo"],
        "status": plan["estado"],
        "approved_at": plan["aprobado_at"],
        "objectives": [{"description": o["descripcion"], "order": o["orden"]} for o in objetivos],
        "projects": [
            {
                "name": p["nombre"],
                "goal": p["meta"],
                "indicator": p["indicador"],
                "start_date": p["fecha_inicio"],
                "end_date": p["fecha_fin"],
                "status": p["estado"],
                "progress_pct": p["avance_pct"],
                "objective": objetivo_de.get(p["objetivo_id"]),
            }
            for p in proyectos
        ],
        "instruments": [
            {"kind": i["tipo"], "ref": i["ref"], "description": i["descripcion"]}
            for i in instrumentos
        ],
    }
