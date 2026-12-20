# OrpycaMCP — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
# Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
# Contacto: aurigadl@gmail.com
#
# Software libre: este archivo se distribuye bajo la Licencia Pública General
# Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
# conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
# SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.


"""Instrumentos publicados (ADR-055 §1).

Lo que se fija:

* **Lista blanca exacta** de claves en cada respuesta pública, y nada de la API interna:
  ni ids, ni autoría, ni la deliberación del Comité, ni el responsable de un proyecto.
* **Solo lo que rige**: cada consulta de series ancla en la versión vigente y lee por la
  vista de su instrumento; el PINAR publicado es el aprobado o en ejecución.
* Una entidad inexistente es INDISTINGUIBLE de una que no ha publicado nada.
* Sin sesión y sin el interruptor de cosecha; no se cachea.
* El CCD en CSV neutraliza fórmulas y en XML es un árbol bien formado con su espacio de nombres.
"""

from __future__ import annotations

import csv
import io
import uuid
import xml.etree.ElementTree as ET
from datetime import UTC, date, datetime
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from archive.repositories.public_instruments_repository import (
    GOVERNING,
    PublicInstrumentsRepository,
)
from archive.schemas.archive import (
    CuadroAviso,
    CuadroClasificacionResponse,
    CuadroFondo,
    CuadroNodo,
    CuadroSerie,
    CuadroSubserie,
)
from archive.schemas.public_instruments import (
    InstrumentIndex,
    PublicPinar,
    PublicPinarProject,
    PublicSeries,
    PublicSubseries,
    PublishedInstrument,
)
from archive.services.public_instruments_service import (
    CCD_CSV_COLUMNS,
    CCD_XML_NS,
    PublicInstrumentsService,
    ccd_csv,
    ccd_rows,
    ccd_xml,
)
from docuboto.config import archive as settings
from tenant import api as tenant_api

BASE = "/api/v1/public/archive/instruments"
OPERATIVO = "archive.routers.public_instruments._tenant_operativo"

#: Nada de esto sale nunca en una respuesta pública.
PROHIBIDAS = {
    "id", "parent_id", "created_by", "created_at", "acta_comite", "fecha_aprobacion_comite",
    "rusd_radicado", "justificacion_valoracion", "aprobado_por", "responsable", "recurso",
    "supersede_a", "is_active",
}


# ---------------------------------------------------------------------------
# Listas blancas
# ---------------------------------------------------------------------------


def test_las_claves_publicas_son_exactamente_las_de_la_lista_blanca() -> None:
    assert set(InstrumentIndex.model_fields) == {"entity", "instruments", "generated_at"}
    assert set(PublishedInstrument.model_fields) == {
        "kind", "code", "name", "version", "administrative_act", "adopted_on", "path",
    }
    assert set(PublicSeries.model_fields) == {
        "instrument_type", "code", "name", "description", "version", "status", "valid_from",
        "administrative_act", "convalidated_on", "convalidating_body", "published_on",
        "management_years", "central_years", "disposition", "fonds_name", "earliest_date",
        "latest_date", "producers", "document_types", "subseries",
    }
    assert set(PublicSubseries.model_fields) == {
        "code", "name", "description", "version", "management_years", "central_years",
        "disposition", "document_types",
    }
    assert set(PublicPinar.model_fields) == {
        "version", "valid_from", "valid_to", "vision", "administrative_act", "status",
        "approved_at", "objectives", "projects", "instruments",
    }
    assert set(PublicPinarProject.model_fields) == {
        "name", "goal", "indicator", "start_date", "end_date", "status", "progress_pct",
        "objective",
    }
    for modelo in (PublishedInstrument, PublicSeries, PublicSubseries, PublicPinar, PublicPinarProject):
        assert not (set(modelo.model_fields) & PROHIBIDAS), modelo.__name__


