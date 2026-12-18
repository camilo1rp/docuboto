# OrpycaMCP — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
# Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
# Contacto: aurigadl@gmail.com
#
# Software libre: este archivo se distribuye bajo la Licencia Pública General
# Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
# conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
# SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.

"""La tabla de control de acceso (TCA, ADR-055 §2).

Contrato con la conexión simulada: la validación, las rutas de administración, la
entrada en el índice firmado (contra el XSD real) y la publicación. Lo que un doble no
puede decir —el trigger que niega escribir fuera de borrador y la copia a la versión
siguiente— está en `integration/test_tca_integration.py`.
"""

from __future__ import annotations

import re
import uuid
import xml.etree.ElementTree as ET
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest
from fastapi import HTTPException

from archive.repositories.archive_repository import ArchiveRepository
from archive.repositories.public_instruments_repository import PublicInstrumentsRepository
from archive.schemas.tca import TcaUpsert
from archive.services.index_builder import NS, IndiceData, TcaData, build_xml
from archive.services.index_service import IndexService
from archive.services.index_xsd import validar_indice_xml
from archive.services.tca_service import validate
from document import api as document_api
from document.core import causales_reserva as cr
from tests.archive.conftest import TENANT_HEADERS, make_trd_serie_record

_SQL = (Path(__file__).parents[2] / "migrations" / "tenant" / "500_trd_series.sql").read_text()
OPERATIVO = "archive.routers.public_instruments._tenant_operativo"
PUBLIC = "/api/v1/public/archive/instruments"
NORMA = "Ley 1581 de 2012 art. 5"
AHORA = datetime(2026, 12, 17, 10, 0, tzinfo=UTC)


def _restriccion(nombre: str) -> str:
    (linea,) = re.findall(rf"^\s*CONSTRAINT {nombre} CHECK .*$", _SQL, flags=re.MULTILINE)
    return linea


# --- la regla ---------------------------------------------------------------------


@pytest.mark.parametrize(
    ("cuerpo", "ok"),
    [
        ({"access_level": 1}, True),
        ({"access_level": 3, "reserve_cause": "art18_a_intimidad", "legal_norm": NORMA}, True),
        (
            {"access_level": 2, "reserve_cause": "art19_b_seguridad_publica", "legal_norm": "Ley 1712 de 2014",
             "reserve_term_months": 60},
            True,
        ),
        ({"access_level": 1, "reserve_cause": "art18_a_intimidad"}, False),
        ({"access_level": 1, "legal_norm": NORMA}, False),
        ({"access_level": 3, "reserve_cause": "art18_a_intimidad", "legal_norm": NORMA, "reserve_term_months": 12}, False),
        ({"access_level": 3, "reserve_cause": "art19_b_seguridad_publica", "legal_norm": NORMA}, False),
        ({"access_level": 3, "reserve_cause": "inventada", "legal_norm": NORMA}, False),
        ({"access_level": 3, "reserve_cause": "art18_a_intimidad"}, False),
        ({"access_level": 3, "reserve_cause": "art18_a_intimidad", "legal_norm": "porque sí"}, False),
        ({"access_level": 3, "reserve_cause": "art18_a_intimidad", "legal_norm": "Ley de habeas data"}, False),
        ({"access_level": 2, "reserve_cause": "art19_b_seguridad_publica", "legal_norm": NORMA}, False),
        ({"access_level": 2, "reserve_cause": "art18_a_intimidad", "legal_norm": NORMA, "reserve_term_months": 6}, False),
    ],
)
def test_la_coherencia_de_nivel_causal_norma_y_plazo(cuerpo: dict[str, Any], ok: bool) -> None:
    if ok:
        assert validate(TcaUpsert(**cuerpo)).access_level == cuerpo["access_level"]
    else:
        with pytest.raises(HTTPException) as exc:
            validate(TcaUpsert(**cuerpo))
        assert exc.value.status_code == 422
        assert exc.value.detail["error"] == "tca_invalida"


def test_el_check_de_la_tca_lista_exactamente_el_catalogo_y_su_tope() -> None:
    """La constante, el CHECK de radicados y el de la TCA dicen lo mismo (ADR-039)."""
    check = _restriccion("trd_series_tca_causal_catalogo")
    assert set(re.findall(r"'(art18_[a-z_]+)'", check)) == {c for c in cr.CAUSALES if c.startswith("art18")}
    assert set(re.findall(r"'(art19_[a-z_]+)'", check)) == {c for c in cr.CAUSALES if c.startswith("art19")}
    assert cr.POR_CLASIFICAR not in check, "la TCA se declara: no hay «por clasificar»"
    assert f"((reserve_term_months >= 1) AND (reserve_term_months <= {cr.PLAZO_MAX_MESES}))" in check


