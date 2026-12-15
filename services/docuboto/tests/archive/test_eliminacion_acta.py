# OrpycaMCP — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
# Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
# Contacto: aurigadl@gmail.com
#
# Software libre: este archivo se distribuye bajo la Licencia Pública General
# Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
# conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
# SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.

"""El acta de eliminación — RF-TRD-07, fase 4 de 5.

**El acta es lo que sobrevive a lo eliminado.** Cuando la fase 5 borre los
bytes, será —junto con la lápida y el `audit_log`— la única constancia de qué se
destruyó. Lo que se prueba es lo que hace que sirva para eso:

* **El inventario va COMPLETO**, sin recortar por clearance: un acta a la que le
  faltan los clasificados no da fe de nada. Lo que se acota es **quién la lee**,
  y el umbral se DERIVA del contenido (el nivel más alto del inventario), nunca
  de un campo declarado.
* **Se genera una sola vez**: regenerarla produciría otro instante y otro SHA
  para una eliminación que ya tenía el suyo.
* **Su SHA-256 va al `audit_log`**, que es indeleble: un acta alterada
  saltándose el trigger seguiría delatándose contra ese número.
* **El sellado no bloquea** — y cuando falla, el acta queda con el motivo a la
  vista en vez de con un estado mudo.
* **El XML es canónico y determinista**: dos construcciones con los mismos datos
  dan la misma cadena byte a byte, o el SHA no significa nada.
"""

import hashlib
import uuid
from datetime import UTC, date, datetime
from unittest.mock import AsyncMock, patch

import pytest

from archive.schemas.archive import ActaEliminacionCreate
from archive.services.eliminacion_acta import construir_acta_xml
from storage.api import SealInvalidError, SealRequestOutcome
from tests.archive.conftest import TENANT_HEADERS

LOTE = uuid.uuid4()
BASE = f"/api/v1/eliminacion/lotes/{LOTE}"
CUERPO = {"metodo_borrado": "Borrado seguro de los objetos y picado de soportes"}
_CLEARANCE = {"is_root": False, "max_level": 3}


def _lote_row(estado="avalado") -> dict:
    return {
        "id": LOTE,
        "codigo": "LOTE-2026-001",
        "estado": estado,
        "observaciones": None,
        "creado_por": uuid.uuid4(),
        "creado_at": datetime(2026, 8, 1, tzinfo=UTC),
        "publicado_at": datetime(2026, 8, 2, tzinfo=UTC),
        "publicado_hasta": date(2026, 8, 15),
        "acta_comite": "Acta 07 del Comité",
        "fecha_aval": date(2026, 8, 20),
        "acto_administrativo": "Resolución 512 de 2026",
        "avalado_por": uuid.uuid4(),
        "ejecutado_at": None,
        "anulado_motivo": None,
    }


def _item(*, code="EXP-2020-0001", nivel=1) -> dict:
    return {
        "expediente_id": uuid.uuid4(),
        "expediente_code": code,
        "expediente_nombre": "Contratos 2020",
        "trd_serie_code": "DEM-100",
        "disposition_code": "E",
        "fecha_vencimiento": date(2026, 1, 1),
        "fecha_extrema_inicial": date(2020, 1, 1),
        "fecha_extrema_final": date(2020, 12, 31),
        "nivel_seguridad": nivel,
        "radicados_incluidos": 12,
    }


def _fetch_items_sin_soportes(sql, *args):
    """`fetch` del acta: el inventario del lote y, aparte, las bajas de soporte congeladas (C14,
    ADR-043) -- aquí ninguna constancia cita estos expedientes."""
    return [] if "eliminacion_lote_soporte_citado" in str(sql) else [_item()]


def _acta_row(*, firma_estado="pendiente_firma", last_error=None) -> dict:
    xml = construir_acta_xml(
        lote=_lote_row(),
        items=[_item()],
        tenant_slug="demo",
        metodo_borrado=CUERPO["metodo_borrado"],
        observaciones=None,
        generado_por=str(uuid.uuid4()),
        generado_ts=datetime(2026, 8, 29, tzinfo=UTC),
    )
    return {
        "lote_id": LOTE,
        "acta_xml": xml,
        "acta_sha256": hashlib.sha256(xml.encode("utf-8")).hexdigest(),
        "metodo_borrado": CUERPO["metodo_borrado"],
        "observaciones": None,
        "generado_por": uuid.uuid4(),
        "generado_at": datetime(2026, 8, 29, tzinfo=UTC),
        "firma_estado": firma_estado,
        "firma_id": uuid.uuid4() if firma_estado == "firmado" else None,
        "firmado_file_id": "k" if firma_estado == "firmado" else None,
        "xades_level": "XAdES-B" if firma_estado == "firmado" else None,
        "acreditado": False,
        "last_error": last_error,
        "firmado_at": datetime(2026, 8, 29, tzinfo=UTC) if firma_estado == "firmado" else None,
        # La petición del sello del acta (ADR-050). `None` = firmada pero todavía
        # sin sello pedido, que es el estado en el que la petición actúa.
        "seal_requested_at": None,
        "seal_id": None,
        "seal_request_intentos": 0,
        "seal_request_ultimo_error": None,
        "seal_request_agotado": False,
    }


