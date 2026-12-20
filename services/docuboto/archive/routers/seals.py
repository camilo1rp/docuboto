# OrpycaMCP — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
# Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
# Contacto: aurigadl@gmail.com
#
# Software libre: este archivo se distribuye bajo la Licencia Pública General
# Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
# conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
# SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.

"""La pantalla de sellos (ADR-050 PR 2b-3).

Gate: ``USUA_PERM_ADMIN`` a nivel 3, el de la administración de archivo y de los
sellos de archivo (C-6): cruza todos los expedientes, transferencias y lotes de la
entidad. Las filas no se ocultan por nivel; se recorta lo que identifica un
expediente reservado (ver :mod:`archive.schemas.seals`).
"""

from __future__ import annotations

import uuid
from typing import Annotated, Literal

import asyncpg
from fastapi import APIRouter, Depends, Header, HTTPException, Query, Response, status
from orpycamcp_common.clearance import require_vetted_permission as require_permission
from orpycamcp_common.database import get_vetted_conn as get_db_conn

from archive.core.actor import Actor, require_actor
from archive.schemas.seals import (
    SealListItem,
    SealRequestItem,
    SealRequestRetry,
    SealRequestRetryResponse,
    SealRetryResponse,
    SealsSummary,
)
from archive.services.seal_admin_service import SealAdminService

router = APIRouter(
    prefix="/api/v1/seals",
    tags=["seals"],
    dependencies=[Depends(require_permission("USUA_PERM_ADMIN", min_crud=3))],
)


def _require_tenant(x_tenant_slug: str | None = Header(default=None)) -> str:
    if not x_tenant_slug:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={
                "error": "missing_tenant",
                "detail": "Falta la cabecera X-Tenant-Slug",
                "status": 400,
            },
        )
    return x_tenant_slug


@router.get("", response_model=list[SealListItem], summary="Sellos de la entidad (ADR-050)")
async def list_seals(
    response: Response,
    seal_status: Annotated[
        Literal["pending", "sealed", "all"], Query(alias="status", description="`all` = sin filtro.")
    ] = "pending",
    page: Annotated[int, Query(ge=1)] = 1,
    size: Annotated[int, Query(ge=1, le=100)] = 20,
    tenant_slug: str = Depends(_require_tenant),
    actor: Actor = Depends(require_actor),
    conn: asyncpg.Connection = Depends(get_db_conn),
) -> list[SealListItem]:
    """Los pendientes más antiguos primero, después los sellados más recientes.
    ``X-Total-Count`` sale del mismo filtro que las filas."""
    filas, total = await SealAdminService(conn, tenant_slug).list_seals(
        actor, status_filter=None if seal_status == "all" else seal_status, page=page, size=size
    )
    response.headers["X-Total-Count"] = str(total)
    return [SealListItem.model_validate(f) for f in filas]


@router.get("/summary", response_model=SealsSummary, summary="Recuentos de sellos y peticiones")
async def seals_summary(
    tenant_slug: str = Depends(_require_tenant),
    actor: Actor = Depends(require_actor),
    conn: asyncpg.Connection = Depends(get_db_conn),
) -> SealsSummary:
    return SealsSummary(**await SealAdminService(conn, tenant_slug).summary(actor))


@router.get(
    "/requests",
    response_model=list[SealRequestItem],
    summary="Peticiones de sello que archive aún no registró",
)
async def list_seal_requests(
    response: Response,
    exhausted: Annotated[bool, Query(description="Solo las agotadas.")] = False,
    page: Annotated[int, Query(ge=1)] = 1,
    size: Annotated[int, Query(ge=1, le=100)] = 20,
    tenant_slug: str = Depends(_require_tenant),
    actor: Actor = Depends(require_actor),
    conn: asyncpg.Connection = Depends(get_db_conn),
) -> list[SealRequestItem]:
    """Primero las agotadas (ninguna barrida vuelve a tomarlas), luego las que más
    han fallado. ``X-Total-Count`` sale del mismo filtro que las filas."""
    filas, total = await SealAdminService(conn, tenant_slug).list_requests(
        actor, only_exhausted=exhausted, page=page, size=size
    )
    response.headers["X-Total-Count"] = str(total)
    return [SealRequestItem.model_validate(f) for f in filas]


@router.post(
    "/requests/retry",
    response_model=SealRequestRetryResponse,
    summary="Reintento manual de una petición de sello (agotada o en espera)",
)
async def retry_seal_request(
    payload: SealRequestRetry,
    tenant_slug: str = Depends(_require_tenant),
    actor: Actor = Depends(require_actor),
    conn: asyncpg.Connection = Depends(get_db_conn),
) -> SealRequestRetryResponse:
    """Devuelve la petición al principio del backoff (asiento
    ``archive.seal_request_retried``) y la repite ahora. ``result`` dice cómo salió;
    si vuelve a fallar, la barrida la sigue intentando. 404 si no hay una petición
    sin registrar con esa clave."""
    resultado = await SealAdminService(conn, tenant_slug).retry_request(
        actor, payload.event, payload.request_id
    )
    return SealRequestRetryResponse(
        event=payload.event, request_id=payload.request_id, result=resultado
    )


@router.post(
    "/{seal_id}/retry",
    response_model=SealRetryResponse,
    summary="Adelanta a ahora el siguiente intento de un sello pendiente",
)
async def retry_seal(
    seal_id: uuid.UUID,
    tenant_slug: str = Depends(_require_tenant),
    actor: Actor = Depends(require_actor),
    conn: asyncpg.Connection = Depends(get_db_conn),
) -> SealRetryResponse:
    """Declarada la ÚLTIMA: ``/{seal_id}`` atraparía ``/requests/retry``.

    El bucle ``seal-pending`` lo toma en su próxima pasada (segundos). No sella
    aquí: el bucle es el único que firma el manifiesto. 404 si el sello no existe o
    ya está sellado."""
    await SealAdminService(conn, tenant_slug).retry_seal(actor, seal_id)
    return SealRetryResponse(id=seal_id, scheduled=True)
