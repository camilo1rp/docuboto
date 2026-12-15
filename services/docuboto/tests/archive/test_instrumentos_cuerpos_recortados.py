# OrpycaMCP — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
# Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
# Contacto: aurigadl@gmail.com
#
# Software libre: este archivo se distribuye bajo la Licencia Pública General
# Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
# conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
# SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.

"""Reglas de los cuerpos de TRD/TVD, tipos documentales, valoración, decisión de
disposición y lote de eliminación que antes solo exigían los proxies de /admin/trd y
/admin/tvd (ADR-056): textos sin blancos en los extremos, mínimos que no se cumplen
con espacios, disposición de lista cerrada en el PATCH y orden de las fechas extremas.
"""

from __future__ import annotations

import uuid
from datetime import date, timedelta

import pytest
from pydantic import ValidationError

from archive.schemas.archive import (
    DisposicionDecisionCreate,
    LoteEliminacionCreate,
    TipoDocumentalCreate,
    TipoDocumentalUpdate,
    TrdSerieAprobar,
    TrdSerieConvalidar,
    TrdSerieCreate,
    TrdSerieDevolver,
    TrdSerieRegistrarRusd,
    TrdSerieUpdate,
    TrdSerieVersionCreate,
    TvdAgrupacionCreate,
    TvdAgrupacionUpdate,
    TvdAgrupacionVersionCreate,
)
from archive.schemas.retencion_legal import SeleccionValoracionRequest, ValoracionTvdRequest
from docuboto.core.local_time import local_today

_HOY = date(2026, 1, 1)

# -- circuito de convalidación (Ac. AGN 001/2024): los actos no se cumplen con espacios ---------


@pytest.mark.parametrize(
    ("modelo", "cuerpo"),
    [
        (TrdSerieAprobar, {"acta_comite": "   ", "fecha_aprobacion_comite": _HOY}),
        (TrdSerieDevolver, {"motivo": "   "}),
        (TrdSerieRegistrarRusd, {"rusd_radicado": "   "}),
        (
            TrdSerieConvalidar,
            {
                "acto_administrativo": "   ",
                "fecha_convalidacion": _HOY,
                "instancia_convalidante": "Consejo",
            },
        ),
        (
            TrdSerieConvalidar,
            {
                "acto_administrativo": "Res 1",
                "fecha_convalidacion": _HOY,
                "instancia_convalidante": "  ",
            },
        ),
        (
            TrdSerieConvalidar,
            {
                "acto_administrativo": "Res 1",
                "fecha_convalidacion": _HOY,
                "instancia_convalidante": "Consejo",
                "rusd_radicado": "  ",
            },
        ),
    ],
)
def test_actos_del_circuito_no_se_cumplen_con_espacios(modelo: type, cuerpo: dict) -> None:
    with pytest.raises(ValidationError):
        modelo(**cuerpo)


def test_actos_del_circuito_llegan_recortados() -> None:
    aprobar = TrdSerieAprobar(acta_comite="  Acta 12  ", fecha_aprobacion_comite=_HOY)
    convalidar = TrdSerieConvalidar(
        acto_administrativo=" Res 1 ",
        fecha_convalidacion=_HOY,
        instancia_convalidante=" Consejo ",
        rusd_radicado=" RUSD-9 ",
    )
    assert aprobar.acta_comite == "Acta 12"
    assert TrdSerieDevolver(motivo="  faltan ajustes ").motivo == "faltan ajustes"
    assert TrdSerieRegistrarRusd(rusd_radicado=" R-1 ").rusd_radicado == "R-1"
    assert (
        convalidar.acto_administrativo,
        convalidar.instancia_convalidante,
        convalidar.rusd_radicado,
    ) == ("Res 1", "Consejo", "RUSD-9")


# -- contenido de la serie TRD / agrupación TVD -----------------------------------------------


def test_alta_trd_recorta_y_no_acepta_nombre_de_espacios() -> None:
    serie = TrdSerieCreate(
        code=" 100 ", name=" Actas ", archivo_gestion_years=1, archivo_central_years=0
    )
    assert (serie.code, serie.name) == ("100", "Actas")
    with pytest.raises(ValidationError):
        TrdSerieCreate(code="100", name="   ", archivo_gestion_years=1, archivo_central_years=0)


@pytest.mark.parametrize(
    "cambio", [{"name": ""}, {"name": "   "}, {"disposition": "quemar"}, {"disposition": ""}]
)
def test_patch_trd_no_deja_nombre_vacio_ni_disposicion_inventada(cambio: dict) -> None:
    """El UPDATE hace `COALESCE`: un nombre vacío sobrescribiría el actual, y la
    disposición no tiene CHECK en la base."""
    with pytest.raises(ValidationError):
        TrdSerieUpdate(**cambio)