class _Firmada:
    firma_id = uuid.uuid4()
    firmado_file_id = "acta-eliminacion-x-firmado.xml"
    xades_level = "XAdES-B"
    acreditado = False


class _Outcome:
    def __init__(self, *, signed=None, seal_absent=False):
        self.signed = signed
        self.seal_absent = seal_absent


#: Lo que storage dice de los sellos del lote (`storage_api.get_seals`). Sin base en
#: el carril unit: por omisión ninguno; la prueba que quiera uno lo declara.
_SELLOS_DEL_LOTE: list[dict] = []


@pytest.fixture(autouse=True)
def _storage_sin_base():
    """`get_acta_eliminacion` pregunta a storage por el sello del lote y el disparo
    post-firma lo pide (`storage_api.seal`): ambos sin red ni base."""
    _SELLOS_DEL_LOTE.clear()

    async def _get_seals(*, tenant_slug, owner_type, owner_id):
        return list(_SELLOS_DEL_LOTE)

    with (
        patch("storage.api.get_seals", AsyncMock(side_effect=_get_seals)),
        patch(
            "storage.api.seal",
            AsyncMock(return_value=SealRequestOutcome(uuid.uuid4(), "pending", True)),
        ),
    ):
        yield


def _sellado(signed=None, seal_absent=False):
    """Doble del sellado. `sign_xml_outcome` vive en `app.clients.
    signature_api` y se importa DENTRO del método, así que se parchea ahí."""
    return patch(
        "signature.api.sign_xml_outcome",
        AsyncMock(return_value=_Outcome(signed=signed, seal_absent=seal_absent)),
    )


# ── El XML, que es lo que se firma ───────────────────────────────────────────


def test_el_xml_es_determinista_byte_a_byte() -> None:
    """Dos construcciones con los mismos datos dan la MISMA cadena. Sin esto el
    SHA anclado en la auditoría no significaría nada."""
    args = dict(
        lote=_lote_row(),
        items=[_item(code="B"), _item(code="A")],
        tenant_slug="demo",
        metodo_borrado="Borrado seguro completo",
        observaciones=None,
        generado_por="u-1",
        generado_ts=datetime(2026, 8, 29, tzinfo=UTC),
    )
    assert construir_acta_xml(**args) == construir_acta_xml(**args)


def test_el_inventario_se_ordena_por_codigo_no_por_como_venga() -> None:
    """El orden de la consulta no puede cambiar el documento firmado."""
    lote = _lote_row()
    desordenado = construir_acta_xml(
        lote=lote,
        items=[_item(code="EXP-B"), _item(code="EXP-A")],
        tenant_slug="demo",
        metodo_borrado="Borrado seguro completo",
        observaciones=None,
        generado_por="u-1",
        generado_ts=datetime(2026, 8, 29, tzinfo=UTC),
    )
    ordenado = construir_acta_xml(
        lote=lote,
        items=[_item(code="EXP-A"), _item(code="EXP-B")],
        tenant_slug="demo",
        metodo_borrado="Borrado seguro completo",
        observaciones=None,
        generado_por="u-1",
        generado_ts=datetime(2026, 8, 29, tzinfo=UTC),
    )
    assert desordenado == ordenado
    assert desordenado.index("EXP-A") < desordenado.index("EXP-B")


def test_el_acta_lleva_el_fundamento_y_la_publicidad_previa() -> None:
    """Sin el aval, el acto administrativo y el plazo de publicidad, el acta
    sería un inventario: no acreditaría ni quién autorizó ni que hubo ocasión
    de oponerse."""
    xml = construir_acta_xml(
        lote=_lote_row(),
        items=[_item()],
        tenant_slug="demo",
        metodo_borrado="Borrado seguro completo",
        observaciones=None,
        generado_por="u-1",
        generado_ts=datetime(2026, 8, 29, tzinfo=UTC),
    )
    assert "Acta 07 del Comité" in xml
    assert "Resolución 512 de 2026" in xml
    assert "2026-08-15" in xml  # plazo de oposición
    assert "Borrado seguro completo" in xml


def test_el_acta_declara_el_plazo_EFECTIVO_solo_si_hubo_interrupcion() -> None:
    """ADR-035: si la entidad no fue operativa dentro del plazo, el acta dice
    hasta cuando corrio de verdad; sin interrupcion no añade nada."""
    args = dict(
        lote=_lote_row(),
        items=[_item()],
        tenant_slug="demo",
        metodo_borrado="Borrado seguro completo",
        observaciones=None,
        generado_por="u-1",
        generado_ts=datetime(2026, 8, 29, tzinfo=UTC),
    )
    base = construir_acta_xml(**args)
    ext = construir_acta_xml(
        **args, plazo_efectivo_hasta=date(2026, 8, 18), dias_interrumpido=3
    )
    assert "plazoOposicionEfectivoHasta" not in base
    assert "diasPlazoInterrumpido" not in base
    assert "plazoOposicionEfectivoHasta" in ext and "2026-08-18" in ext
    assert "diasPlazoInterrumpido" in ext