def test_un_pinar_en_borrador_o_cerrado_no_cabe_en_el_esquema_publico() -> None:
    with pytest.raises(ValueError):
        PublicPinar(version=1, status="borrador")
    with pytest.raises(ValueError):
        PublicPinar(version=1, status="cerrado")


# ---------------------------------------------------------------------------
# Solo lo que rige
# ---------------------------------------------------------------------------


def _conn() -> AsyncMock:
    conn = AsyncMock()
    conn.fetch.return_value = []
    conn.fetchrow.return_value = None
    return conn


@pytest.mark.asyncio
@pytest.mark.parametrize(("kind", "vista", "otra"), [("TRD", "v_trd_series", "v_tvd_agrupaciones"),
                                                     ("TVD", "v_tvd_agrupaciones", "v_trd_series")])
async def test_cada_lectura_de_series_ancla_en_lo_vigente_y_en_la_vista_de_su_instrumento(
    kind, vista, otra
) -> None:
    conn = _conn()
    repo = PublicInstrumentsRepository(conn, "demo")
    await repo.list_governing(kind)
    await repo.get_governing(kind, "100")
    await repo.governing_children(kind, "100")
    sqls = [str(c.args[0]) for c in (*conn.fetch.await_args_list, *conn.fetchrow.await_args_list)]
    assert len(sqls) == 3
    for sql in sqls:
        assert GOVERNING in sql
        assert vista in sql and otra not in sql
    assert GOVERNING == "s.estado IN ('convalidada', 'migrada') AND s.valid_to IS NULL"


@pytest.mark.asyncio
async def test_los_tipos_documentales_publicados_son_solo_los_activos() -> None:
    conn = _conn()
    await PublicInstrumentsRepository(conn, "demo").document_types([uuid.uuid4()])
    assert "AND activo" in str(conn.fetch.await_args.args[0])


@pytest.mark.asyncio
async def test_el_pinar_publicado_es_el_aprobado_o_en_ejecucion_y_prefiere_el_que_ejecuta() -> None:
    from tenant.repositories.pinar_repository import PinarRepository

    conn = _conn()
    await PinarRepository(conn).get_published_plan()
    sql = str(conn.fetchrow.await_args.args[0])
    assert "estado IN ('aprobado', 'en_ejecucion')" in sql
    assert "borrador" not in sql and "cerrado" not in sql
    assert "ORDER BY (estado = 'en_ejecucion') DESC, version DESC LIMIT 1" in sql


@pytest.mark.asyncio
async def test_published_pinar_devuelve_solo_la_lista_blanca() -> None:
    plan_id, objetivo_id = uuid.uuid4(), uuid.uuid4()
    plan = {
        "id": plan_id, "version": 2, "vigencia_desde": date(2026, 1, 1), "vigencia_hasta": None,
        "vision": "Archivo al día", "acto_administrativo": "Resolución 12 de 2026",
        "estado": "en_ejecucion", "aprobado_por": uuid.uuid4(),
        "aprobado_at": datetime(2026, 1, 15, tzinfo=UTC), "created_at": datetime(2025, 12, 1, tzinfo=UTC),
    }
    objetivo = {"id": objetivo_id, "plan_id": plan_id, "descripcion": "Organizar el fondo", "orden": 1}
    proyecto = {
        "id": uuid.uuid4(), "plan_id": plan_id, "objetivo_id": objetivo_id, "nombre": "Inventario",
        "meta": "100 %", "indicador": "cajas", "responsable": "Ana Pérez", "recurso": "$10M",
        "fecha_inicio": date(2026, 2, 1), "fecha_fin": None, "estado": "en_curso", "avance_pct": 40,
        "aspecto_ids": [],
    }
    instrumento = {"id": uuid.uuid4(), "plan_id": plan_id, "tipo": "trd", "ref": "TRD 2026", "descripcion": None}
    repo = MagicMock()
    repo.get_published_plan = AsyncMock(return_value=plan)
    repo.list_objetivos = AsyncMock(return_value=[objetivo])
    repo.list_proyectos = AsyncMock(return_value=[proyecto])
    repo.list_instrumentos = AsyncMock(return_value=[instrumento])

    class _Conn:
        async def __aenter__(self):
            return object()

        async def __aexit__(self, *exc):
            return False

    with patch.object(tenant_api, "_tenant_conn", return_value=_Conn()), patch.object(
        tenant_api, "PinarRepository", return_value=repo
    ):
        datos = await tenant_api.published_pinar(tenant_slug="demo")

    publico = PublicPinar(**datos)
    texto = publico.model_dump_json()
    for fuga in ("Ana Pérez", "$10M", str(plan["aprobado_por"]), str(plan_id), str(objetivo_id)):
        assert fuga not in texto
    assert publico.projects[0].objective == "Organizar el fondo"
    assert publico.status == "en_ejecucion"


