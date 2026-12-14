# Docuboto — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
# Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
# Contacto: aurigadl@gmail.com
#
# Software libre: este archivo se distribuye bajo la Licencia Pública General
# Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
# conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
# SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.

"""El cuerpo rico de un borrador se sanea en la app, para cualquier llamante.

Lo saneaba solo el proxy de la pantalla de borradores; con el BFF único
(ADR-056) el navegador llega a `/api/v1/borradores` sin él, y quien llamaba a
la API por otro camino ya guardaba el HTML tal cual. El control vive ahora en
la puerta del dato: `BorradorCreate`, `BorradorUpdate`, `CombinarResponse` y el
cuerpo que el servidor combina al crear, con el mismo saneador que el alta de
documentos (`document.core.html_sanitizer`).
"""

import uuid
from datetime import UTC, datetime

import pytest

from document.core.html_sanitizer import sanitize_html
from tests.document.conftest import TENANT_HEADERS

# El saneador en sí lo prueba `test_html_sanitizer.py`; aquí, lo propio del borrador.


def test_conserva_los_marcadores_de_combinacion() -> None:
    assert sanitize_html("<p>Señor *NOM_R*</p>") == "<p>Señor *NOM_R*</p>"


def test_es_idempotente() -> None:
    # Se sanea en CADA guardado: un `&` de un enlace no puede crecer a
    # `&amp;amp;` de una edición a la siguiente.
    sucio = '<p>a < b <a href="https://a.co?x=1&y=2">l</a><script>x</script></p>'
    una = sanitize_html(sucio)
    assert sanitize_html(una) == una


# -- los esquemas de entrada y la combinación -------------------------------------


def test_borrador_create_y_update_sanean_el_cuerpo() -> None:
    from document.schemas.borrador import BorradorCreate, BorradorUpdate

    crear = BorradorCreate(subject="Oficio", cuerpo="<p>ok</p><script>alert(1)</script>")
    assert crear.cuerpo == "<p>ok</p>"
    editar = BorradorUpdate(cuerpo='<p onclick="x()">ok</p>')
    assert editar.cuerpo == "<p>ok</p>"
    # Un cuerpo que se queda en nada es «sin cuerpo», no un párrafo vacío.
    assert BorradorUpdate(cuerpo="<p></p>").cuerpo is None


def test_combinar_response_sanea_lo_que_va_al_editor() -> None:
    # Los datos combinados vienen de terceros (el remitente de un radicado).
    from document.schemas.borrador import CombinarResponse

    r = CombinarResponse(cuerpo="<p>Señor <img src=x onerror=alert(1)>Ana</p>", faltantes=[])
    assert r.cuerpo == "<p>Señor Ana</p>"


def _capturar_insert(monkeypatch) -> dict:
    """Sustituye `insert_borrador` y devuelve lo que el servicio manda guardar."""
    from document.repositories.borrador_repository import BorradorRepository

    guardado: dict = {}
    ahora = datetime.now(tz=UTC)

    async def _insert(self, datos: dict) -> dict:
        guardado.update(datos)
        return {
            "id": uuid.uuid4(),
            "doc_type": datos["doc_type"],
            "subject": datos["subject"],
            "dest_dept": None,
            "dest_dept_code": None,
            "cuerpo": datos["cuerpo"],
            "plantilla_id": None,
            "radicado_padre_id": None,
            "nivel_seguridad": 1,
            "estado": "borrador",
            "radicado_id": None,
            "creado_por": None,
            "created_at": ahora,
            "updated_at": ahora,
            "faltantes": [],
        }

    monkeypatch.setattr(BorradorRepository, "insert_borrador", _insert)
    return guardado


_CLEARANCE_ROW = {"is_root": False, "max_level": 3}


@pytest.mark.asyncio
async def test_post_borradores_guarda_el_cuerpo_saneado(client_with_conn, monkeypatch) -> None:
    guardado = _capturar_insert(monkeypatch)
    client, mock_conn = client_with_conn
    mock_conn.fetchrow.return_value = _CLEARANCE_ROW

    resp = await client.post(
        "/api/v1/borradores",
        json={
            "doc_type": "S",
            "subject": "Oficio",
            "cuerpo": '<p>Texto</p><script>alert(1)</script><a href="javascript:x()">l</a>',
        },
        headers=TENANT_HEADERS,
    )

    assert resp.status_code == 201, resp.text
    assert guardado["cuerpo"] == "<p>Texto</p><a>l</a>"
    assert resp.json()["cuerpo"] == "<p>Texto</p><a>l</a>"


@pytest.mark.asyncio
async def test_el_cuerpo_que_combina_el_servidor_tambien_se_sanea(
    client_with_conn, monkeypatch
) -> None:
    # Sin `cuerpo`, el servidor guarda la plantilla combinada: la misma puerta.
    guardado = _capturar_insert(monkeypatch)
    client, mock_conn = client_with_conn
    pid = uuid.uuid4()
    mock_conn.fetchrow.side_effect = [
        _CLEARANCE_ROW,
        {
            "id": pid,
            "nombre": "Oficio",
            "tipo_documental": None,
            "cuerpo": "<p>Cordial saludo</p><iframe src='https://evil'></iframe>",
            "activo": True,
            "created_at": datetime.now(tz=UTC),
            "es_global": True,
            "creado_por": None,
        },
        {"codigo": None},  # dependencia productora del llamante (E23)
    ]

    resp = await client.post(
        "/api/v1/borradores",
        json={"doc_type": "S", "subject": "Oficio", "plantilla_id": str(pid)},
        headers=TENANT_HEADERS,
    )

    assert resp.status_code == 201, resp.text
    assert guardado["cuerpo"] == "<p>Cordial saludo</p>"