def test_el_inventario_del_acta_NO_se_recorta_por_clasificacion() -> None:
    """Un acta a la que le faltan los expedientes clasificados no da fe de lo
    que se destruyó. Lo que se acota es quién la lee, no lo que dice."""
    xml = construir_acta_xml(
        lote=_lote_row(),
        items=[_item(code="EXP-PUBLICO", nivel=1), _item(code="EXP-RESERVADO", nivel=3)],
        tenant_slug="demo",
        metodo_borrado="Borrado seguro completo",
        observaciones=None,
        generado_por="u-1",
        generado_ts=datetime(2026, 8, 29, tzinfo=UTC),
    )
    assert "EXP-RESERVADO" in xml
    assert "Contratos 2020" in xml
    assert 'total="2"' in xml


# ── Generar el acta ──────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_generar_congela_el_acta_y_ancla_su_sha_en_la_auditoria(client_with_conn) -> None:
    client, mock_conn = client_with_conn
    # `mark_acta_eliminacion_firmada` PARSEA el tag del comando para saber
    # cuántas filas tocó -- es así como se detecta la carrera con la
    # reconciliación, así que el doble tiene que devolverlo de verdad.
    mock_conn.execute.return_value = "UPDATE 1"
    # Un solo valor y no una secuencia: `fetchval` lo usan TRES cosas aquí --
    # el gate de permiso, el MAX(nivel) del inventario y el encadenado de
    # `audit_log`-- y una lista se agota en cuanto cambia el orden interno.
    # `1` sirve a las tres: gate concedido, nivel PÚBLICA, hash previo.
    mock_conn.fetchval.return_value = 1
    mock_conn.fetchrow.side_effect = [
        {"estado": "avalado", "publicado_hasta": date(2026, 8, 15), "publicidad_abierta": False},
        _lote_row(),
        None,  # plazo_oposicion_efectivo (ADR-035): sin interrupcion
        {"id": LOTE},  # INSERT ... RETURNING
        _acta_row(firma_estado="firmado"),  # la relee la petición del sello
        _lote_row(),  # y lee el lote para los metadatos del sello
        _acta_row(firma_estado="firmado"),  # lectura final de la respuesta
        _CLEARANCE,
    ]
    mock_conn.fetch.side_effect = _fetch_items_sin_soportes

    with _sellado(signed=_Firmada()):
        resp = await client.post(f"{BASE}/acta", json=CUERPO, headers=TENANT_HEADERS)

    assert resp.status_code == 201
    asientos = [
        c.args
        for c in mock_conn.execute.call_args_list
        if isinstance(c.args[0], str)
        and "INSERT INTO public.audit_log" in c.args[0]
        and c.args[5] == "archive.eliminacion_acta_generada"
    ]
    assert asientos
    # El SHA viaja en el asiento INDELEBLE, no solo en la fila append-only.
    assert "acta_sha256" in asientos[0][8]


@pytest.mark.asyncio
async def test_un_lote_SIN_aval_no_tiene_nada_que_documentar(client_with_conn) -> None:
    client, mock_conn = client_with_conn
    mock_conn.fetchval.return_value = True
    mock_conn.fetchrow.return_value = {
        "estado": "publicado",
        "publicado_hasta": date(2026, 9, 30),
        "publicidad_abierta": True,
    }

    resp = await client.post(f"{BASE}/acta", json=CUERPO, headers=TENANT_HEADERS)

    assert resp.status_code == 409
    assert resp.json()["detail"]["error"] == "lote_sin_aval"
    assert "publicado" in resp.json()["detail"]["detail"]


@pytest.mark.asyncio
async def test_el_acta_no_se_regenera(client_with_conn) -> None:
    """`ON CONFLICT DO NOTHING` devuelve None: regenerarla produciría otro
    instante y otro SHA para una eliminación que ya tenía el suyo."""
    client, mock_conn = client_with_conn
    mock_conn.fetchval.return_value = True
    mock_conn.fetchrow.side_effect = [
        {"estado": "avalado", "publicado_hasta": date(2026, 8, 15), "publicidad_abierta": False},
        _lote_row(),
        None,  # plazo_oposicion_efectivo (ADR-035): sin interrupcion
        None,  # el INSERT no creó nada
    ]
    mock_conn.fetch.side_effect = _fetch_items_sin_soportes

    resp = await client.post(f"{BASE}/acta", json=CUERPO, headers=TENANT_HEADERS)

    assert resp.status_code == 409
    assert resp.json()["detail"]["error"] == "acta_ya_existe"


@pytest.mark.asyncio
async def test_el_metodo_de_borrado_no_lo_inventa_el_sistema(client_with_conn) -> None:
    """Sin `metodo_borrado` no hay acta: una frase por defecto sería una
    afirmación que nadie hizo sobre un acto irreversible."""
    client, mock_conn = client_with_conn
    mock_conn.fetchval.return_value = True

    resp = await client.post(f"{BASE}/acta", json={}, headers=TENANT_HEADERS)
    assert resp.status_code == 422

    resp = await client.post(
        f"{BASE}/acta", json={"metodo_borrado": "borrar"}, headers=TENANT_HEADERS
    )
    assert resp.status_code == 422


