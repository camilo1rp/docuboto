# OrpycaMCP — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
# Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
# Contacto: aurigadl@gmail.com
#
# Software libre: este archivo se distribuye bajo la Licencia Pública General
# Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
# conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
# SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.


"""Composición de los instrumentos publicados (ADR-055 §1).

El CCD sale del mismo `get_cuadro_clasificacion` que la pantalla autenticada, sin
borradores y según lo convalidado: hay un solo cuadro, no uno público y otro interno. Lo
único que se le quita son los `avisos`, que son indicaciones para quien administra la TRD
(productora inactiva, entidad sin nombre), no parte del instrumento.
"""

from __future__ import annotations

import csv
import io
import xml.etree.ElementTree as ET
from datetime import UTC, datetime
from typing import Any, Literal

import asyncpg

from archive.core.params_entidad import leer_param
from archive.repositories.public_instruments_repository import PublicInstrumentsRepository
from archive.schemas.archive import CuadroClasificacionResponse, CuadroNodo, CuadroSerie
from archive.schemas.public_instruments import (
    InstrumentIndex,
    PublicEntity,
    PublicPinar,
    PublicSeries,
    PublicSubseries,
    PublicTca,
    PublicTcaCause,
    PublicTcaEntry,
    PublishedInstrument,
)
from archive.services.archive_service import ArchiveService
from document import api as document_api
from tenant import api as tenant_api

PREFIX = "/api/v1/public/archive/instruments"

_CATEGORIAS = {1: "publica", 2: "reservada", 3: "clasificada"}

#: Espacio de nombres del CCD en XML. Formato propio y versionado: si cambia, cambia el `v1`.
CCD_XML_NS = "urn:orpycamcp:ccd:v1"

CCD_CSV_COLUMNS = [
    "section_code",
    "section_name",
    "unit_code",
    "unit_name",
    "series_code",
    "series_name",
    "subseries_code",
    "subseries_name",
    "disposition",
    "management_years",
    "central_years",
]


class InstrumentsUnavailableError(Exception):
    """Una parte del índice no se pudo leer: se responde 503, no un índice incompleto."""


