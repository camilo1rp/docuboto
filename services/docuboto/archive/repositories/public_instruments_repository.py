# OrpycaMCP — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
# Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
# Contacto: aurigadl@gmail.com
#
# Software libre: este archivo se distribuye bajo la Licencia Pública General
# Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
# conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
# SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.


"""Lecturas de los instrumentos publicados (ADR-055 §1). SQL crudo, solo lectura.

**Solo lo que rige.** Toda consulta de series ancla en `GOVERNING`: la versión
convalidada (o migrada) que no ha sido derogada, el mismo criterio que
`get_trd_serie_vigente_by_code` y que el índice único `ux_trd_series_vigente`. Un
borrador, una versión aprobada sin convalidar, una devuelta o una derogada no existen
para estas lecturas. Se lee por las vistas (`v_trd_series`, `v_tvd_agrupaciones`), así que
una ruta TRD nunca devuelve una agrupación TVD con el mismo código, ni al revés.
"""

from __future__ import annotations

import uuid
from typing import Any, Literal

import asyncpg
from orpycamcp_common.database import tenant_schema

GOVERNING = "s.estado IN ('convalidada', 'migrada') AND s.valid_to IS NULL"

_VIEWS: dict[str, str] = {"TRD": "v_trd_series", "TVD": "v_tvd_agrupaciones"}

_SERIES_COLS = (
    "s.id, s.code, s.name, s.description, s.version, s.estado, s.valid_from, "
    "s.acto_administrativo, s.fecha_convalidacion, s.instancia_convalidante, "
    "s.fecha_publicacion, s.archivo_gestion_years, s.archivo_central_years, s.disposition, "
    "s.fondo_nombre, s.fecha_extrema_inicial, s.fecha_extrema_final"
)


class PublicInstrumentsRepository:
    def __init__(self, conn: asyncpg.Connection, tenant_slug: str) -> None:
        self._conn = conn
        self._tenant_slug = tenant_slug

    async def _set_search_path(self) -> None:
        schema = tenant_schema(self._tenant_slug)  # valida + normaliza (fail-closed)
        await self._conn.execute(f'SET search_path TO "{schema}"')

    async def list_governing(self, kind: Literal["TRD", "TVD"]) -> list[asyncpg.Record]:
        """Series (o agrupaciones) raíz que rigen hoy, por código."""
        await self._set_search_path()
        return list(
            await self._conn.fetch(
                f"""
                SELECT s.code, s.name, s.version, s.acto_administrativo, s.fecha_convalidacion
                  FROM {_VIEWS[kind]} s
                 WHERE s.parent_id IS NULL AND {GOVERNING}
                 ORDER BY s.code
                """
            )
        )

    async def governing_tca(self) -> list[asyncpg.Record]:
        """Las entradas de la TCA (ADR-055 §2) de las series y subseries que rigen hoy.

        Lee la tabla y no una vista: la TCA abarca TRD y TVD a la vez, y las columnas
        que salen son solo las de la lista blanca de `PublicTcaEntry`.
        """
        await self._set_search_path()
        return list(
            await self._conn.fetch(
                f"""
                SELECT s.tipo_instrumento, s.code, s.name, s.version, p.code AS parent_code,
                       t.access_level, t.reserve_cause, t.legal_norm, t.reserve_term_months
                  FROM trd_series s
                  JOIN trd_series_tca t ON t.trd_serie_id = s.id
                  LEFT JOIN trd_series p ON p.id = s.parent_id
                 WHERE {GOVERNING}
                 ORDER BY s.tipo_instrumento, COALESCE(p.code, s.code), s.parent_id NULLS FIRST, s.code
                """
            )
        )

    async def get_governing(
        self, kind: Literal["TRD", "TVD"], code: str
    ) -> asyncpg.Record | None:
        await self._set_search_path()
        return await self._conn.fetchrow(
            f"""
            SELECT {_SERIES_COLS}
              FROM {_VIEWS[kind]} s
             WHERE s.code = $1 AND s.parent_id IS NULL AND {GOVERNING}
            """,
            code,
        )

    async def governing_children(
        self, kind: Literal["TRD", "TVD"], parent_code: str
    ) -> list[asyncpg.Record]:
        """Subseries vigentes de un código. Se agrupan por el CÓDIGO del padre, no por
        `parent_id`: éste apunta a la versión que era vigente cuando se crearon (mismo
        criterio que `cuadro_series`)."""
        await self._set_search_path()
        view = _VIEWS[kind]
        return list(
            await self._conn.fetch(
                f"""
                SELECT {_SERIES_COLS}
                  FROM {view} s JOIN {view} p ON p.id = s.parent_id
                 WHERE p.code = $1 AND {GOVERNING}
                 ORDER BY s.code
                """,
                parent_code,
            )
        )

    async def producers(self, serie_ids: list[uuid.UUID]) -> dict[uuid.UUID, list[dict[str, Any]]]:
        if not serie_ids:
            return {}
        await self._set_search_path()
        rows = await self._conn.fetch(
            """
            SELECT trd_serie_id, dependencia_codigo, dependencia_nombre
              FROM trd_serie_dependencia_productora
             WHERE trd_serie_id = ANY($1::uuid[])
             ORDER BY trd_serie_id, dependencia_codigo
            """,
            serie_ids,
        )
        out: dict[uuid.UUID, list[dict[str, Any]]] = {}
        for r in rows:
            out.setdefault(r["trd_serie_id"], []).append(
                {"code": r["dependencia_codigo"], "name": r["dependencia_nombre"]}
            )
        return out

    async def document_types(
        self, serie_ids: list[uuid.UUID]
    ) -> dict[uuid.UUID, list[dict[str, Any]]]:
        """Tipos documentales activos. Al convalidar la versión N+1 se re-apuntan a ella
        (`repoint_tipos_documentales`), así que se leen por el id de la versión vigente."""
        if not serie_ids:
            return {}
        await self._set_search_path()
        rows = await self._conn.fetch(
            """
            SELECT trd_serie_id, code, nombre
              FROM tipos_documentales
             WHERE trd_serie_id = ANY($1::uuid[]) AND activo
             ORDER BY trd_serie_id, code
            """,
            serie_ids,
        )
        out: dict[uuid.UUID, list[dict[str, Any]]] = {}
        for r in rows:
            out.setdefault(r["trd_serie_id"], []).append({"code": r["code"], "name": r["nombre"]})
        return out
