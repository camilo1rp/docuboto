# OrpycaMCP — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
# Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
# Contacto: aurigadl@gmail.com
#
# Software libre: este archivo se distribuye bajo la Licencia Pública General
# Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
# conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
# SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.


"""Instrumentos archivísticos publicados (ADR-055 §1).

**Públicos y sin autenticar**, sin ALTCHA: es publicación, no un formulario. Es una
obligación legal (Ley 1712/2014 arts. 9 y 13; Decreto 1080/2015 art. 2.8.2.5.8), así que,
como el índice de clasificados, no cuelga de `public_interop_enabled`.

* `GET /{tenant}`: índice de lo publicado.
* `GET /{tenant}/ccd` (`.csv`, `.xml`): el cuadro de clasificación, derivado (ADR-040). Es el
  que responde al art. 13 y el que un ciudadano puede enlazar.
* `GET /{tenant}/trd/{code}` y `/tvd/{code}`: una serie o agrupación en su versión vigente.
* `GET /{tenant}/pinar`: el PINAR que rige.

**Solo lo que rige.** Un borrador, una versión aprobada sin convalidar, una devuelta o una
derogada no se publican; un PINAR en borrador o cerrado tampoco.

**Sin oráculo de entidades.** El tenant va en la ruta y `_tenant_operativo` decide si se
sirve: una entidad inexistente responde lo mismo que una que no ha publicado nada (el índice
vacío, o `404 instrument_not_published`).
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime
from typing import Literal

import asyncpg
from fastapi import APIRouter, Depends, HTTPException, Response, status
from orpycamcp_common.database import get_vetted_conn as get_db_conn

from archive.routers.public_eliminacion import _tenant_operativo
from archive.schemas.archive import CuadroClasificacionResponse
from archive.schemas.public_instruments import (
    InstrumentIndex,
    PublicEntity,
    PublicPinar,
    PublicSeries,
    PublicTca,
)
from archive.services.public_instruments_service import (
    InstrumentsUnavailableError,
    PublicInstrumentsService,
    ccd_csv,
    ccd_xml,
)
from tenant import api as tenant_api

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1/public/archive/instruments", tags=["public"])

# Una foto del instrumento en este momento: una copia cacheada seguiría publicando
# una versión ya derogada.
_NO_STORE = {"Cache-Control": "no-store"}


def _no_publicado() -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_404_NOT_FOUND,
        detail={
            "error": "instrument_not_published",
            "detail": "La entidad no tiene publicado ese instrumento",
            "status": 404,
        },
    )


def _no_disponible(exc: Exception) -> HTTPException:
    logger.warning("instrumentos publicados no disponibles: %s", exc)
    return HTTPException(
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        detail={
            "error": "instruments_unavailable",
            "detail": "Los instrumentos no se pueden consultar en este momento; reintente",
            "status": 503,
        },
    )


async def _ccd_o_404(conn: asyncpg.Connection, tenant: str) -> CuadroClasificacionResponse:
    if not await _tenant_operativo(conn, tenant):
        raise _no_publicado()
    cuadro = await PublicInstrumentsService(conn, tenant).ccd()
    if cuadro is None:
        raise _no_publicado()
    return cuadro


@router.get(
    "/{tenant}",
    response_model=InstrumentIndex,
    summary="Índice de los instrumentos archivísticos publicados (público, sin autenticar)",
)
async def instrument_index(
    tenant: str, response: Response, conn: asyncpg.Connection = Depends(get_db_conn)
) -> InstrumentIndex:
    response.headers.update(_NO_STORE)
    if not await _tenant_operativo(conn, tenant):
        return InstrumentIndex(entity=PublicEntity(), instruments=[], generated_at=datetime.now(tz=UTC))
    try:
        return await PublicInstrumentsService(conn, tenant).index()
    except InstrumentsUnavailableError as exc:
        raise _no_disponible(exc) from exc


# Los formatos van ANTES que `/ccd` solo por legibilidad: son segmentos literales distintos.
@router.get(
    "/{tenant}/ccd.csv",
    summary="Cuadro de clasificación documental, en CSV (público)",
)
async def ccd_as_csv(tenant: str, conn: asyncpg.Connection = Depends(get_db_conn)) -> Response:
    cuadro = await _ccd_o_404(conn, tenant)
    return Response(
        content=ccd_csv(cuadro),
        media_type="text/csv",
        headers={"Content-Disposition": "attachment; filename=ccd.csv", **_NO_STORE},
    )


@router.get(
    "/{tenant}/ccd.xml",
    summary="Cuadro de clasificación documental, en XML (público)",
)
async def ccd_as_xml(tenant: str, conn: asyncpg.Connection = Depends(get_db_conn)) -> Response:
    cuadro = await _ccd_o_404(conn, tenant)
    return Response(content=ccd_xml(cuadro), media_type="application/xml", headers=_NO_STORE)


@router.get(
    "/{tenant}/ccd",
    response_model=CuadroClasificacionResponse,
    summary="Cuadro de clasificación documental (Ley 1712 art. 13; público, sin autenticar)",
)
async def ccd(
    tenant: str, response: Response, conn: asyncpg.Connection = Depends(get_db_conn)
) -> CuadroClasificacionResponse:
    response.headers.update(_NO_STORE)
    return await _ccd_o_404(conn, tenant)


async def _serie(
    conn: asyncpg.Connection, tenant: str, kind: Literal["TRD", "TVD"], code: str
) -> PublicSeries:
    if not await _tenant_operativo(conn, tenant):
        raise _no_publicado()
    serie = await PublicInstrumentsService(conn, tenant).series(kind, code)
    if serie is None:
        raise _no_publicado()
    return serie


@router.get(
    "/{tenant}/trd/{code}",
    response_model=PublicSeries,
    summary="Una serie de la TRD convalidada, en su versión vigente (público)",
)
async def trd_series(
    tenant: str, code: str, response: Response, conn: asyncpg.Connection = Depends(get_db_conn)
) -> PublicSeries:
    response.headers.update(_NO_STORE)
    return await _serie(conn, tenant, "TRD", code)


@router.get(
    "/{tenant}/tvd/{code}",
    response_model=PublicSeries,
    summary="Una agrupación de la TVD convalidada, en su versión vigente (público)",
)
async def tvd_grouping(
    tenant: str, code: str, response: Response, conn: asyncpg.Connection = Depends(get_db_conn)
) -> PublicSeries:
    response.headers.update(_NO_STORE)
    return await _serie(conn, tenant, "TVD", code)


@router.get(
    "/{tenant}/tca",
    response_model=PublicTca,
    summary="La tabla de control de acceso (TCA) de lo que rige (ADR-055 §2; público)",
)
async def tca(tenant: str, response: Response, conn: asyncpg.Connection = Depends(get_db_conn)) -> PublicTca:
    response.headers.update(_NO_STORE)
    if not await _tenant_operativo(conn, tenant):
        raise _no_publicado()
    tabla = await PublicInstrumentsService(conn, tenant).tca()
    if tabla is None:
        raise _no_publicado()
    return tabla


@router.get(
    "/{tenant}/pinar",
    response_model=PublicPinar,
    summary="El PINAR que rige (Decreto 1080/2015 art. 2.8.2.5.8; público)",
)
async def pinar(
    tenant: str, response: Response, conn: asyncpg.Connection = Depends(get_db_conn)
) -> PublicPinar:
    response.headers.update(_NO_STORE)
    if not await _tenant_operativo(conn, tenant):
        raise _no_publicado()
    try:
        plan = await PublicInstrumentsService(conn, tenant).pinar()
    except tenant_api.TenantUnavailableError as exc:
        raise _no_disponible(exc) from exc
    if plan is None:
        raise _no_publicado()
    return plan
