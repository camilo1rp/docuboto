# OrpycaMCP — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
# Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
# Contacto: aurigadl@gmail.com
#
# Software libre: este archivo se distribuye bajo la Licencia Pública General
# Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
# conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
# SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.

"""Tabla de control de acceso (TCA, ADR-055 §2).

Una entrada por versión de serie o subserie: la categoría de acceso que la entidad
declara para lo que la serie produce, con su causal del catálogo cerrado (Ley 1712
arts. 18 y 19, ADR-039), la norma que la sustenta y, si es reservada, su plazo.

Es contenido de la versión: solo se escribe en `borrador`, se convalida con la serie
y se copia a la versión siguiente. Es política declarada: el nivel de cada
expediente sigue decidiendo quién lo ve; la TCA se publica y entra al índice firmado.
"""

from __future__ import annotations

import re
import uuid
from typing import Any

import asyncpg
from fastapi import HTTPException, status
from orpycamcp_common import audit

from archive.repositories.archive_repository import ArchiveRepository
from archive.schemas.tca import ACCESS_CATEGORIES, TcaCause, TcaEntry, TcaUpsert
from document import api as document_api

_SERVICE = "archive-service"
_NORMA = re.compile(document_api.LEGAL_NORM_PATTERN)


def _http(code: int, error: str, detail: str) -> HTTPException:
    return HTTPException(status_code=code, detail={"error": error, "detail": detail, "status": code})


def _invalida(detail: str) -> HTTPException:
    return _http(status.HTTP_422_UNPROCESSABLE_ENTITY, "tca_invalida", detail)


def validate(payload: TcaUpsert) -> TcaUpsert:
    """La coherencia que también exige el CHECK, con un mensaje que se puede leer."""
    nivel = payload.access_level
    if nivel == 1:
        if payload.reserve_cause or payload.legal_norm or payload.reserve_term_months:
            raise _invalida("La información pública no lleva causal, norma ni plazo.")
        return payload
    norma = (payload.legal_norm or "").strip()
    if not norma or not _NORMA.match(norma) or not re.search(r"[0-9]", norma):
        raise _invalida(
            "Indique la norma que sustenta la clasificación o la reserva como una cita "
            "(por ejemplo «Ley 1581 de 2012 art. 5»): empieza por Ley, Decreto, Acuerdo, "
            "Resolución, Código, Decreto-Ley o Constitución Política y lleva su número."
        )
    causal = document_api.reserve_cause_catalog().get(payload.reserve_cause or "")
    if causal is None or causal["nivel"] != nivel:
        articulo = "18 (clasificada)" if nivel == 3 else "19 (reservada)"
        raise _invalida(f"La causal debe ser una del art. {articulo} de la Ley 1712 de 2014.")
    if nivel == 3 and payload.reserve_term_months is not None:
        raise _invalida(
            "La información clasificada (art. 18) no tiene plazo: se mantiene mientras subsista el derecho."
        )
    if nivel == 2 and payload.reserve_term_months is None:
        raise _invalida("La información reservada (art. 19) lleva plazo, de 1 a 180 meses (art. 22).")
    return payload.model_copy(update={"legal_norm": norma})


def to_entry(row: dict[str, Any]) -> TcaEntry:
    causa = None
    if row["reserve_cause"]:
        c = document_api.reserve_cause_catalog()[row["reserve_cause"]]
        causa = TcaCause(
            code=c["codigo"], article=c["articulo"], literal=c["literal"], description=c["descripcion"]
        )
    return TcaEntry(
        serie_id=row["trd_serie_id"],
        access_level=row["access_level"],
        access_category=ACCESS_CATEGORIES[row["access_level"]],
        reserve_cause=causa,
        legal_norm=row["legal_norm"],
        reserve_term_months=row["reserve_term_months"],
        updated_at=row["updated_at"],
    )


class TcaService:
    def __init__(self, conn: asyncpg.Connection, tenant_slug: str) -> None:
        self._conn = conn
        self._tenant_slug = tenant_slug
        self._repo = ArchiveRepository(conn, tenant_slug)

    async def _serie(self, serie_id: uuid.UUID, *, para_escribir: bool) -> Any:
        serie = await self._repo.get_trd_serie_by_id(serie_id)
        if serie is None:
            raise _http(status.HTTP_404_NOT_FOUND, "trd_serie_not_found", "No existe la serie TRD indicada")
        if para_escribir and serie.estado != "borrador":
            raise _http(
                status.HTTP_409_CONFLICT,
                "trd_version_inmutable",
                f"La versión {serie.version} del código «{serie.code}» está en estado "
                f"«{serie.estado}»: su TCA es contenido de la versión y solo se edita en "
                f"borrador. Abra una versión nueva (POST /api/v1/trd/{serie.code}/versiones).",
            )
        return serie

    async def get(self, serie_id: uuid.UUID) -> TcaEntry | None:
        await self._serie(serie_id, para_escribir=False)
        row = await self._repo.get_tca(serie_id)
        return to_entry(row) if row else None

    async def put(self, serie_id: uuid.UUID, payload: TcaUpsert, actor: uuid.UUID | None) -> TcaEntry:
        datos = validate(payload)
        async with self._conn.transaction():
            serie = await self._serie(serie_id, para_escribir=True)
            row = await self._repo.upsert_tca(
                serie_id,
                access_level=datos.access_level,
                reserve_cause=datos.reserve_cause,
                legal_norm=datos.legal_norm,
                reserve_term_months=datos.reserve_term_months,
            )
            await audit.append(
                self._conn,
                tenant_slug=self._tenant_slug,
                service=_SERVICE,
                action="archive.tca_updated",
                object_type="trd_serie",
                object_ref=serie.code,
                actor=str(actor) if actor else None,
                canal=audit.CANAL_PETICION,
                payload={
                    "version": serie.version,
                    "access_level": datos.access_level,
                    "reserve_cause": datos.reserve_cause,
                    "reserve_term_months": datos.reserve_term_months,
                },
            )
        return to_entry(row)

    async def delete(self, serie_id: uuid.UUID, actor: uuid.UUID | None) -> None:
        async with self._conn.transaction():
            serie = await self._serie(serie_id, para_escribir=True)
            if not await self._repo.delete_tca(serie_id):
                raise _http(status.HTTP_404_NOT_FOUND, "tca_not_found", "La serie no tiene TCA declarada")
            await audit.append(
                self._conn,
                tenant_slug=self._tenant_slug,
                service=_SERVICE,
                action="archive.tca_removed",
                object_type="trd_serie",
                object_ref=serie.code,
                actor=str(actor) if actor else None,
                canal=audit.CANAL_PETICION,
                payload={"version": serie.version},
            )
