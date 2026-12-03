# OrpycaMCP — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
# Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
# Contacto: aurigadl@gmail.com
#
# Software libre: este archivo se distribuye bajo la Licencia Pública General
# Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
# conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
# SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.

"""Las lápidas del lote ejecutado y su sello (ADR-050).

Tras ejecutar un lote, lo destruido solo sobrevive como lápidas (`expediente_lapida`). Su
XML (`construir_lapidas_xml`) es lo que el sello `elimination_executed` conserva junto al
acta. Se prueba:

* **El XML es determinista**: sin instante propio, regenerarlo da los mismos bytes (y la
  misma huella), así que un reintento no produce un documento distinto.
* **Una lápida por expediente, en orden de código**, bajo su namespace versionado.
* **`sellar_lapidas`** es best-effort y nunca lanza: sube el XML una sola vez, pide el sello
  con dueño `lote`, anota la petición de forma idempotente (sin asiento fantasma) y, si
  falla, programa el reintento con backoff hasta agotarse con su asiento.
"""

from __future__ import annotations

import uuid
import xml.etree.ElementTree as ET
from datetime import UTC, date, datetime
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from archive.services.archive_service import ArchiveService
from archive.services.eliminacion_acta import construir_lapidas_xml
from docuboto.config import archive as settings
from storage.api import SealInvalidError, SealRequestOutcome, UploadedFile

NS = "urn:orpycamcp:eliminacion-lapidas:v1"
LOTE = uuid.uuid4()


def _lote(**extra) -> dict:
    return {
        "id": LOTE,
        "codigo": "LOTE-2026-001",
        "estado": "ejecutado",
        "acta_comite": "Acta 07 del Comité",
        "acto_administrativo": "Resolución 512 de 2026",
        "ejecutado_at": datetime(2026, 9, 10, 12, 0, tzinfo=UTC),
        "tombstones_file_id": None,
        "tombstones_seal_requested_at": None,
        "tombstones_seal_request_intentos": 0,
        **extra,
    }


def _lapida(code: str, **extra) -> dict:
    return {
        "expediente_id": uuid.uuid4(),
        "expediente_code": code,
        "trd_serie_code": "DEM-100",
        "fecha_extrema_inicial": date(2020, 1, 1),
        "fecha_extrema_final": date(2020, 12, 31),
        "radicados_eliminados": 12,
        "anexos_eliminados": 30,
        "eliminado_por": uuid.uuid4(),
        "eliminado_at": datetime(2026, 9, 10, 11, 0, tzinfo=UTC),
        **extra,
    }


# ── El XML ───────────────────────────────────────────────────────────────────


def test_el_xml_va_bajo_su_namespace_con_el_lote_y_el_acta() -> None:
    raiz = ET.fromstring(
        construir_lapidas_xml(lote=_lote(), acta_sha256="c" * 64, lapidas=[_lapida("EXP-1")])
    )

    assert raiz.tag == f"{{{NS}}}lapidas"
    assert raiz.get("total") == "1"
    lote = raiz.find(f"{{{NS}}}lote")
    assert lote.findtext(f"{{{NS}}}loteCodigo") == "LOTE-2026-001"
    assert lote.findtext(f"{{{NS}}}actaSha256") == "c" * 64
    assert lote.findtext(f"{{{NS}}}actoAdministrativo") == "Resolución 512 de 2026"
    assert lote.findtext(f"{{{NS}}}ejecutadoAt") == "2026-09-10T12:00:00+00:00"


def test_una_lapida_por_fila_en_orden_de_codigo_no_de_llegada() -> None:
    filas = [_lapida("EXP-C"), _lapida("EXP-A"), _lapida("EXP-B")]
    raiz = ET.fromstring(construir_lapidas_xml(lote=_lote(), acta_sha256="c" * 64, lapidas=filas))

    lapidas = raiz.findall(f"{{{NS}}}lapida")
    assert [e.findtext(f"{{{NS}}}expedienteCode") for e in lapidas] == ["EXP-A", "EXP-B", "EXP-C"]
    assert raiz.get("total") == "3"
    primera = lapidas[0]
    assert primera.findtext(f"{{{NS}}}expedienteId") == str(filas[1]["expediente_id"])
    assert primera.findtext(f"{{{NS}}}radicadosEliminados") == "12"
    assert primera.findtext(f"{{{NS}}}fechaExtremaFinal") == "2020-12-31"


