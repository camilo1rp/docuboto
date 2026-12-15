# Docuboto — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
# Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
# Contacto: aurigadl@gmail.com
#
# Software libre: este archivo se distribuye bajo la Licencia Pública General
# Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
# conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
# SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.

"""Lo que solo exigían los proxies de la bandeja, exigido ahora por la app.

Con el BFF único (ADR-056) el navegador llega a `/api/v1/workflows/…` sin un
proxy por endpoint que recorte el texto o filtre la lista. Aquí se fija:

- el motivo de una reversión y el comentario de un cierre cuentan 5 caracteres
  de texto, sin los blancos de los extremos;
- la causal de una devolución no es solo espacios;
- una cadena de vistos buenos no repite revisor.
"""

import uuid

import pytest
from pydantic import ValidationError

from workflow.schemas.visto_bueno import CadenaCreate
from workflow.schemas.workflow import DevolucionRequest, FinalizarRequest, RollbackRequest


def test_el_motivo_de_la_reversion_cuenta_texto() -> None:
    with pytest.raises(ValidationError):
        RollbackRequest(motivo="  ab     ")
    assert RollbackRequest(motivo="  Error de reparto  ").motivo == "Error de reparto"


def test_el_comentario_de_cierre_cuenta_texto() -> None:
    with pytest.raises(ValidationError):
        FinalizarRequest(comentario="    ok    ", motivo_cierre="otro")
    ok = FinalizarRequest(comentario="  Respondido por oficio  ", motivo_cierre="respondido")
    assert ok.comentario == "Respondido por oficio"


def test_la_causal_de_devolucion_no_es_solo_espacios() -> None:
    with pytest.raises(ValidationError):
        DevolucionRequest(to_dept_code=7, causal="   ")
    assert DevolucionRequest(to_dept_code=7, causal=" DIR_ERR ").causal == "DIR_ERR"


def test_la_cadena_de_vistos_buenos_no_repite_revisor() -> None:
    a, b = uuid.uuid4(), uuid.uuid4()
    with pytest.raises(ValidationError, match="repetidos"):
        CadenaCreate(revisores=[a, b, a])
    assert CadenaCreate(revisores=[a, b]).revisores == [a, b]