@pytest.mark.asyncio
async def test_un_metodo_de_borrado_relleno_de_espacios_no_basta(client_with_conn) -> None:
    """El mínimo de `metodo_borrado` se cuenta sin los blancos de los extremos.
    Antes lo recortaba solo el proxy de la pantalla (ADR-056)."""
    client, mock_conn = client_with_conn
    mock_conn.fetchval.return_value = True

    resp = await client.post(
        f"{BASE}/acta", json={"metodo_borrado": "   borrar    "}, headers=TENANT_HEADERS
    )

    assert resp.status_code == 422
    mock_conn.fetchrow.assert_not_called()


@pytest.mark.parametrize(("crudas", "quedan"), [("   ", None), ("", None), (" Ver anexo ", "Ver anexo")])
def test_el_acta_recorta_sus_textos_y_unas_observaciones_vacias_son_ninguna(
    crudas: str, quedan: str | None
) -> None:
    acta = ActaEliminacionCreate(metodo_borrado=f"  {CUERPO['metodo_borrado']}  ", observaciones=crudas)
    assert acta.metodo_borrado == CUERPO["metodo_borrado"]
    assert acta.observaciones == quedan


@pytest.mark.asyncio
async def test_generar_el_acta_exige_nivel_3(client_with_conn) -> None:
    client, mock_conn = client_with_conn
    mock_conn.fetchval.return_value = False

    resp = await client.post(f"{BASE}/acta", json=CUERPO, headers=TENANT_HEADERS)
    assert resp.status_code == 403


# ── El sellado, que no bloquea ───────────────────────────────────────────────


@pytest.mark.asyncio
async def test_si_no_hay_sello_el_acta_QUEDA_igual_con_el_motivo_a_la_vista(
    client_with_conn,
) -> None:
    """Un signature-service sin sello no puede costar el acta: ya quedó íntegra
    y su SHA anclado. Lo que sí tiene que quedar es POR QUÉ no se firmó."""
    client, mock_conn = client_with_conn
    # `mark_acta_eliminacion_firmada` PARSEA el tag del comando para saber
    # cuántas filas tocó -- es así como se detecta la carrera con la
    # reconciliación, así que el doble tiene que devolverlo de verdad.
    mock_conn.execute.return_value = "UPDATE 1"
    mock_conn.fetchval.return_value = 1
    mock_conn.fetchrow.side_effect = [
        {"estado": "avalado", "publicado_hasta": date(2026, 8, 15), "publicidad_abierta": False},
        _lote_row(),
        None,  # plazo_oposicion_efectivo (ADR-035): sin interrupcion
        {"id": LOTE},
        _acta_row(last_error="sello_ausente"),
        _CLEARANCE,
    ]
    mock_conn.fetch.side_effect = _fetch_items_sin_soportes

    with _sellado(seal_absent=True):
        resp = await client.post(f"{BASE}/acta", json=CUERPO, headers=TENANT_HEADERS)

    assert resp.status_code == 201
    cuerpo = resp.json()
    assert cuerpo["firma_estado"] == "pendiente_firma"
    assert cuerpo["last_error"] == "sello_ausente"


@pytest.mark.asyncio
async def test_el_acta_se_sella_como_acta_eliminacion_y_sobre_SU_xml(
    client_with_conn,
) -> None:
    """El `objeto_tipo` es el que decide si sale XAdES real o un HMAC: si
    llegara otro, el acta quedaría marcada «firmada» siendo estructuralmente
    más débil, sin error y sin diferencia visible."""
    client, mock_conn = client_with_conn
    # `mark_acta_eliminacion_firmada` PARSEA el tag del comando para saber
    # cuántas filas tocó -- es así como se detecta la carrera con la
    # reconciliación, así que el doble tiene que devolverlo de verdad.
    mock_conn.execute.return_value = "UPDATE 1"
    mock_conn.fetchval.return_value = 1
    mock_conn.fetchrow.side_effect = [
        {"estado": "avalado", "publicado_hasta": date(2026, 8, 15), "publicidad_abierta": False},
        _lote_row(),
        None,  # plazo_oposicion_efectivo (ADR-035): sin interrupcion
        {"id": LOTE},
        _acta_row(firma_estado="firmado"),  # la relee la petición del sello
        _lote_row(),  # y lee el lote para los metadatos del sello
        _acta_row(firma_estado="firmado"),  # lectura final de la respuesta
        _CLEARANCE,
    ]
    mock_conn.fetch.side_effect = _fetch_items_sin_soportes

    with _sellado(signed=_Firmada()) as firmar:
        await client.post(f"{BASE}/acta", json=CUERPO, headers=TENANT_HEADERS)

    kwargs = firmar.await_args.kwargs
    assert kwargs["objeto_tipo"] == "acta_eliminacion"
    assert kwargs["objeto_id"] == str(LOTE)
    # Y firma EL acta, no un resumen ni otra cosa.
    assert "actaEliminacion" in kwargs["payload_xml"]
    assert "Resolución 512 de 2026" in kwargs["payload_xml"]