def test_el_xml_es_determinista_byte_a_byte() -> None:
    """Sin instante de generación propio: el mismo conjunto, en cualquier orden, da los
    mismos bytes — un reintento no cambia la huella de lo sellado."""
    filas = [_lapida("EXP-B"), _lapida("EXP-A")]
    uno = construir_lapidas_xml(lote=_lote(), acta_sha256="c" * 64, lapidas=filas)
    dos = construir_lapidas_xml(lote=_lote(), acta_sha256="c" * 64, lapidas=list(reversed(filas)))

    assert isinstance(uno, bytes)
    assert uno == dos


def test_un_campo_ausente_va_vacio_no_inventado() -> None:
    raiz = ET.fromstring(
        construir_lapidas_xml(
            lote=_lote(ejecutado_at=None),
            acta_sha256="",
            lapidas=[_lapida("EXP-1", trd_serie_code=None)],
        )
    )
    assert raiz.find(f"{{{NS}}}lote").findtext(f"{{{NS}}}ejecutadoAt") == ""
    assert raiz.find(f"{{{NS}}}lapida").findtext(f"{{{NS}}}trdSerieCode") == ""


# ── `sellar_lapidas` ─────────────────────────────────────────────────────────


def _servicio(lote: dict | None, *, releido: dict | None = None, marca: int = 1):
    conn = AsyncMock()
    conn.execute.return_value = "UPDATE 1"
    conn.transaction = MagicMock(return_value=AsyncMock())
    servicio = ArchiveService(conn, "demo")
    repo = MagicMock()
    lecturas = [lote] if releido is None else [lote, releido]
    repo.get_lote_row = AsyncMock(side_effect=lecturas)
    repo.get_acta_eliminacion = AsyncMock(return_value={"acta_sha256": "c" * 64})
    repo.list_lapidas_de_lote = AsyncMock(return_value=[_lapida("EXP-1")])
    repo.set_tombstones_file = AsyncMock()
    repo.mark_tombstones_seal_requested = AsyncMock(return_value=marca)
    repo.bump_tombstones_seal_request = AsyncMock()
    servicio._repo = repo
    return servicio, conn


def _asientos(conn, accion: str) -> list[tuple]:
    return [
        c.args
        for c in conn.execute.call_args_list
        if isinstance(c.args[0], str)
        and "INSERT INTO public.audit_log" in c.args[0]
        and c.args[5] == accion
    ]


def _subida(file_id: uuid.UUID):
    return patch(
        "storage.api.upload_system_artifact",
        AsyncMock(return_value=UploadedFile(file_id=file_id)),
    )


def _sello(outcome=None, *, error: Exception | None = None):
    mock = AsyncMock(side_effect=error) if error is not None else AsyncMock(return_value=outcome)
    return patch("storage.api.seal", mock)


@pytest.mark.asyncio
async def test_sube_el_xml_una_vez_y_pide_el_sello_del_lote() -> None:
    file_id = uuid.uuid4()
    seal_id = uuid.uuid4()
    servicio, conn = _servicio(_lote(), releido=_lote(tombstones_file_id=file_id))
    actor = uuid.uuid4()

    with _subida(file_id) as subir, _sello(SealRequestOutcome(seal_id, "pending", True)) as pedir:
        resultado = await servicio.sellar_lapidas(LOTE, actor=actor)

    assert resultado == "pedido"
    subida = subir.await_args.kwargs
    assert subida["filename"] == "lapidas-LOTE-2026-001.xml"
    assert subida["data"] == construir_lapidas_xml(
        lote=_lote(),
        acta_sha256="c" * 64,
        lapidas=[servicio._repo.list_lapidas_de_lote.return_value[0]],
    )
    servicio._repo.set_tombstones_file.assert_awaited_once_with(LOTE, file_id)
    kwargs = pedir.await_args.kwargs
    assert kwargs["event"] == "elimination_executed"
    assert (kwargs["owner_type"], kwargs["owner_id"]) == ("lote", str(LOTE))
    assert kwargs["retencion_anios"] == 100
    assert kwargs["requested_by"] == str(actor)
    [artefacto] = kwargs["artifacts"]
    assert (artefacto.file_id, artefacto.role) == (file_id, "tombstones")
    servicio._repo.mark_tombstones_seal_requested.assert_awaited_once_with(LOTE, seal_id)
    [asiento] = _asientos(conn, "archive.eliminacion_lapidas_seal_requested")
    assert str(seal_id) in asiento[8] and str(file_id) in asiento[8]