# ---------------------------------------------------------------------------
# HTTP
# ---------------------------------------------------------------------------


def _serie_publica() -> PublicSeries:
    return PublicSeries(
        instrument_type="TRD", code="100", name="Actas", version=2, status="convalidada",
        disposition="CT", management_years=2, central_years=8,
        producers=[{"code": 100, "name": "Secretaría General"}],
        subseries=[PublicSubseries(code="100.1", name="Actas de comité", version=1, disposition="CT")],
    )


@pytest.mark.asyncio
async def test_entidad_inexistente_es_indistinguible_de_una_sin_nada_publicado(client_with_conn) -> None:
    client, _ = client_with_conn
    with patch(OPERATIVO, new=AsyncMock(return_value=False)):
        inexistentes = [await client.get(f"{BASE}/no-existe{s}") for s in
                        ("/ccd", "/ccd.csv", "/ccd.xml", "/trd/100", "/tvd/100", "/pinar")]
        indice_inexistente = await client.get(f"{BASE}/no-existe")
    with (
        patch(OPERATIVO, new=AsyncMock(return_value=True)),
        patch.object(PublicInstrumentsService, "ccd", new=AsyncMock(return_value=None)),
        patch.object(PublicInstrumentsService, "series", new=AsyncMock(return_value=None)),
        patch.object(tenant_api, "published_pinar", new=AsyncMock(return_value=None)),
    ):
        sin_nada = [await client.get(f"{BASE}/demo{s}") for s in
                    ("/ccd", "/ccd.csv", "/ccd.xml", "/trd/100", "/tvd/100", "/pinar")]
    for a, b in zip(inexistentes, sin_nada, strict=True):
        assert a.status_code == b.status_code == 404
        assert a.json() == b.json()
        assert a.json()["detail"]["error"] == "instrument_not_published"
    assert indice_inexistente.status_code == 200
    cuerpo = indice_inexistente.json()
    assert cuerpo["instruments"] == [] and cuerpo["entity"] == {"name": None, "acronym": None}


@pytest.mark.asyncio
async def test_una_serie_se_sirve_sin_sesion_sin_cosecha_y_sin_cache(client_with_conn, monkeypatch) -> None:
    monkeypatch.setattr(settings, "public_interop_enabled", False)
    client, _ = client_with_conn
    with (
        patch(OPERATIVO, new=AsyncMock(return_value=True)),
        patch.object(PublicInstrumentsService, "series", new=AsyncMock(return_value=_serie_publica())) as serie,
    ):
        resp = await client.get(f"{BASE}/demo/trd/100")
        await client.get(f"{BASE}/demo/tvd/200")
    assert resp.status_code == 200, resp.text
    assert resp.headers["cache-control"] == "no-store"
    assert set(resp.json()) == set(PublicSeries.model_fields)
    assert [c.args for c in serie.await_args_list] == [("TRD", "100"), ("TVD", "200")]


