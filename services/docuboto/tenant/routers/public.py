# OrpycaMCP — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
# Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
# Contacto: aurigadl@gmail.com
#
# Software libre: este archivo se distribuye bajo la Licencia Pública General
# Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
# conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
# SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.

"""Identidad de la entidad, sin sesión (CR-001 §4.4).

La leen la portada, el inicio de sesión y las páginas del ciudadano antes de que nadie
entre. Una entidad inexistente o sin aprovisionar responde el 404 neutro (ADR-035).
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

import asyncpg
from fastapi import APIRouter, HTTPException, Request, Response, status
from orpycamcp_common.tenant import entidad_publica, slug_valido, tenant_schema

from storage import api as storage_api
from tenant.core.entity_identity import (
    COLOR_PARAM,
    SHIELD_PARAM,
    http_url,
    is_valid_color,
    shield_version,
)
from tenant.repositories.config_repository import ConfigRepository
from tenant.schemas.public_entity import EntityIdentity

router = APIRouter(prefix="/api/v1/public", tags=["public"])


def _not_found() -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_404_NOT_FOUND,
        detail={"error": "not_found", "detail": "No encontrado", "status": 404},
    )


@asynccontextmanager
async def _public_conn(request: Request, slug: str) -> AsyncIterator[asyncpg.Connection]:
    """Conexión al schema de la entidad.

    No es una dependencia de FastAPI: esa retiene la conexión hasta responder, y el escudo
    pide otra para leer el archivo. En una ruta abierta eso agotaría el pool.
    """
    if not slug_valido(slug):
        raise _not_found()
    async with request.app.state.db_pool.acquire() as conn:
        try:
            exists = await entidad_publica(conn, slug)
        except Exception as exc:  # noqa: BLE001 — no poder saberlo se niega
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail={
                    "error": "tenant_estado_no_disponible",
                    "detail": "No se pudo comprobar el estado de la entidad.",
                    "status": 503,
                },
            ) from exc
        if not exists:
            raise _not_found()
        await conn.execute(f'SET search_path = "{tenant_schema(slug)}"')
        try:
            yield conn
        finally:
            await conn.execute("SET search_path = public")


def _file_id(value: Any) -> uuid.UUID | None:
    try:
        return uuid.UUID(value) if isinstance(value, str) else None
    except ValueError:
        return None


def shield_url(slug: str, file_id: uuid.UUID) -> str:
    return f"/api/v1/public/{slug}/entity/shield?v={shield_version(file_id)}"


@router.get(
    "/{tenant}/entity",
    response_model=EntityIdentity,
    summary="Nombre, contacto, color y escudo de la entidad (público, sin autenticar)",
)
async def entity_identity(tenant: str, request: Request, response: Response) -> EntityIdentity:
    async with _public_conn(request, tenant) as conn:
        params = await ConfigRepository(conn).get_params()
        registered_name = await conn.fetchval(
            "SELECT name FROM public.tenants WHERE slug = $1", tenant
        )

    def text(key: str) -> str | None:
        value = params.get(key)
        return (value.strip() or None) if isinstance(value, str) else None

    color = params.get(COLOR_PARAM)
    file_id = _file_id(params.get(SHIELD_PARAM))
    response.headers["Cache-Control"] = "no-store"
    return EntityIdentity(
        name=text("entidad_nombre") or registered_name,
        acronym=text("entidad_sigla"),
        tax_id=text("entidad_nit"),
        address=text("entidad_direccion"),
        phone=text("entidad_telefono"),
        email=text("entidad_email"),
        website=http_url(text("entidad_web")),
        opening_hours=text("entidad_horario"),
        color=color.lower() if is_valid_color(color) else None,
        shield_url=shield_url(tenant, file_id) if file_id else None,
    )


@router.get(
    "/{tenant}/entity/shield",
    response_class=Response,
    responses={200: {"content": {"image/png": {}}}},
    summary="Escudo de la entidad, en PNG (público, sin autenticar)",
)
async def entity_shield(tenant: str, request: Request) -> Response:
    async with _public_conn(request, tenant) as conn:
        file_id = _file_id(await ConfigRepository(conn).get_param(SHIELD_PARAM))
    if file_id is None:
        raise _not_found()
    headers = {"ETag": f'"{shield_version(file_id)}"', "Cache-Control": "public, max-age=86400"}
    if request.headers.get("if-none-match") == headers["ETag"]:
        return Response(status_code=status.HTTP_304_NOT_MODIFIED, headers=headers)
    try:
        data = await storage_api.read_object(tenant_slug=tenant, file_id=file_id)
    except storage_api.StorageError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={
                "error": "shield_unavailable",
                "detail": "El escudo no se puede leer en este momento; reintente",
                "status": 503,
            },
        ) from exc
    return Response(content=data, media_type="image/png", headers=headers)
