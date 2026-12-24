# Docuboto — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
# Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
# Contacto: aurigadl@gmail.com
#
# Software libre: este archivo se distribuye bajo la Licencia Pública General
# Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
# conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
# SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.

"""Lo que solo exigían los proxies de la bandeja, exigido ahora por la app.

Con el BFF único (ADR-056) el navegador llega a `/api/v1/documents/…` sin pasar
por un proxy por endpoint. Lo que esos proxies recortaban o saneaban y la app no
comprobaba se fija aquí, para cualquier llamante:

- el motivo de una reclasificación, el de una corrección del vencimiento, el
  fundamento del acto de publicación y la causal de una anulación se miden sin
  los blancos de los extremos: de solo espacios no motivan nada;
- el cuerpo HTML de una Salida/Interno sale saneado en `observations_html`, sea
  cual sea el camino por el que se guardó.
"""

import uuid
from datetime import UTC, datetime

import pytest
from pydantic import ValidationError

from document.schemas.anulacion import AnulacionSolicitud
from document.schemas.document import (
    DocumentResponse,
    DueDateRequest,
    PublicacionRequest,
    ReclassifyRequest,
)

# -- textos motivados ------------------------------------------------------------


def test_reclasificar_exige_un_motivo_con_texto() -> None:
    with pytest.raises(ValidationError):
        ReclassifyRequest(nivel_seguridad=1, motivo="   ")
    assert ReclassifyRequest(nivel_seguridad=1, motivo="  Revisión  ").motivo == "Revisión"


def test_corregir_el_vencimiento_cuenta_diez_caracteres_de_texto() -> None:
    with pytest.raises(ValidationError):
        DueDateRequest(motivo="  corto     ", business_days=5)
    ok = DueDateRequest(motivo="  Prórroga del art. 14  ", business_days=5)
    assert ok.motivo == "Prórroga del art. 14"


@pytest.mark.parametrize("publicar", [True, False])
def test_el_fundamento_de_publicacion_no_es_solo_espacios(publicar: bool) -> None:
    # Obligatorio en los DOS sentidos: retirar también se explica.
    with pytest.raises(ValidationError):
        PublicacionRequest(publicar=publicar, fundamento="    ")
    ok = PublicacionRequest(publicar=publicar, fundamento=" Ley 1712 art. 9 ")
    assert ok.fundamento == "Ley 1712 art. 9"


def test_la_causal_de_anulacion_no_es_solo_espacios() -> None:
    with pytest.raises(ValidationError):
        AnulacionSolicitud(causal="   ")
    assert AnulacionSolicitud(causal=" ERR_DIG ").causal == "ERR_DIG"


# -- el cuerpo rico sale saneado -------------------------------------------------


def _respuesta(doc_type: str, observations: str | None) -> DocumentResponse:
    ahora = datetime.now(tz=UTC)
    return DocumentResponse(
        id=uuid.uuid4(),
        tracking_number="2026-X-S-000001",
        doc_type=doc_type,
        year=2026,
        sequence=1,
        subject="Oficio",
        doc_class=None,
        origin_dept=None,
        dest_dept=None,
        sender_name=None,
        sender_entity=None,
        status="registered",
        pages=1,
        nivel_seguridad=1,
        observations=observations,
        registered_by=None,
        registered_at=ahora,
        updated_at=ahora,
        deadline={"status": "none"},
    )


@pytest.mark.parametrize("doc_type", ["S", "I"])
def test_el_cuerpo_de_salida_e_interno_sale_saneado(doc_type: str) -> None:
    # `observations` pudo guardarse sin pasar por el alta (PATCH, lote,
    # importación): lo que se ofrece para pintar como HTML es la versión saneada.
    doc = _respuesta(doc_type, '<p onclick="x()">Hola</p><script>alert(1)</script>')
    cuerpo = doc.model_dump()
    assert cuerpo["observations_html"] == "<p>Hola</p>"
    # El original no se toca: es el dato guardado.
    assert cuerpo["observations"].startswith('<p onclick="x()">')


def test_una_entrada_no_tiene_version_html() -> None:
    assert _respuesta("E", "<b>texto plano</b>").model_dump()["observations_html"] is None


def test_sin_cuerpo_la_version_html_es_vacia() -> None:
    assert _respuesta("S", None).observations_html == ""