@pytest.mark.asyncio
async def test_pinar_que_no_se_puede_leer_es_503_no_un_404(client_with_conn) -> None:
    client, _ = client_with_conn
    caido = AsyncMock(side_effect=tenant_api.TenantUnavailableError("caído"))
    with patch(OPERATIVO, new=AsyncMock(return_value=True)), patch.object(tenant_api, "published_pinar", new=caido):
        pinar = await client.get(f"{BASE}/demo/pinar")
        with patch.object(PublicInstrumentsRepository, "list_governing", new=AsyncMock(return_value=[])):
            indice = await client.get(f"{BASE}/demo")
    assert pinar.status_code == indice.status_code == 503
    assert pinar.json()["detail"]["error"] == indice.json()["detail"]["error"] == "instruments_unavailable"


@pytest.mark.asyncio
async def test_el_indice_enlaza_lo_que_rige_y_el_ccd_solo_si_hay_trd(client_with_conn) -> None:
    client, _ = client_with_conn
    trd = [{"code": "100", "name": "Actas", "version": 2, "acto_administrativo": "Acuerdo 3",
            "fecha_convalidacion": date(2026, 3, 1)}]
    tvd = [{"code": "T-1", "name": "Fondo 1990", "version": 1, "acto_administrativo": None,
            "fecha_convalidacion": None}]
    pinar = {"version": 1, "administrative_act": "Res. 5", "approved_at": datetime(2026, 1, 2, tzinfo=UTC)}

    async def governing(self, kind):
        return {"TRD": trd, "TVD": tvd}[kind]

    with (
        patch(OPERATIVO, new=AsyncMock(return_value=True)),
        patch.object(PublicInstrumentsRepository, "list_governing", new=governing),
        patch.object(tenant_api, "published_pinar", new=AsyncMock(return_value=pinar)),
        patch("archive.services.public_instruments_service.leer_param",
              new=AsyncMock(side_effect=["Alcaldía de Prueba", "ADP"])),
    ):
        resp = await client.get(f"{BASE}/demo")
    assert resp.status_code == 200, resp.text
    cuerpo = resp.json()
    assert cuerpo["entity"] == {"name": "Alcaldía de Prueba", "acronym": "ADP"}
    rutas = [(i["kind"], i["path"]) for i in cuerpo["instruments"]]
    assert rutas == [
        ("ccd", f"{BASE}/demo/ccd"),
        ("trd", f"{BASE}/demo/trd/100"),
        ("tvd", f"{BASE}/demo/tvd/T-1"),
        ("pinar", f"{BASE}/demo/pinar"),
    ]
    assert cuerpo["instruments"][3]["adopted_on"] == "2026-01-02"

    async def sin_trd(self, kind):
        return []

    with (
        patch(OPERATIVO, new=AsyncMock(return_value=True)),
        patch.object(PublicInstrumentsRepository, "list_governing", new=sin_trd),
        patch.object(tenant_api, "published_pinar", new=AsyncMock(return_value=None)),
        patch("archive.services.public_instruments_service.leer_param", new=AsyncMock(return_value=None)),
    ):
        vacio = await client.get(f"{BASE}/demo")
    assert vacio.json()["instruments"] == []


# ---------------------------------------------------------------------------
# El CCD
# ---------------------------------------------------------------------------


def _cuadro() -> CuadroClasificacionResponse:
    sub = CuadroSubserie(code="110.1", name="Contratos de obra", version=1, estado="convalidada",
                         disposition="S", archivo_gestion_years=3, archivo_central_years=17)
    hoja = CuadroNodo(
        codigo=110, nombre="Contratación", activo=True, nivel="subseccion",
        series=[CuadroSerie(code="110", name="=HYPERLINK(\"x\")", version=1, estado="convalidada",
                            disposition="S", subseries=[sub])],
    )
    raiz = CuadroNodo(
        codigo=100, sigla="SG", nombre="Secretaría <General> & Jurídica", activo=True, nivel="seccion",
        series=[CuadroSerie(code="100", name="Actas", version=2, estado="convalidada", disposition="CT",
                            archivo_gestion_years=2, archivo_central_years=8)],
        subsecciones=[hoja],
    )
    return CuadroClasificacionResponse(
        fondo=CuadroFondo(nombre="Alcaldía de Prueba", sigla="ADP"),
        secciones=[raiz],
        avisos=[CuadroAviso(tipo="entidad_sin_nombre")],
        generado_at=datetime(2026, 12, 17, 9, tzinfo=UTC),
    )