@pytest.mark.asyncio
async def test_reintentar_una_ya_firmada_no_es_un_error(client_with_conn) -> None:
    client, mock_conn = client_with_conn
    # `mark_acta_eliminacion_firmada` PARSEA el tag del comando para saber
    # cuántas filas tocó -- es así como se detecta la carrera con la
    # reconciliación, así que el doble tiene que devolverlo de verdad.
    mock_conn.execute.return_value = "UPDATE 1"
    mock_conn.fetchval.return_value = 1
    pedida = {**_acta_row(firma_estado="firmado"), "seal_requested_at": datetime.now(tz=UTC)}
    mock_conn.fetchrow.side_effect = [
        pedida,  # el retry lee el acta
        pedida,  # y la relee para responder
        _CLEARANCE,
    ]

    with _sello(SealRequestOutcome(uuid.uuid4(), "pending", True)) as pedir:
        resp = await client.post(f"{BASE}/acta/firmar", headers=TENANT_HEADERS)

    assert resp.status_code == 200
    assert resp.json()["firma_estado"] == "firmado"
    # Firmada Y con su sello pedido: no hay nada que reintentar.
    pedir.assert_not_awaited()


@pytest.mark.asyncio
async def test_reintentar_una_firmada_SIN_sello_pide_el_sello(client_with_conn) -> None:
    """AREA-06-02: `ejecutar` exige el sello, y el único desbloqueo manual
    (`/acta/firmar`) no puede devolver en cuanto ve `firmado` sin pedirlo: un acta
    firmada y sin sello pedido no tendría salida salvo esperar a la reconciliación."""
    client, mock_conn = client_with_conn
    mock_conn.execute.return_value = "UPDATE 1"
    mock_conn.fetchval.return_value = 1
    firmada = _acta_row(firma_estado="firmado")  # seal_requested_at = None
    mock_conn.fetchrow.side_effect = [
        firmada,  # el retry lee el acta
        firmada,  # la petición la relee
        _lote_row(),  # y lee el lote
        firmada,  # y responde
        _CLEARANCE,
    ]

    with _sello(SealRequestOutcome(uuid.uuid4(), "pending", True)) as pedir:
        resp = await client.post(f"{BASE}/acta/firmar", headers=TENANT_HEADERS)

    assert resp.status_code == 200
    pedir.assert_awaited_once()
    assert pedir.await_args.kwargs["owner_type"] == "lote"
    assert pedir.await_args.kwargs["event"] == "elimination_act_signed"


# ── Leerla: entera o nada ────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_el_acta_se_sirve_entera_a_quien_despeja_su_nivel_MAS_ALTO(
    client_with_conn,
) -> None:
    client, mock_conn = client_with_conn
    mock_conn.fetchval.return_value = 3  # gate concedido y MAX(nivel) = 3
    mock_conn.fetchrow.side_effect = [_acta_row(), _CLEARANCE]

    resp = await client.get(f"{BASE}/acta", headers=TENANT_HEADERS)

    assert resp.status_code == 200
    assert "actaEliminacion" in resp.json()["acta_xml"]


@pytest.mark.asyncio
async def test_quien_no_despeja_el_nivel_del_acta_no_la_lee_recortada(
    client_with_conn,
) -> None:
    """403 y no 404: quien pregunta ya veía el lote, así que no se le confirma
    nada nuevo — lo que necesita es entender POR QUÉ, no creer que no existe.
    Y no se sirve recortada: romper la firma sería peor que negarla."""
    client, mock_conn = client_with_conn
    mock_conn.fetchval.return_value = 3  # el acta cubre un CLASIFICADA
    mock_conn.fetchrow.side_effect = [_acta_row(), {"is_root": False, "max_level": 1}]

    resp = await client.get(f"{BASE}/acta", headers=TENANT_HEADERS)

    assert resp.status_code == 403
    assert resp.json()["detail"]["error"] == "acta_sobre_su_clearance"


@pytest.mark.asyncio
async def test_un_lote_sin_acta_todavia_da_404(client_with_conn) -> None:
    client, mock_conn = client_with_conn
    mock_conn.fetchval.return_value = True
    mock_conn.fetchrow.side_effect = [None]

    resp = await client.get(f"{BASE}/acta", headers=TENANT_HEADERS)

    assert resp.status_code == 404
    assert resp.json()["detail"]["error"] == "acta_no_encontrada"