@pytest.mark.asyncio
async def test_con_el_xml_ya_subido_no_lo_regenera() -> None:
    """El reintento sella el MISMO archivo: no sube otro (otra huella, otro `files.id`)."""
    file_id = uuid.uuid4()
    servicio, _ = _servicio(_lote(tombstones_file_id=file_id))

    with (
        _subida(uuid.uuid4()) as subir,
        _sello(SealRequestOutcome(uuid.uuid4(), "pending", True)) as pedir,
    ):
        resultado = await servicio.sellar_lapidas(LOTE, actor=None)

    assert resultado == "pedido"
    subir.assert_not_awaited()
    assert pedir.await_args.kwargs["artifacts"][0].file_id == file_id


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "lote",
    [
        None,
        _lote(estado="avalado"),
        _lote(tombstones_seal_requested_at=datetime(2026, 9, 11, tzinfo=UTC)),
    ],
    ids=["sin_lote", "no_ejecutado", "ya_pedido"],
)
async def test_sin_nada_que_pedir_se_omite(lote) -> None:
    servicio, _ = _servicio(lote)

    with (
        _subida(uuid.uuid4()) as subir,
        _sello(SealRequestOutcome(uuid.uuid4(), "pending", True)) as pedir,
    ):
        resultado = await servicio.sellar_lapidas(LOTE, actor=None)

    assert resultado == "omitido"
    subir.assert_not_awaited()
    pedir.assert_not_awaited()


@pytest.mark.asyncio
async def test_la_marca_idempotente_no_deja_asiento_fantasma() -> None:
    servicio, conn = _servicio(_lote(tombstones_file_id=uuid.uuid4()), marca=0)

    with _sello(SealRequestOutcome(uuid.uuid4(), "pending", False)):
        resultado = await servicio.sellar_lapidas(LOTE, actor=None)

    assert resultado == "omitido"
    assert _asientos(conn, "archive.eliminacion_lapidas_seal_requested") == []


@pytest.mark.asyncio
async def test_un_rechazo_programa_el_reintento() -> None:
    servicio, conn = _servicio(_lote(tombstones_file_id=uuid.uuid4()))

    with _sello(error=SealInvalidError("archivo inexistente")):
        resultado = await servicio.sellar_lapidas(LOTE, actor=None)

    assert resultado == "pendiente"
    kwargs = servicio._repo.bump_tombstones_seal_request.await_args.kwargs
    assert kwargs["motivo"] == "sello_invalido"
    assert kwargs["agotado"] is False
    assert kwargs["proximo_at"] > datetime.now(tz=UTC)
    assert _asientos(conn, "archive.eliminacion_lapidas_seal_request_agotado") == []


@pytest.mark.asyncio
async def test_agotados_los_intentos_deja_asiento_de_sistema() -> None:
    servicio, conn = _servicio(
        _lote(
            tombstones_file_id=uuid.uuid4(),
            tombstones_seal_request_intentos=settings.indice_reconciliation_max_intentos - 1,
        )
    )

    with _sello(error=SealInvalidError("x")):
        resultado = await servicio.sellar_lapidas(LOTE, actor=None)

    assert resultado == "agotado"
    kwargs = servicio._repo.bump_tombstones_seal_request.await_args.kwargs
    assert kwargs["agotado"] is True and kwargs["proximo_at"] is None
    [asiento] = _asientos(conn, "archive.eliminacion_lapidas_seal_request_agotado")
    assert asiento[4] == "system"
    assert asiento[6] == "eliminacion_lote"


@pytest.mark.asyncio
async def test_una_excepcion_imprevista_NUNCA_se_propaga() -> None:
    servicio, _ = _servicio(_lote())

    with patch("storage.api.upload_system_artifact", AsyncMock(side_effect=RuntimeError("boom"))):
        resultado = await servicio.sellar_lapidas(LOTE, actor=None)

    assert resultado == "pendiente"
    assert (
        servicio._repo.bump_tombstones_seal_request.await_args.kwargs["motivo"] == "sello_excepcion"
    )


@pytest.mark.asyncio
async def test_si_ni_siquiera_se_lee_el_lote_queda_pendiente_sin_anotar() -> None:
    servicio, _ = _servicio(None)
    servicio._repo.get_lote_row = AsyncMock(side_effect=RuntimeError("sin base"))

    resultado = await servicio.sellar_lapidas(LOTE, actor=None)

    assert resultado == "pendiente"
    servicio._repo.bump_tombstones_seal_request.assert_not_awaited()