def test_las_filas_del_ccd_llevan_la_seccion_y_la_dependencia_y_la_retencion_mas_fina() -> None:
    filas = ccd_rows(_cuadro())
    assert [(f["section_code"], f["unit_code"], f["series_code"], f["subseries_code"]) for f in filas] == [
        (100, 100, "100", None),
        (100, 110, "110", "110.1"),
    ]
    assert (filas[0]["management_years"], filas[0]["central_years"]) == (2, 8)
    assert (filas[1]["management_years"], filas[1]["disposition"]) == (3, "S"), "la de la subserie"


def test_el_ccd_en_csv_neutraliza_formulas() -> None:
    lineas = list(csv.reader(io.StringIO(ccd_csv(_cuadro()))))
    assert lineas[0] == CCD_CSV_COLUMNS
    assert lineas[2][CCD_CSV_COLUMNS.index("series_name")] == "'=HYPERLINK(\"x\")"


def test_el_ccd_en_xml_es_un_arbol_con_su_espacio_de_nombres() -> None:
    raiz = ET.fromstring(ccd_xml(_cuadro()))
    ns = {"c": CCD_XML_NS}
    assert raiz.tag == f"{{{CCD_XML_NS}}}classificationChart"
    assert raiz.get("entity") == "Alcaldía de Prueba"
    seccion = raiz.find("c:section", ns)
    assert seccion.get("name") == "Secretaría <General> & Jurídica", "escapado, no roto"
    assert [s.get("code") for s in seccion.findall("c:series", ns)] == ["100"]
    unidad = seccion.find("c:unit", ns)
    assert unidad.get("code") == "110"
    assert unidad.find("c:series/c:subseries", ns).get("centralYears") == "17"


@pytest.mark.asyncio
async def test_el_ccd_publico_es_el_convalidado_sin_borradores_y_sin_avisos() -> None:
    conn = _conn()
    svc = PublicInstrumentsService(conn, "demo")
    with (
        patch.object(PublicInstrumentsRepository, "list_governing", new=AsyncMock(return_value=[{"code": "100"}])),
        patch("archive.services.public_instruments_service.ArchiveService.get_cuadro_clasificacion",
              new=AsyncMock(return_value=_cuadro())) as cuadro,
    ):
        publicado = await svc.ccd()
    assert cuadro.await_args.kwargs == {"incluir_borradores": False, "incluir_vacias": False, "segun": "convalidado"}
    assert publicado.avisos == []


@pytest.mark.asyncio
async def test_el_ccd_se_sirve_en_los_tres_formatos(client_with_conn) -> None:
    client, _ = client_with_conn
    with (
        patch(OPERATIVO, new=AsyncMock(return_value=True)),
        patch.object(PublicInstrumentsService, "ccd", new=AsyncMock(return_value=_cuadro())),
    ):
        js = await client.get(f"{BASE}/demo/ccd")
        cs = await client.get(f"{BASE}/demo/ccd.csv")
        xm = await client.get(f"{BASE}/demo/ccd.xml")
    assert js.status_code == cs.status_code == xm.status_code == 200
    assert js.json()["secciones"][0]["codigo"] == 100
    assert cs.headers["content-type"].startswith("text/csv")
    assert cs.headers["content-disposition"] == "attachment; filename=ccd.csv"
    assert xm.headers["content-type"].startswith("application/xml")
    for r in (js, cs, xm):
        assert r.headers["cache-control"] == "no-store"