class PublicInstrumentsService:
    def __init__(self, conn: asyncpg.Connection, tenant_slug: str) -> None:
        self._conn = conn
        self._tenant_slug = tenant_slug
        self._repo = PublicInstrumentsRepository(conn, tenant_slug)

    async def _entity(self) -> PublicEntity:
        nombre = await leer_param(self._conn, "entidad_nombre")
        sigla = await leer_param(self._conn, "entidad_sigla")
        return PublicEntity(
            name=nombre if isinstance(nombre, str) else None,
            acronym=sigla if isinstance(sigla, str) else None,
        )

    async def index(self) -> InstrumentIndex:
        base = f"{PREFIX}/{self._tenant_slug}"
        trd = await self._repo.list_governing("TRD")
        tvd = await self._repo.list_governing("TVD")
        try:
            pinar = await tenant_api.published_pinar(tenant_slug=self._tenant_slug)
        except tenant_api.TenantUnavailableError as exc:
            raise InstrumentsUnavailableError(str(exc)) from exc
        entity = await self._entity()

        instruments: list[PublishedInstrument] = []
        # El CCD se deriva de las series TRD que rigen: sin ninguna, no hay cuadro.
        if trd:
            instruments.append(
                PublishedInstrument(kind="ccd", name="Cuadro de clasificación documental", path=f"{base}/ccd")
            )
        for kind, rows in (("trd", trd), ("tvd", tvd)):
            for r in rows:
                instruments.append(
                    PublishedInstrument(
                        kind=kind,
                        code=r["code"],
                        name=r["name"],
                        version=r["version"],
                        administrative_act=r["acto_administrativo"],
                        adopted_on=r["fecha_convalidacion"],
                        path=f"{base}/{kind}/{r['code']}",
                    )
                )
        if await self._repo.governing_tca():
            instruments.append(
                PublishedInstrument(kind="tca", name="Tabla de control de acceso (TCA)", path=f"{base}/tca")
            )
        if pinar is not None:
            aprobado = pinar["approved_at"]
            instruments.append(
                PublishedInstrument(
                    kind="pinar",
                    name="Plan Institucional de Archivos (PINAR)",
                    version=pinar["version"],
                    administrative_act=pinar["administrative_act"],
                    adopted_on=aprobado.date() if aprobado is not None else None,
                    path=f"{base}/pinar",
                )
            )
        return InstrumentIndex(entity=entity, instruments=instruments, generated_at=datetime.now(tz=UTC))

    async def tca(self) -> PublicTca | None:
        """La TCA de lo que rige (ADR-055 §2); `None` si ninguna serie vigente la declaró."""
        filas = await self._repo.governing_tca()
        if not filas:
            return None
        causales = document_api.reserve_cause_catalog()
        entries = []
        for r in filas:
            c = causales.get(r["reserve_cause"]) if r["reserve_cause"] else None
            entries.append(
                PublicTcaEntry(
                    instrument_type=r["tipo_instrumento"],
                    code=r["code"],
                    name=r["name"],
                    version=r["version"],
                    parent_code=r["parent_code"],
                    access_category=_CATEGORIAS[r["access_level"]],
                    cause=(
                        PublicTcaCause(
                            code=c["codigo"], article=c["articulo"], literal=c["literal"], description=c["descripcion"]
                        )
                        if c
                        else None
                    ),
                    legal_norm=r["legal_norm"],
                    reserve_term_months=r["reserve_term_months"],
                )
            )
        return PublicTca(entity=await self._entity(), entries=entries, generated_at=datetime.now(tz=UTC))

    async def ccd(self) -> CuadroClasificacionResponse | None:
        """El cuadro según lo convalidado, o `None` si ninguna serie TRD rige."""
        if not await self._repo.list_governing("TRD"):
            return None
        cuadro = await ArchiveService(self._conn, self._tenant_slug).get_cuadro_clasificacion(
            incluir_borradores=False, incluir_vacias=False, segun="convalidado"
        )
        return cuadro.model_copy(update={"avisos": []})

    async def series(self, kind: Literal["TRD", "TVD"], code: str) -> PublicSeries | None:
        serie = await self._repo.get_governing(kind, code)
        if serie is None:
            return None
        hijas = await self._repo.governing_children(kind, code)
        ids = [serie["id"], *(h["id"] for h in hijas)]
        productoras = await self._repo.producers([serie["id"]])
        tipos = await self._repo.document_types(ids)
        return PublicSeries(
            instrument_type=kind,
            **_series_fields(serie),
            valid_from=serie["valid_from"],
            administrative_act=serie["acto_administrativo"],
            convalidated_on=serie["fecha_convalidacion"],
            convalidating_body=serie["instancia_convalidante"],
            published_on=serie["fecha_publicacion"],
            fonds_name=serie["fondo_nombre"] if kind == "TVD" else None,
            earliest_date=serie["fecha_extrema_inicial"] if kind == "TVD" else None,
            latest_date=serie["fecha_extrema_final"] if kind == "TVD" else None,
            producers=productoras.get(serie["id"], []),
            document_types=tipos.get(serie["id"], []),
            subseries=[
                PublicSubseries(
                    code=h["code"],
                    name=h["name"],
                    description=h["description"],
                    version=h["version"],
                    management_years=h["archivo_gestion_years"],
                    central_years=h["archivo_central_years"],
                    disposition=h["disposition"],
                    document_types=tipos.get(h["id"], []),
                )
                for h in hijas
            ],
        )

    async def pinar(self) -> PublicPinar | None:
        datos = await tenant_api.published_pinar(tenant_slug=self._tenant_slug)
        return PublicPinar(**datos) if datos is not None else None


def _series_fields(r: asyncpg.Record) -> dict[str, Any]:
    return {
        "code": r["code"],
        "name": r["name"],
        "description": r["description"],
        "version": r["version"],
        "status": r["estado"],
        "management_years": r["archivo_gestion_years"],
        "central_years": r["archivo_central_years"],
        "disposition": r["disposition"],
    }


# ---------------------------------------------------------------------------
# CCD en CSV y XML
# ---------------------------------------------------------------------------