@pytest.mark.asyncio
async def test_una_firma_SIN_artefacto_no_se_marca_firmada(client_with_conn) -> None:
    """Lo destapó mypy, no un test: `firmado_file_id` es `str | None` y el
    código lo daba por presente. Un acta «firmada» cuyo XML firmado no está en
    ninguna parte no se podría verificar nunca más — y el CHECK de la 048 la
    rechazaría con un error opaco. Se trata como fallo del sellado, con motivo.
    """

    class _SinArtefacto:
        firma_id = uuid.uuid4()
        firmado_file_id = None
        xades_level = "XAdES-B"
        acreditado = False

    client, mock_conn = client_with_conn
    mock_conn.execute.return_value = "UPDATE 1"
    mock_conn.fetchval.return_value = 1
    mock_conn.fetchrow.side_effect = [
        {"estado": "avalado", "publicado_hasta": date(2026, 8, 15), "publicidad_abierta": False},
        _lote_row(),
        None,  # plazo_oposicion_efectivo (ADR-035): sin interrupcion
        {"id": LOTE},
        _acta_row(last_error="sellado_sin_artefacto"),
        _CLEARANCE,
    ]
    mock_conn.fetch.side_effect = _fetch_items_sin_soportes

    with _sellado(signed=_SinArtefacto()):
        resp = await client.post(f"{BASE}/acta", json=CUERPO, headers=TENANT_HEADERS)

    assert resp.status_code == 201
    cuerpo = resp.json()
    assert cuerpo["firma_estado"] == "pendiente_firma"
    assert cuerpo["last_error"] == "sellado_sin_artefacto"
    asientos = [
        c.args
        for c in mock_conn.execute.call_args_list
        if isinstance(c.args[0], str)
        and "INSERT INTO public.audit_log" in c.args[0]
        and c.args[5] == "archive.eliminacion_acta_firma_pendiente"
    ]
    assert asientos


# ── El sello del acta (ADR-050, RF-TRD-07) ───────────────────────────────


def _sello(outcome=None, *, error: Exception | None = None):
    """Doble de `storage_api.seal`: devuelve `outcome` o lanza `error`."""
    mock = AsyncMock(side_effect=error) if error is not None else AsyncMock(return_value=outcome)
    return patch("storage.api.seal", mock)


def _entorno_firmada(mock_conn, *, acta: dict | None = None):
    acta = acta or _acta_row(firma_estado="firmado")
    mock_conn.execute.return_value = "UPDATE 1"
    mock_conn.fetchval.return_value = 1
    mock_conn.fetchrow.side_effect = [
        {"estado": "avalado", "publicado_hasta": date(2026, 8, 15), "publicidad_abierta": False},
        _lote_row(),
        None,  # plazo_oposicion_efectivo (ADR-035): sin interrupcion
        {"id": LOTE},
        acta,  # la petición del sello relee el acta
        _lote_row(),  # y el lote
        acta,  # lectura final de la respuesta
        _CLEARANCE,
    ]
    mock_conn.fetch.side_effect = _fetch_items_sin_soportes


def _bumps(mock_conn) -> list[tuple]:
    """Las anotaciones de fallo de la petición: `(sql, lote_id, motivo, proximo_at, agotado)`."""
    return [
        c.args
        for c in mock_conn.execute.call_args_list
        if isinstance(c.args[0], str)
        and "seal_request_ultimo_error = $2" in c.args[0]
        and "eliminacion_acta_firma" in c.args[0]
    ]


def _asientos(mock_conn, accion: str) -> list[tuple]:
    return [
        c.args
        for c in mock_conn.execute.call_args_list
        if isinstance(c.args[0], str)
        and "INSERT INTO public.audit_log" in c.args[0]
        and c.args[5] == accion
    ]


@pytest.mark.asyncio
async def test_el_acta_firmada_pide_su_sello_como_propiedad_del_LOTE(
    client_with_conn,
) -> None:
    """El acta **no pertenece a un expediente**: cubre N, y esos N van a dejar de
    existir — por eso el sello es del lote (`owner_type='lote'`, su id) y no lleva
    `expediente_id`."""
    client, mock_conn = client_with_conn
    _entorno_firmada(mock_conn)
    seal_id = uuid.uuid4()

    with _sellado(signed=_Firmada()), _sello(SealRequestOutcome(seal_id, "pending", True)) as pedir:
        resp = await client.post(f"{BASE}/acta", json=CUERPO, headers=TENANT_HEADERS)

    assert resp.status_code == 201
    kwargs = pedir.await_args.kwargs
    assert kwargs["event"] == "elimination_act_signed"
    assert kwargs["owner_type"] == "lote"
    assert kwargs["owner_id"] == str(LOTE)
    assert "expediente_id" not in kwargs
    # Conservación permanente = el máximo que admite el almacén: Object Lock
    # exige una fecha, no un infinito.
    assert kwargs["retencion_anios"] == 100
    assert kwargs["metadata"]["lote_codigo"] == "LOTE-2026-001"
    [artefacto] = kwargs["artifacts"]
    assert artefacto.role == "acta"
    asientos = _asientos(mock_conn, "archive.eliminacion_acta_seal_requested")
    assert len(asientos) == 1
    assert str(seal_id) in asientos[0][8]
    marca = [
        c.args
        for c in mock_conn.execute.call_args_list
        if isinstance(c.args[0], str) and "SET seal_requested_at = now()" in c.args[0]
    ]
    assert marca and marca[0][1:] == (LOTE, seal_id)


@pytest.mark.asyncio
async def test_el_file_id_se_DERIVA_del_artefacto_firmado(client_with_conn) -> None:
    """Frontera de confianza: sale de `firmado_file_id`, nunca de una entrada externa."""
    client, mock_conn = client_with_conn
    _entorno_firmada(mock_conn)

    with _sellado(signed=_Firmada()), _sello(SealRequestOutcome(uuid.uuid4(), "pending", True)) as pedir:
        await client.post(f"{BASE}/acta", json=CUERPO, headers=TENANT_HEADERS)

    assert pedir.await_args.kwargs["artifacts"][0].file_id == "k"