def test_patch_trd_acepta_la_lista_cerrada() -> None:
    assert TrdSerieUpdate(disposition="CT", name=" Actas ").name == "Actas"
    assert TrdSerieVersionCreate(name=" Actas v2 ").name == "Actas v2"


def _tvd(**extra: object) -> dict:
    return {
        "code": "TVD-1",
        "name": "Fondo",
        "archivo_central_years": 5,
        "fondo_nombre": "Fondo acumulado",
        "fecha_extrema_inicial": date(1990, 1, 1),
        "fecha_extrema_final": date(1999, 12, 31),
        "justificacion_valoracion": "Valor histórico",
        **extra,
    }


@pytest.mark.parametrize("campo", ["name", "fondo_nombre", "justificacion_valoracion"])
def test_alta_tvd_no_se_cumple_con_espacios(campo: str) -> None:
    with pytest.raises(ValidationError):
        TvdAgrupacionCreate(**_tvd(**{campo: "   "}))


@pytest.mark.parametrize("modelo", [TvdAgrupacionUpdate, TvdAgrupacionVersionCreate])
def test_tvd_fechas_extremas_en_orden_tambien_al_editar(modelo: type) -> None:
    """Antes solo el proxy lo comprobaba en el PATCH y en la versión nueva; sin él,
    el CHECK de la base respondía con un 500."""
    with pytest.raises(ValidationError):
        modelo(fecha_extrema_inicial=date(2000, 1, 1), fecha_extrema_final=date(1999, 1, 1))
    assert modelo(fecha_extrema_final=date(1999, 1, 1)).fecha_extrema_inicial is None


@pytest.mark.parametrize(
    "cambio", [{"name": "  "}, {"fondo_nombre": "  "}, {"disposition": "quemar"}]
)
def test_patch_tvd_no_deja_textos_vacios_ni_disposicion_inventada(cambio: dict) -> None:
    with pytest.raises(ValidationError):
        TvdAgrupacionUpdate(**cambio)


# -- tipos documentales ------------------------------------------------------------------------


def test_tipo_documental_recorta_y_exige_nombre() -> None:
    tipo = TipoDocumentalCreate(code=" OF ", nombre=" Oficio ")
    assert (tipo.code, tipo.nombre) == ("OF", "Oficio")
    with pytest.raises(ValidationError):
        TipoDocumentalCreate(code="OF", nombre="   ")
    with pytest.raises(ValidationError):
        TipoDocumentalUpdate(nombre="  ")
    assert TipoDocumentalUpdate(activo=False).nombre is None


# -- valoración y selección de la TVD ----------------------------------------------------------


def test_valoracion_no_cumple_minimos_con_espacios() -> None:
    with pytest.raises(ValidationError):
        ValoracionTvdRequest(acta_comite="  ", fecha_acta=_HOY, fundamento="x" * 25)
    with pytest.raises(ValidationError):
        ValoracionTvdRequest(acta_comite="Acta 3", fecha_acta=_HOY, fundamento=" corto" + " " * 20)
    acto = ValoracionTvdRequest(
        acta_comite=" Acta 3 ", fecha_acta=_HOY, fundamento=" " + "f" * 20 + " "
    )
    assert (acto.acta_comite, acto.fundamento) == ("Acta 3", "f" * 20)


def test_seleccion_no_cumple_el_fundamento_con_espacios() -> None:
    with pytest.raises(ValidationError):
        SeleccionValoracionRequest(accion="descartar", fundamento="corto" + " " * 10)
    assert (
        SeleccionValoracionRequest(accion="conservar", fundamento="  muestra aleatoria ").fundamento
        == "muestra aleatoria"
    )


# -- decisión sobre un vencimiento y lote de eliminación ---------------------------------------


def test_decision_recorta_el_motivo_y_uno_vacio_es_ninguno() -> None:
    manana = local_today() + timedelta(days=1)
    aplazada = DisposicionDecisionCreate(
        fase="gestion",
        decision="aplazada",
        motivo="  esperar al Comité de marzo  ",
        revisar_de_nuevo_el=manana,
    )
    assert aplazada.motivo == "esperar al Comité de marzo"
    assert (
        DisposicionDecisionCreate(fase="central", decision="confirmada", motivo="   ").motivo
        is None
    )


def test_lote_no_cumple_el_codigo_con_espacios() -> None:
    ids = [uuid.uuid4()]
    with pytest.raises(ValidationError):
        LoteEliminacionCreate(codigo=" L1 ", expediente_ids=ids)
    assert LoteEliminacionCreate(codigo=" LOTE-1 ", expediente_ids=ids).codigo == "LOTE-1"