def test_la_norma_del_check_es_el_patron_del_catalogo() -> None:
    assert f"(legal_norm ~ '{document_api.LEGAL_NORM_PATTERN}'::text)" in _restriccion("trd_series_tca_norma_controlada")


def test_el_trigger_niega_escribir_fuera_de_borrador() -> None:
    assert "trg_trd_tca_append_only BEFORE INSERT OR DELETE OR UPDATE ON trd_series_tca" in _SQL
    assert "IF v_estado <> 'borrador' THEN" in _SQL.split("CREATE FUNCTION reject_trd_tca_mutation()")[1]


# --- administración ----------------------------------------------------------------


def _fila(serie_id: uuid.UUID, **extra: Any) -> dict[str, Any]:
    return {
        "trd_serie_id": serie_id,
        "access_level": 3,
        "reserve_cause": "art18_a_intimidad",
        "legal_norm": NORMA,
        "reserve_term_months": None,
        "updated_at": AHORA,
        **extra,
    }


def _con_permiso(mock_conn) -> None:
    """`check_permission` lee el nivel con `fetchval`: True = lo tiene (como test_trd_productora)."""
    mock_conn.fetchval.return_value = True


def _serie(serie_id: uuid.UUID, estado: str = "borrador", **kw: Any):
    from archive.repositories.archive_repository import _row_to_trd_serie

    return _row_to_trd_serie(make_trd_serie_record(serie_id=serie_id, estado=estado, **kw))


async def test_declarar_la_tca_de_un_borrador_la_guarda_y_la_audita(client_with_conn) -> None:
    client, conn = client_with_conn
    _con_permiso(conn)
    sid = uuid.uuid4()
    upsert = AsyncMock(return_value=_fila(sid))
    auditar = AsyncMock(return_value="h")
    with (
        patch.object(ArchiveRepository, "get_trd_serie_by_id", new=AsyncMock(return_value=_serie(sid))),
        patch.object(ArchiveRepository, "upsert_tca", new=upsert),
        patch("archive.services.tca_service.audit.append", new=auditar),
    ):
        resp = await client.put(
            f"/api/v1/trd/{sid}/tca",
            json={"access_level": 3, "reserve_cause": "art18_a_intimidad", "legal_norm": f"  {NORMA} "},
            headers=TENANT_HEADERS,
        )
    assert resp.status_code == 200, resp.text
    cuerpo = resp.json()
    assert cuerpo["access_category"] == "clasificada"
    assert cuerpo["reserve_cause"] == {
        "code": "art18_a_intimidad",
        "article": "Ley 1712/2014 art. 18",
        "literal": "a",
        "description": "El derecho de toda persona a la intimidad",
    }
    assert upsert.await_args.kwargs["legal_norm"] == NORMA, "la norma se guarda sin espacios"
    assert auditar.await_args.kwargs["action"] == "archive.tca_updated"
    assert auditar.await_args.kwargs["payload"]["access_level"] == 3


@pytest.mark.parametrize("estado", ["aprobada", "convalidada", "migrada", "derogada"])
async def test_la_tca_de_una_version_que_no_es_borrador_no_se_toca(client_with_conn, estado) -> None:
    client, conn = client_with_conn
    _con_permiso(conn)
    sid = uuid.uuid4()
    upsert, borrar = AsyncMock(), AsyncMock()
    with (
        patch.object(ArchiveRepository, "get_trd_serie_by_id", new=AsyncMock(return_value=_serie(sid, estado))),
        patch.object(ArchiveRepository, "upsert_tca", new=upsert),
        patch.object(ArchiveRepository, "delete_tca", new=borrar),
    ):
        put = await client.put(f"/api/v1/trd/{sid}/tca", json={"access_level": 1}, headers=TENANT_HEADERS)
        delete = await client.delete(f"/api/v1/trd/{sid}/tca", headers=TENANT_HEADERS)
    for resp in (put, delete):
        assert resp.status_code == 409, resp.text
        assert resp.json()["detail"]["error"] == "trd_version_inmutable"
    upsert.assert_not_awaited()
    borrar.assert_not_awaited()