@pytest.mark.asyncio
async def test_si_la_peticion_falla_el_ACTA_SIGUE_firmada(client_with_conn) -> None:
    """La petición es best-effort y no revierte nada: la firma ya es un hecho
    consumado. Lo que queda es el motivo anotado y su reintento programado."""
    client, mock_conn = client_with_conn
    _entorno_firmada(mock_conn)

    with _sellado(signed=_Firmada()), _sello(error=SealInvalidError("archivo inexistente")):
        resp = await client.post(f"{BASE}/acta", json=CUERPO, headers=TENANT_HEADERS)

    assert resp.status_code == 201
    assert resp.json()["firma_estado"] == "firmado"
    [llamada] = _bumps(mock_conn)
    assert llamada[1] == LOTE
    assert llamada[2] == "sello_invalido"
    assert llamada[3] is not None and llamada[3] > datetime.now(tz=UTC)
    assert llamada[4] is False
    assert _asientos(mock_conn, "archive.eliminacion_acta_seal_requested") == []


@pytest.mark.asyncio
async def test_agotados_los_intentos_el_acta_se_marca_agotada_y_deja_asiento(
    client_with_conn,
) -> None:
    """Sin proximo_at y con asiento de sistema: la visibilidad de un acta que ya no
    se reintenta sola."""
    from docuboto.config import archive as settings

    client, mock_conn = client_with_conn
    previa = {
        **_acta_row(firma_estado="firmado"),
        "seal_request_intentos": settings.indice_reconciliation_max_intentos - 1,
    }
    _entorno_firmada(mock_conn, acta=previa)

    with _sellado(signed=_Firmada()), _sello(error=SealInvalidError("x")):
        await client.post(f"{BASE}/acta", json=CUERPO, headers=TENANT_HEADERS)

    [llamada] = _bumps(mock_conn)
    assert llamada[3] is None and llamada[4] is True
    asientos = _asientos(mock_conn, "archive.eliminacion_acta_seal_request_agotado")
    assert len(asientos) == 1
    assert asientos[0][6] == "eliminacion_lote"


@pytest.mark.asyncio
async def test_sin_firma_NO_se_llega_siquiera_a_pedir_el_sello(client_with_conn) -> None:
    """Verifica al LLAMANTE: si el sellado XAdES no ocurrió, la petición ni se
    invoca. (La guarda interna del propio método se prueba aparte, abajo.)"""
    client, mock_conn = client_with_conn
    mock_conn.execute.return_value = "UPDATE 1"
    mock_conn.fetchval.return_value = 1
    mock_conn.fetchrow.side_effect = [
        {"estado": "avalado", "publicado_hasta": date(2026, 8, 15), "publicidad_abierta": False},
        _lote_row(),
        None,  # plazo_oposicion_efectivo (ADR-035): sin interrupcion
        {"id": LOTE},
        _acta_row(last_error="sello_ausente"),
        _CLEARANCE,
    ]
    mock_conn.fetch.side_effect = _fetch_items_sin_soportes

    with _sellado(seal_absent=True), _sello(SealRequestOutcome(uuid.uuid4(), "pending", True)) as pedir:
        await client.post(f"{BASE}/acta", json=CUERPO, headers=TENANT_HEADERS)

    pedir.assert_not_awaited()


@pytest.mark.asyncio
async def test_el_acta_muestra_el_estado_del_sello_que_dice_storage(client_with_conn) -> None:
    """`seal_status`/`seal_retain_until` salen de storage, no de una copia local:
    `pending` aún no protege nada; solo `sealed` habilita la ejecución."""
    client, mock_conn = client_with_conn
    mock_conn.fetchval.return_value = 3
    mock_conn.fetchrow.side_effect = [_acta_row(firma_estado="firmado"), _CLEARANCE]
    hasta = datetime(2126, 8, 29, tzinfo=UTC)
    _SELLOS_DEL_LOTE.append(
        {"event": "elimination_act_signed", "status": "sealed", "retain_until": hasta}
    )

    resp = await client.get(f"{BASE}/acta", headers=TENANT_HEADERS)

    assert resp.status_code == 200
    assert resp.json()["seal_status"] == "sealed"
    assert resp.json()["seal_retain_until"].startswith("2126-08-29")


@pytest.mark.asyncio
async def test_sin_sello_en_storage_el_acta_no_tiene_estado_de_sello(client_with_conn) -> None:
    """Un sello de OTRO hecho del lote (las lápidas) no se confunde con el del acta."""
    client, mock_conn = client_with_conn
    mock_conn.fetchval.return_value = 3
    mock_conn.fetchrow.side_effect = [_acta_row(firma_estado="firmado"), _CLEARANCE]
    _SELLOS_DEL_LOTE.append(
        {"event": "elimination_executed", "status": "sealed", "retain_until": datetime.now(tz=UTC)}
    )

    resp = await client.get(f"{BASE}/acta", headers=TENANT_HEADERS)

    assert resp.json()["seal_status"] is None
    assert resp.json()["seal_retain_until"] is None