def ccd_rows(cuadro: CuadroClasificacionResponse) -> list[dict[str, Any]]:
    """Una fila por (dependencia, serie, subserie): la serie sin subseries da una fila con
    la subserie vacía. La retención es la de la subserie si la hay; si no, la de la serie."""
    filas: list[dict[str, Any]] = []

    def serie_filas(seccion: CuadroNodo, unidad: CuadroNodo, s: CuadroSerie) -> None:
        comun = {
            "section_code": seccion.codigo,
            "section_name": seccion.nombre,
            "unit_code": unidad.codigo,
            "unit_name": unidad.nombre,
            "series_code": s.code,
            "series_name": s.name,
        }
        if not s.subseries:
            filas.append(
                comun
                | {
                    "subseries_code": None,
                    "subseries_name": None,
                    "disposition": s.disposition,
                    "management_years": s.archivo_gestion_years,
                    "central_years": s.archivo_central_years,
                }
            )
        for sub in s.subseries:
            filas.append(
                comun
                | {
                    "subseries_code": sub.code,
                    "subseries_name": sub.name,
                    "disposition": sub.disposition,
                    "management_years": sub.archivo_gestion_years,
                    "central_years": sub.archivo_central_years,
                }
            )

    def recorrer(seccion: CuadroNodo, nodo: CuadroNodo) -> None:
        for s in nodo.series:
            serie_filas(seccion, nodo, s)
        for hija in nodo.subsecciones:
            recorrer(seccion, hija)

    for seccion in cuadro.secciones:
        recorrer(seccion, seccion)
    return filas


def _csv_safe(valor: object) -> object:
    """Neutraliza la inyección de fórmulas CSV: los nombres son texto libre."""
    if isinstance(valor, str) and valor and valor[0] in ("=", "+", "-", "@", "\t", "\r"):
        return "'" + valor
    return valor


def ccd_csv(cuadro: CuadroClasificacionResponse) -> str:
    buf = io.StringIO()
    escritor = csv.writer(buf)
    escritor.writerow(CCD_CSV_COLUMNS)
    for fila in ccd_rows(cuadro):
        escritor.writerow(["" if fila[c] is None else _csv_safe(fila[c]) for c in CCD_CSV_COLUMNS])
    return buf.getvalue()


def _attrs(el: ET.Element, **valores: object) -> None:
    for clave, valor in valores.items():
        if valor is not None:
            el.set(clave, str(valor))


def _serie_xml(padre: ET.Element, s: CuadroSerie) -> None:
    el = ET.SubElement(padre, f"{{{CCD_XML_NS}}}series")
    _attrs(
        el,
        code=s.code,
        name=s.name,
        version=s.version,
        disposition=s.disposition,
        managementYears=s.archivo_gestion_years,
        centralYears=s.archivo_central_years,
    )
    for sub in s.subseries:
        sel = ET.SubElement(el, f"{{{CCD_XML_NS}}}subseries")
        _attrs(
            sel,
            code=sub.code,
            name=sub.name,
            version=sub.version,
            disposition=sub.disposition,
            managementYears=sub.archivo_gestion_years,
            centralYears=sub.archivo_central_years,
        )


def _nodo_xml(padre: ET.Element, nodo: CuadroNodo, etiqueta: str) -> None:
    el = ET.SubElement(padre, f"{{{CCD_XML_NS}}}{etiqueta}")
    _attrs(el, code=nodo.codigo, acronym=nodo.sigla, name=nodo.nombre)
    for s in nodo.series:
        _serie_xml(el, s)
    for hija in nodo.subsecciones:
        _nodo_xml(el, hija, "unit")


def ccd_xml(cuadro: CuadroClasificacionResponse) -> bytes:
    """El cuadro en XML: `section` > `unit` (a cualquier profundidad) > `series` > `subseries`."""
    ET.register_namespace("", CCD_XML_NS)
    raiz = ET.Element(f"{{{CCD_XML_NS}}}classificationChart")
    _attrs(
        raiz,
        entity=cuadro.fondo.nombre,
        acronym=cuadro.fondo.sigla,
        generatedAt=cuadro.generado_at.isoformat(),
    )
    for seccion in cuadro.secciones:
        _nodo_xml(raiz, seccion, "section")
    return ET.tostring(raiz, encoding="utf-8", xml_declaration=True)