async def test_leer_y_borrar(client_with_conn) -> None:
    client, conn = client_with_conn
    _con_permiso(conn)
    sid = uuid.uuid4()
    with (
        patch.object(ArchiveRepository, "get_trd_serie_by_id", new=AsyncMock(return_value=_serie(sid))),
        patch.object(ArchiveRepository, "get_tca", new=AsyncMock(return_value=None)),
        patch.object(ArchiveRepository, "delete_tca", new=AsyncMock(return_value=False)),
    ):
        sin = await client.get(f"/api/v1/trd/{sid}/tca", headers=TENANT_HEADERS)
        borrar = await client.delete(f"/api/v1/trd/{sid}/tca", headers=TENANT_HEADERS)
    assert (sin.status_code, sin.json()) == (200, None)
    assert borrar.status_code == 404
    assert borrar.json()["detail"]["error"] == "tca_not_found"

    with (
        patch.object(ArchiveRepository, "get_trd_serie_by_id", new=AsyncMock(return_value=_serie(sid))),
        patch.object(ArchiveRepository, "delete_tca", new=AsyncMock(return_value=True)),
        patch("archive.services.tca_service.audit.append", new=AsyncMock(return_value="h")),
    ):
        ok = await client.delete(f"/api/v1/trd/{sid}/tca", headers=TENANT_HEADERS)
    assert ok.status_code == 204


async def test_serie_inexistente_404(client_with_conn) -> None:
    client, conn = client_with_conn
    _con_permiso(conn)
    with patch.object(ArchiveRepository, "get_trd_serie_by_id", new=AsyncMock(return_value=None)):
        resp = await client.get(f"/api/v1/trd/{uuid.uuid4()}/tca", headers=TENANT_HEADERS)
    assert resp.status_code == 404
    assert resp.json()["detail"]["error"] == "trd_serie_not_found"


# --- el índice firmado ---------------------------------------------------------------


def _indice(tca: TcaData | None) -> IndiceData:
    return IndiceData(
        expediente_id=str(uuid.uuid4()),
        code="EXP-2026-1",
        name="Contrato",
        serie_id=str(uuid.uuid4()),
        fecha_creacion=AHORA,
        items=[],
        nivel_seguridad=1,
        tca=tca,
    )


def test_la_tca_entra_al_indice_y_valida_contra_el_xsd() -> None:
    reservada = TcaData("100.2", 3, 2, "art19_b_seguridad_publica", "Ley 1712 de 2014", 60)
    xml = build_xml(_indice(reservada))
    assert validar_indice_xml(xml) is None
    (el,) = ET.fromstring(xml).iter(f"{{{NS}}}tablaControlAcceso")
    assert el.attrib == {
        "serie": "100.2",
        "version": "3",
        "nivel": "2",
        "categoria": "RESERVADA",
        "causal": "art19_b_seguridad_publica",
        "norma": "Ley 1712 de 2014",
        "plazoMeses": "60",
    }
    # La política del expediente no cambia: el acceso lo decide su nivel.
    (politica,) = ET.fromstring(xml).iter(f"{{{NS}}}politicaAcceso")
    assert politica.attrib["clearanceMinimo"] == "1"


def test_sin_tca_no_hay_elemento_y_una_publica_no_lleva_causal() -> None:
    sin = build_xml(_indice(None))
    assert validar_indice_xml(sin) is None
    assert "tablaControlAcceso" not in sin
    publica = build_xml(_indice(TcaData("100", 1, 1)))
    assert validar_indice_xml(publica) is None
    (el,) = ET.fromstring(publica).iter(f"{{{NS}}}tablaControlAcceso")
    assert el.attrib == {"serie": "100", "version": "1", "nivel": "1", "categoria": "PUBLICA"}


def test_cambiar_la_tca_cambia_la_huella_del_indice() -> None:
    from archive.services.index_builder import content_hash

    base = _indice(None)
    con = _indice(TcaData("100", 1, 1))
    con.expediente_id, con.serie_id = base.expediente_id, base.serie_id
    assert content_hash(build_xml(base)) != content_hash(build_xml(con))


async def test_una_subserie_sin_tca_hereda_la_de_su_serie() -> None:
    padre, hija = uuid.uuid4(), uuid.uuid4()
    series = {
        hija: _serie(hija, "convalidada", code="100.2.1", parent_id=padre, version=1),
        padre: _serie(padre, "convalidada", code="100.2", version=4),
    }
    svc = IndexService.__new__(IndexService)
    svc._archive = AsyncMock()
    svc._archive.get_trd_serie_by_id.side_effect = lambda i: series.get(i)
    svc._archive.get_tca.side_effect = lambda i: _fila(i) if i == padre else None
    tca = await svc._tca(hija)
    assert tca == TcaData("100.2", 4, 3, "art18_a_intimidad", NORMA, None)
    assert await IndexService._tca(svc, None) is None