# ── `sellar_acta_eliminacion` ejercido directamente ─────────────────────────


def _servicio(fila: dict | None, *, marca: str = "UPDATE 1"):
    from unittest.mock import MagicMock

    from archive.services.archive_service import ArchiveService

    conn = AsyncMock()
    conn.execute.return_value = marca
    conn.transaction = MagicMock(return_value=AsyncMock())
    servicio = ArchiveService(conn, "demo")
    servicio._repo = MagicMock()
    servicio._repo.get_acta_eliminacion = AsyncMock(return_value=fila)
    servicio._repo.get_lote_row = AsyncMock(return_value=_lote_row())
    servicio._repo.mark_acta_eliminacion_seal_requested = AsyncMock(
        return_value=int(marca.split()[-1])
    )
    servicio._repo.bump_acta_eliminacion_seal_request = AsyncMock()
    return servicio, conn


@pytest.mark.asyncio
async def test_la_guarda_de_la_peticion_no_sella_un_acta_sin_firmar() -> None:
    """La guarda **dentro** del método, ejercida directamente: defensa en
    profundidad para la reconciliación, que llama aquí sin pasar por el sellado.
    La fila lleva `firmado_file_id` A PROPÓSITO: sin él cortaría otra guarda."""
    fila = _acta_row(firma_estado="pendiente_firma")
    fila["firmado_file_id"] = "k"
    servicio, _ = _servicio(fila)

    with _sello(SealRequestOutcome(uuid.uuid4(), "pending", True)) as pedir:
        resultado = await servicio.sellar_acta_eliminacion(LOTE, actor=uuid.uuid4())

    assert resultado == "omitido"
    pedir.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "fila",
    [
        None,
        {**_acta_row(firma_estado="firmado"), "seal_requested_at": datetime(2026, 9, 1, tzinfo=UTC)},
        {**_acta_row(firma_estado="firmado"), "firmado_file_id": None},
    ],
    ids=["sin_acta", "ya_pedido", "sin_artefacto"],
)
async def test_sin_nada_que_pedir_la_peticion_se_omite(fila) -> None:
    servicio, _ = _servicio(fila)

    with _sello(SealRequestOutcome(uuid.uuid4(), "pending", True)) as pedir:
        resultado = await servicio.sellar_acta_eliminacion(LOTE, actor=None)

    assert resultado == "omitido"
    pedir.assert_not_awaited()
    servicio._repo.bump_acta_eliminacion_seal_request.assert_not_awaited()


@pytest.mark.asyncio
async def test_la_marca_idempotente_no_deja_asiento_fantasma() -> None:
    """Disparo post-firma y barrida a la vez: quien anota segundo afecta CERO filas
    y no escribe `archive.eliminacion_acta_seal_requested` sobre lo que no hizo."""
    servicio, conn = _servicio(_acta_row(firma_estado="firmado"), marca="UPDATE 0")

    with _sello(SealRequestOutcome(uuid.uuid4(), "pending", False)):
        resultado = await servicio.sellar_acta_eliminacion(LOTE, actor=None)

    assert resultado == "omitido"
    assert _asientos(conn, "archive.eliminacion_acta_seal_requested") == []


@pytest.mark.asyncio
async def test_desde_la_reconciliacion_el_asiento_es_de_sistema() -> None:
    servicio, conn = _servicio(_acta_row(firma_estado="firmado"))

    with _sello(SealRequestOutcome(uuid.uuid4(), "pending", True)) as pedir:
        resultado = await servicio.sellar_acta_eliminacion(LOTE, actor=None)

    assert resultado == "pedido"
    [asiento] = _asientos(conn, "archive.eliminacion_acta_seal_requested")
    assert asiento[4] == "system"
    from archive.core.constants import SYSTEM_RECONCILER_ID

    assert pedir.await_args.kwargs["requested_by"] == str(SYSTEM_RECONCILER_ID)


@pytest.mark.asyncio
async def test_una_excepcion_imprevista_NUNCA_se_propaga_y_programa_el_reintento() -> None:
    servicio, _ = _servicio(_acta_row(firma_estado="firmado"))

    with _sello(error=RuntimeError("boom")):
        resultado = await servicio.sellar_acta_eliminacion(LOTE, actor=None)

    assert resultado == "pendiente"
    kwargs = servicio._repo.bump_acta_eliminacion_seal_request.await_args.kwargs
    assert kwargs["motivo"] == "sello_excepcion"
    assert kwargs["agotado"] is False and kwargs["proximo_at"] is not None


@pytest.mark.asyncio
async def test_si_ni_siquiera_se_lee_el_acta_queda_pendiente_sin_anotar() -> None:
    servicio, _ = _servicio(None)
    servicio._repo.get_acta_eliminacion = AsyncMock(side_effect=RuntimeError("sin base"))

    resultado = await servicio.sellar_acta_eliminacion(LOTE, actor=None)

    assert resultado == "pendiente"
    servicio._repo.bump_acta_eliminacion_seal_request.assert_not_awaited()