# --- la publicación ------------------------------------------------------------------


def _filas_publicas() -> list[dict[str, Any]]:
    return [
        {"tipo_instrumento": "TRD", "code": "100.2", "name": "Historias laborales", "version": 3,
         "parent_code": None, "access_level": 3, "reserve_cause": "art18_a_intimidad",
         "legal_norm": NORMA, "reserve_term_months": None},
        {"tipo_instrumento": "TRD", "code": "100.2.1", "name": "Nóminas", "version": 1,
         "parent_code": "100.2", "access_level": 1, "reserve_cause": None,
         "legal_norm": None, "reserve_term_months": None},
    ]


async def test_la_tca_publica_sale_con_su_causal_y_sin_ids(client_with_conn) -> None:
    client, _ = client_with_conn
    with (
        patch(OPERATIVO, new=AsyncMock(return_value=True)),
        patch.object(PublicInstrumentsRepository, "governing_tca", new=AsyncMock(return_value=_filas_publicas())),
        patch("archive.services.public_instruments_service.leer_param", new=AsyncMock(return_value=None)),
    ):
        resp = await client.get(f"{PUBLIC}/demo/tca")
    assert resp.status_code == 200, resp.text
    assert resp.headers["cache-control"] == "no-store"
    entradas = resp.json()["entries"]
    assert set(entradas[0]) == {
        "instrument_type", "code", "name", "version", "parent_code", "access_category", "cause",
        "legal_norm", "reserve_term_months",
    }
    assert entradas[0]["access_category"] == "clasificada"
    assert entradas[0]["cause"]["article"] == "Ley 1712/2014 art. 18"
    assert (entradas[1]["parent_code"], entradas[1]["access_category"], entradas[1]["cause"]) == (
        "100.2",
        "publica",
        None,
    )


async def test_sin_tca_que_rija_es_404_y_el_indice_no_la_enlaza(client_with_conn) -> None:
    client, _ = client_with_conn
    with (
        patch(OPERATIVO, new=AsyncMock(return_value=True)),
        patch.object(PublicInstrumentsRepository, "governing_tca", new=AsyncMock(return_value=[])),
        patch.object(PublicInstrumentsRepository, "list_governing", new=AsyncMock(return_value=[])),
        patch("document.api.reserve_cause_catalog", wraps=document_api.reserve_cause_catalog),
        patch("tenant.api.published_pinar", new=AsyncMock(return_value=None)),
        patch("archive.services.public_instruments_service.leer_param", new=AsyncMock(return_value=None)),
    ):
        resp = await client.get(f"{PUBLIC}/demo/tca")
        indice = await client.get(f"{PUBLIC}/demo")
    assert resp.status_code == 404
    assert resp.json()["detail"]["error"] == "instrument_not_published"
    assert [i["kind"] for i in indice.json()["instruments"]] == []

    with (
        patch(OPERATIVO, new=AsyncMock(return_value=True)),
        patch.object(PublicInstrumentsRepository, "governing_tca", new=AsyncMock(return_value=_filas_publicas())),
        patch.object(PublicInstrumentsRepository, "list_governing", new=AsyncMock(return_value=[])),
        patch("tenant.api.published_pinar", new=AsyncMock(return_value=None)),
        patch("archive.services.public_instruments_service.leer_param", new=AsyncMock(return_value=None)),
    ):
        con = await client.get(f"{PUBLIC}/demo")
    assert [(i["kind"], i["path"]) for i in con.json()["instruments"]] == [("tca", f"{PUBLIC}/demo/tca")]


async def test_la_consulta_publica_ancla_en_lo_vigente() -> None:
    conn = AsyncMock()
    conn.fetch.return_value = []
    await PublicInstrumentsRepository(conn, "demo").governing_tca()
    sql = conn.fetch.await_args.args[0]
    assert "s.estado IN ('convalidada', 'migrada') AND s.valid_to IS NULL" in sql
    assert "JOIN trd_series_tca t ON t.trd_serie_id = s.id" in sql
    assert "s.id," not in sql and "trd_serie_id AS" not in sql, "ningún id sale"
