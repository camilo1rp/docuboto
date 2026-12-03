# OrpycaMCP — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
# Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
# Contacto: aurigadl@gmail.com
#
# Software libre: este archivo se distribuye bajo la Licencia Pública General
# Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
# conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
# SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.


"""B4 / ADR-030 §5 — paquete de entrega de la transferencia secundaria.

Cada prueba apunta a una mutación concreta:

* asentar tras servir — mover los asientos fuera de la tx / después de empaquetar.
* quitar el 409 — `componentes_sin_object_lock` (o descargar antes de comprobar que cada
  componente es objeto de un sello ya `sealed`, ADR-050).
* servir una primaria o no recibida — quitar `paquete_solo_secundaria_recibida`.
* no-read-up — quitar el 404 neutro del expediente (o su `max_clearance`).
* sobre «presente» por defecto — la nota debe decir `ausente` para v2/legadas.
* OAI/EAD/CMIS leyendo las tablas de excepción — guardián por fuente.
"""

from __future__ import annotations

import hashlib
import io
import re
import uuid
import xml.etree.ElementTree as ET
import zipfile
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import HTTPException
from httpx import AsyncClient

from archive.core.actor import Actor
from archive.services.paquete_entrega import NS_NOTA
from archive.services.transferencia_service import TransferenciaService
from tests.archive.conftest import TENANT_HEADERS
from tests.archive.test_acta_firma_inobtenible import ADMIN, TENANT, _excepcion_row, _revocada

NOW = datetime.now(tz=UTC)


class _Tx:
    def __init__(self, eventos: list) -> None:
        self._e = eventos

    async def __aenter__(self) -> None:
        self._e.append("tx_in")

    async def __aexit__(self, *a) -> None:
        self._e.append("tx_out")


def _con_sobre(tid, **kw) -> dict:
    return _excepcion_row(tid, **{"sobre_file_id": F_SOBRE, **kw})


def _svc(
    *,
    tipo: str = "secundaria",
    estado: str = "recibida",
    excepciones: list | None = None,
    visible: bool = True,
    personales: list | None = None,
):
    eventos: list = []
    tid = uuid.uuid4()
    conn = MagicMock()
    conn.transaction = MagicMock(side_effect=lambda: _Tx(eventos))
    svc = TransferenciaService(conn, TENANT)
    repo = MagicMock()
    repo.get = AsyncMock(
        return_value={"id": tid, "tipo": tipo, "estado": estado, "expediente_id": uuid.uuid4()}
    )
    repo.get_acta = AsyncMock(
        return_value={
            "acta_fuid_xml": "<fuid>acta</fuid>",
            "acta_fuid_sha256": hashlib.sha256(b"<fuid>acta</fuid>").hexdigest(),
            "indice_version": 1,
        }
    )
    repo.get_acta_firma_seal = AsyncMock(
        return_value={"estado": "firmado", "firmado_file_id": F_ACTA}
    )
    repo.list_acta_firma_personal = AsyncMock(return_value=personales or [])
    repo.list_acta_firma_excepciones = AsyncMock(return_value=excepciones or [])
    svc._repo = repo
    svc._index_repo = MagicMock()
    svc._index_repo.get_version = AsyncMock(
        return_value={"id": uuid.uuid4(), "estado": "firmado", "firmado_file_id": F_IDX}
    )
    archive = MagicMock()
    archive.caller_clearance = AsyncMock(return_value=2)
    archive.get_expediente_by_id = AsyncMock(
        return_value=SimpleNamespace(code="EXP-1") if visible else None
    )
    svc._archive = archive
    return svc, tid, eventos, archive


F_ACTA = uuid.uuid5(uuid.NAMESPACE_URL, "f-acta/acta.xml")
F_IDX = uuid.uuid5(uuid.NAMESPACE_URL, "f-idx/indice.xml")
F_SOBRE = uuid.uuid5(uuid.NAMESPACE_URL, "f-sobre/sobre.xml")
F_SOBREC = uuid.uuid5(uuid.NAMESPACE_URL, "f-sobrec/c.xml")
F_SOBRER = uuid.uuid5(uuid.NAMESPACE_URL, "f-sobrer/r.xml")
ACTA = b"<fuid>acta</fuid>"
SEAL_ID = uuid.uuid5(uuid.NAMESPACE_URL, "seal/EXP-1")
#: El sello del cierre (ADR-050) tal como lo devuelve `storage.api.get_seals`: el índice firmado
#: es uno de sus objetos ya sellados.
SELLO = {
    "id": SEAL_ID,
    "event": "expediente_closed",
    "status": "sealed",
    "retain_until": datetime(2040, 1, 1, tzinfo=UTC),
    "legal_hold": False,
    "deferred_reason": None,
    "manifest_sha256": "b" * 64,
    "sealed_at": datetime(2026, 3, 16, tzinfo=UTC),
    "created_at": datetime(2026, 3, 15, tzinfo=UTC),
    "last_error": None,
    "objects": [
        {"file_id": F_IDX, "role": "index", "name": "indice-firmado.xml", "sha256": "c" * 64,
         "size": 10, "sealed_at": datetime(2026, 3, 16, tzinfo=UTC)},
        {"file_id": uuid.uuid4(), "role": "document", "name": "r/oficio.pdf", "sha256": "d" * 64,
         "size": 20, "sealed_at": datetime(2026, 3, 16, tzinfo=UTC)},
    ],
}


def _externos(
    eventos: list,
    *,
    audit_error: Exception | None = None,
    contenidos: dict | None = None,
    capturas: dict | None = None,
    sellos: list | Exception | None = None,
    sin_sellar: set | None = None,
):
    """`contenidos` cambia lo que ENTREGA el almacén (por file_id); `capturas` cambia la huella que
    el almacén registró al subir (por file_id; `None` = sin huella). Sin cambios coinciden.
    `sin_sellar`: file_ids que NO son objeto de un sello `sealed` (por defecto, todos lo son)."""
    contenidos = contenidos or {}

    def _original(fid: str) -> bytes:
        return ACTA if fid == str(F_ACTA) else f"<c k='{fid}'/>".encode()

    def _bytes(fid: str) -> bytes:
        return contenidos.get(fid, _original(fid))

    async def _dl(*, tenant_slug, file_id):
        eventos.append(("descarga", file_id))
        return _bytes(str(file_id))

    async def _audit(conn, **kw):
        if audit_error is not None:
            raise audit_error
        eventos.append(("audit", kw["action"], kw["payload"]))

    async def _hashes(*, tenant_slug, file_ids):
        res = {fid: hashlib.sha256(_original(fid)).hexdigest() for fid in file_ids}
        res.update(capturas or {})
        return {k: v for k, v in res.items() if v is not None}

    async def _get_seals(*, tenant_slug, owner_type, owner_id):
        assert owner_type == "expediente"
        if isinstance(sellos, Exception):
            raise sellos
        return [SELLO] if sellos is None else sellos

    async def _sealed_files(*, tenant_slug, file_ids, include_pending=False):
        # un sello `pending` aún no está bajo Object Lock: el paquete nunca lo pide
        assert include_pending is False
        eventos.append(("sealed_files", sorted(str(f) for f in file_ids)))
        return {f for f in file_ids if f not in (sin_sellar or set())}

    dl = AsyncMock(side_effect=_dl)
    return (
        patch("storage.api.read_signed_bytes", new=dl),
        _Pila(
            patch("archive.services.transferencia_service.audit.append", new=AsyncMock(side_effect=_audit)),
            patch("storage.api.get_file_hashes", new=AsyncMock(side_effect=_hashes)),
            patch("storage.api.get_seals", new=AsyncMock(side_effect=_get_seals)),
            patch("storage.api.sealed_files", new=AsyncMock(side_effect=_sealed_files)),
        ),
        dl,
    )


class _Pila:
    """Varios `patch` como un único contexto."""

    def __init__(self, *ps) -> None:
        self._ps = ps

    def __enter__(self) -> None:
        for p in self._ps:
            p.__enter__()

    def __exit__(self, *a) -> None:
        for p in reversed(self._ps):
            p.__exit__(*a)


def _abrir(paquete) -> dict[str, bytes]:
    paquete.seek(0)
    with zipfile.ZipFile(io.BytesIO(paquete.read())) as zf:
        return {n: zf.read(n) for n in zf.namelist()}


@pytest.mark.asyncio
async def test_el_paquete_trae_acta_cadena_completa_y_nota_con_huellas() -> None:
    svc, tid, eventos, _ = _svc()
    revocada = _revocada(tid, protegida=True)
    revocada.update(
        sobre_file_id=F_SOBREC, revocacion_sobre_file_id=F_SOBRER, rol="recibe", ordinal=1,
    )
    vigente = _con_sobre(tid, rol="recibe", ordinal=2)
    svc._repo.list_acta_firma_excepciones.return_value = [revocada, vigente]
    dl, au, dlm = _externos(eventos)
    with dl, au:
        paquete, tamano = await svc.paquete_entrega(tid, Actor(id=ADMIN))
    ficheros = _abrir(paquete)
    paquete.close()

    # la protección de CADA componente se pregunta a storage por sus file_id (un solo viaje)
    (consulta,) = [e for e in eventos if e[0] == "sealed_files"]
    assert set(consulta[1]) == {
        str(F_ACTA), str(F_IDX), str(F_SOBREC), str(F_SOBRER), str(F_SOBRE),
        str(revocada["firmado_file_id"]), str(revocada["revocacion_firmado_file_id"]),
    }
    assert tamano > 0
    assert set(ficheros) == {
        "acta/acta-fuid.xml",
        "acta/acta-fuid.xades.xml",
        "indice/indice-electronico.xades.xml",
        "clasificado/constancias/recibe-1.xml",
        "clasificado/revocaciones/recibe-1.xml",
        "clasificado/sobres/recibe-1-constancia.xml",
        "clasificado/sobres/recibe-1-revocacion.xml",
        "clasificado/constancias/recibe-2.xml",
        "clasificado/sobres/recibe-2-constancia.xml",
        "nota-entrega.xml",
        "checksums.txt",
    }
    # el acta viaja TAL CUAL; la nota la referencia por su huella y no la reescribe
    assert ficheros["acta/acta-fuid.xml"] == b"<fuid>acta</fuid>"
    raiz = ET.fromstring(ficheros["nota-entrega.xml"])
    assert raiz.find(f"{{{NS_NOTA}}}acta").get("acta_fuid_sha256") == hashlib.sha256(ACTA).hexdigest()
    # el sello del cierre se REFERENCIA (id y huella del manifiesto), no viaja dentro
    sello = raiz.find(f"{{{NS_NOTA}}}sello")
    assert (sello.get("id"), sello.get("manifest_sha256"), sello.get("incluido_en_paquete")) == (
        str(SEAL_ID), "b" * 64, "no",
    )
    assert sello.get("evento") == "expediente_closed"
    assert sello.get("objetos") == "2"
    assert sello.get("retain_until") == "2040-01-01T00:00:00+00:00"
    assert raiz.find(f"{{{NS_NOTA}}}aip") is None
    assert not any(n.endswith(".zip") for n in ficheros)
    comps = {
        c.get("ruta"): c.attrib for c in raiz.find(f"{{{NS_NOTA}}}componentes")
    }
    for ruta, attrs in comps.items():
        assert attrs["sha256"] == hashlib.sha256(ficheros[ruta]).hexdigest()
    cl = comps["clasificado/sobres/recibe-1-constancia.xml"]
    assert cl["clasificacion"] == "clasificada"
    assert cl["fundamento"] == "Ley 1712/2014 art. 18 lit. a"
    assert cl["acceso"] == "restringido a la entidad receptora"
    assert comps["acta/acta-fuid.xml"]["clasificacion"] == "ninguna"
    # checksums.txt cubre todo salvo a sí mismo
    lineas = ficheros["checksums.txt"].decode().strip().splitlines()
    assert len(lineas) == len(ficheros) - 1
    for ln in lineas:
        h, ruta = re.split(r"\s+", ln, maxsplit=1)
        assert hashlib.sha256(ficheros[ruta]).hexdigest() == h


@pytest.mark.asyncio
async def test_sobre_ausente_se_declara_en_la_nota_y_no_se_inventa() -> None:
    svc, tid, eventos, _ = _svc()
    legada = _excepcion_row(tid, sobre_file_id=None)
    svc._repo.list_acta_firma_excepciones.return_value = [legada]
    dl, au, _m = _externos(eventos)
    with dl, au:
        paquete, _ = await svc.paquete_entrega(tid, Actor(id=ADMIN))
    ficheros = _abrir(paquete)
    paquete.close()
    assert not any(r.startswith("clasificado/sobres/") for r in ficheros)
    comp = next(
        c
        for c in ET.fromstring(ficheros["nota-entrega.xml"]).iter(f"{{{NS_NOTA}}}componente")
        if c.get("ruta") == "clasificado/constancias/recibe-1.xml"
    )
    assert comp.get("sobre") == "ausente"
    # sin sobre no se revela fundamento: no hay asiento de lectura
    assert not [e for e in eventos if e[0] == "audit" and e[1] == "transferencia.acta_fundamento_leido"]


@pytest.mark.asyncio
async def test_los_asientos_van_en_una_tx_y_antes_de_servir() -> None:
    """Mutación «asentar tras servir»: al volver el método, los asientos ya están escritos,
    dentro de UNA tx, y el de generación lleva la huella real de la nota."""
    svc, tid, eventos, _ = _svc()
    svc._repo.list_acta_firma_excepciones.return_value = [_con_sobre(tid)]
    dl, au, _m = _externos(eventos)
    with dl, au:
        paquete, _ = await svc.paquete_entrega(tid, Actor(id=ADMIN))
    ficheros = _abrir(paquete)
    paquete.close()

    marcas = [e if isinstance(e, str) else e[0] + ":" + e[1] if e[0] == "audit" else e[0] for e in eventos]
    assert marcas.count("tx_in") == marcas.count("tx_out") == 1
    dentro = marcas[marcas.index("tx_in") : marcas.index("tx_out")]
    assert dentro == [
        "tx_in",
        "audit:transferencia.acta_fundamento_leido",
        "audit:transferencia.paquete_entrega_generado",
    ]
    leido = next(e for e in eventos if e[0] == "audit" and e[1] == "transferencia.acta_fundamento_leido")
    assert leido[2]["via"] == "paquete"
    gen = next(e for e in eventos if e[0] == "audit" and e[1] == "transferencia.paquete_entrega_generado")
    assert gen[2]["nota_sha256"] == hashlib.sha256(ficheros["nota-entrega.xml"]).hexdigest()
    assert gen[2]["componentes"]["acta/acta-fuid.xml"] == hashlib.sha256(b"<fuid>acta</fuid>").hexdigest()


@pytest.mark.asyncio
async def test_sin_asiento_no_hay_paquete() -> None:
    svc, tid, eventos, _ = _svc()
    svc._repo.list_acta_firma_excepciones.return_value = [_con_sobre(tid)]
    dl, au, _m = _externos(eventos, audit_error=RuntimeError("audit caído"))
    with dl, au, pytest.raises(RuntimeError):
        await svc.paquete_entrega(tid, Actor(id=ADMIN))


F_PERS = uuid.uuid5(uuid.NAMESPACE_URL, "f-pers/personal.xml")
F_OTRO = uuid.uuid5(uuid.NAMESPACE_URL, "f-otro/indice.xml")


def _excepciones(s, filas) -> None:
    s._repo.list_acta_firma_excepciones.return_value = filas


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "mutar",
    # cada mutación devuelve los file_id que quedan FUERA de un sello `sealed`
    [
        pytest.param(lambda s, t: {F_ACTA}, id="sello-del-acta-sin-sello"),
        pytest.param(lambda s, t: setattr(s._repo.get_acta_firma_seal, "return_value",
                     {"estado": "pendiente_firma", "firmado_file_id": None}),
                     id="acta-sin-sellar"),
        pytest.param(lambda s, t: {_con_sobre(t)["firmado_file_id"]}, id="constancia-sin-sello"),
        pytest.param(lambda s, t: {F_SOBRE}, id="sobre-sin-sello"),
        pytest.param(lambda s, t: _excepciones(s, [_con_sobre(
                     t, firma_personal_id=uuid.uuid4(), firmado_personal_file_id=F_PERS)]) or {F_PERS},
                     id="firma-personal-de-la-constancia-sin-sello"),
        pytest.param(lambda s, t: _excepciones(s, [_revocada(t)]) or {
                     _revocada(t)["revocacion_firmado_file_id"]}, id="revocacion-sin-sello"),
        pytest.param(lambda s, t: setattr(s._repo.list_acta_firma_personal, "return_value",
                     [{"rol": "entrega", "firmado_file_id": F_PERS}]) or {F_PERS},
                     id="firma-personal-del-acta-sin-sello"),
        pytest.param(lambda s, t: setattr(s._index_repo.get_version, "return_value",
                     {"id": uuid.uuid4(), "estado": "firmado", "firmado_file_id": F_OTRO}) or {F_OTRO},
                     id="indice-firmado-fuera-del-sello"),
        pytest.param(lambda s, t: setattr(s._index_repo.get_version, "return_value",
                     {"id": uuid.uuid4(), "estado": "pendiente_firma", "firmado_file_id": None}),
                     id="indice-sin-firmar"),
    ],
)
async def test_409_si_algun_componente_no_esta_bajo_object_lock(mutar) -> None:
    """Mutación «quitar el 409»: nada se descarga ni se asienta."""
    svc, tid, eventos, _ = _svc()
    svc._repo.list_acta_firma_excepciones.return_value = [_con_sobre(tid)]
    sin_sellar = mutar(svc, tid) or set()
    dl, au, descargas = _externos(eventos, sin_sellar=sin_sellar)
    with dl, au, pytest.raises(HTTPException) as exc:
        await svc.paquete_entrega(tid, Actor(id=ADMIN))
    assert exc.value.status_code == 409
    assert exc.value.detail["error"] == "componentes_sin_object_lock"
    assert exc.value.detail["componentes"] or exc.value.detail["componentes_clasificados"]
    descargas.assert_not_awaited()
    assert not [e for e in eventos if isinstance(e, tuple) and e[0] == "audit"]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "sellos",
    [
        pytest.param([], id="sin-sello"),
        pytest.param([{**SELLO, "status": "pending", "manifest_sha256": None}], id="sello-pendiente"),
        pytest.param([{**SELLO, "event": "transfer_received"}], id="otro-hecho"),
    ],
)
async def test_sin_sello_del_cierre_confirmado_es_409_expediente_sin_sello(sellos) -> None:
    """ADR-050: el paquete referencia el sello del cierre por su manifiesto; si no está
    `sealed`, no hay paquete. Nada se descarga ni se asienta."""
    svc, tid, eventos, _ = _svc()
    dl, au, descargas = _externos(eventos, sellos=sellos)
    with dl, au, pytest.raises(HTTPException) as exc:
        await svc.paquete_entrega(tid, Actor(id=ADMIN))
    assert exc.value.status_code == 409
    assert exc.value.detail["error"] == "expediente_sin_sello"
    descargas.assert_not_awaited()
    assert not [e for e in eventos if isinstance(e, tuple) and e[0] == "audit"]


@pytest.mark.asyncio
async def test_almacen_que_no_responde_por_el_sello_es_503() -> None:
    svc, tid, eventos, _ = _svc()
    dl, au, descargas = _externos(eventos, sellos=RuntimeError("almacén caído"))
    with dl, au, pytest.raises(HTTPException) as exc:
        await svc.paquete_entrega(tid, Actor(id=ADMIN))
    assert exc.value.status_code == 503
    assert exc.value.detail["error"] == "componente_no_disponible"
    descargas.assert_not_awaited()


@pytest.mark.asyncio
async def test_el_asiento_referencia_el_sello_por_su_id_y_su_manifiesto() -> None:
    svc, tid, eventos, _ = _svc()
    dl, au, _m = _externos(eventos)
    with dl, au:
        paquete, _t = await svc.paquete_entrega(tid, Actor(id=ADMIN))
    paquete.close()
    (generado,) = [e for e in eventos if e[0] == "audit" and e[1] == "transferencia.paquete_entrega_generado"]
    assert generado[2]["sello"] == {"id": str(SEAL_ID), "manifest_sha256": "b" * 64}
    assert "aip" not in generado[2]


@pytest.mark.asyncio
async def test_el_409_agrega_los_clasificados_y_no_enumera_sus_rutas() -> None:
    """Mutación: volver a listar `clasificado/...` en `componentes` (revela cuántas excepciones hay)."""
    svc, tid, eventos, _ = _svc()
    c1 = _con_sobre(tid, rol="recibe", ordinal=1, firmado_file_id=uuid.uuid4())
    c2 = _con_sobre(tid, rol="recibe", ordinal=2, firmado_file_id=uuid.uuid4())
    svc._repo.list_acta_firma_excepciones.return_value = [c1, c2]
    # el índice entregado no es un objeto de un sello `sealed`
    svc._index_repo.get_version.return_value = {
        "id": uuid.uuid4(), "estado": "firmado", "firmado_file_id": F_OTRO,
    }
    dl, au, _m = _externos(
        eventos, sin_sellar={c1["firmado_file_id"], c2["firmado_file_id"], F_OTRO}
    )
    with dl, au, pytest.raises(HTTPException) as exc:
        await svc.paquete_entrega(tid, Actor(id=ADMIN))
    d = exc.value.detail
    assert d["componentes"] == ["indice/indice-electronico.xades.xml"]
    assert d["componentes_clasificados"] == 2
    assert "2 componentes clasificados" in d["detail"]
    assert not any("clasificado/" in str(v) for v in d["componentes"])


def _incidentes(eventos: list) -> list:
    return [e for e in eventos if isinstance(e, tuple) and e[0] == "audit" and e[1].endswith("incidente")]


@pytest.mark.asyncio
async def test_acta_alterada_en_la_base_es_409_con_asiento_de_incidente() -> None:
    """Mutación: quitar el recotejo de `acta_fuid_xml` contra `acta_fuid_sha256`."""
    svc, tid, eventos, _ = _svc()
    svc._repo.get_acta.return_value = {
        "acta_fuid_xml": "<fuid>acta ALTERADA</fuid>",
        "acta_fuid_sha256": hashlib.sha256(ACTA).hexdigest(),
        "indice_version": 1,
    }
    dl, au, descargas = _externos(eventos)
    with dl, au, pytest.raises(HTTPException) as exc:
        await svc.paquete_entrega(tid, Actor(id=ADMIN))
    assert exc.value.status_code == 409
    assert exc.value.detail["error"] == "componente_integridad_discrepante"
    [inc] = _incidentes(eventos)
    assert inc[1] == "transferencia.paquete_entrega_incidente"
    assert inc[2]["motivo"] == "acta_fuid_xml_distinta_de_su_huella"
    descargas.assert_not_awaited()
    assert not [e for e in eventos if isinstance(e, tuple) and e[1:2] == ("transferencia.paquete_entrega_generado",)]


@pytest.mark.asyncio
async def test_sello_del_acta_que_no_firma_el_acta_congelada_es_incidente() -> None:
    """Copia sellada del acta distinta del acta de la base (mutación: quitar el cotejo con el sello)."""
    svc, tid, eventos, _ = _svc()
    otro = b"<fuid>otra acta</fuid>"
    dl, au, _m = _externos(
        eventos,
        contenidos={str(F_ACTA): otro},
        capturas={str(F_ACTA): hashlib.sha256(otro).hexdigest()},  # la captura ya es la del otro
    )
    with dl, au, pytest.raises(HTTPException) as exc:
        await svc.paquete_entrega(tid, Actor(id=ADMIN))
    assert exc.value.status_code == 409
    [inc] = _incidentes(eventos)
    assert inc[2]["motivo"] == "sello_del_acta_no_firma_el_acta_congelada"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("contenidos", "capturas", "motivo"),
    [
        pytest.param({str(F_IDX): b"<alterado/>"}, None, "contenido_distinto_de_la_captura", id="bytes-distintos"),
        pytest.param(None, {str(F_IDX): None}, "huella_de_captura_ausente", id="sin-huella-de-captura"),
        pytest.param(None, {str(F_IDX): "0" * 64}, "contenido_distinto_de_la_captura", id="captura-distinta"),
    ],
)
async def test_componente_que_no_reproduce_su_huella_de_captura_es_incidente(
    contenidos, capturas, motivo
) -> None:
    """Mutación: comparar contra lo descargado (checksums autoconsistentes) o no comparar."""
    svc, tid, eventos, _ = _svc()
    dl, au, _m = _externos(eventos, contenidos=contenidos, capturas=capturas)
    with dl, au, pytest.raises(HTTPException) as exc:
        await svc.paquete_entrega(tid, Actor(id=ADMIN))
    assert exc.value.status_code == 409
    [inc] = _incidentes(eventos)
    assert inc[2]["motivo"] == motivo
    assert inc[2]["ruta"] == "indice/indice-electronico.xades.xml"
    assert not [e for e in eventos if isinstance(e, tuple) and e[1:2] == ("transferencia.paquete_entrega_generado",)]


@pytest.mark.asyncio
async def test_un_componente_clasificado_discrepante_no_se_nombra_en_la_respuesta() -> None:
    svc, tid, eventos, _ = _svc()
    svc._repo.list_acta_firma_excepciones.return_value = [_con_sobre(tid)]
    dl, au, _m = _externos(eventos, contenidos={str(F_SOBRE): b"<manipulado/>"})
    with dl, au, pytest.raises(HTTPException) as exc:
        await svc.paquete_entrega(tid, Actor(id=ADMIN))
    assert exc.value.detail["componente"] == "clasificado"
    assert _incidentes(eventos)[0][2]["ruta"].startswith("clasificado/")


@pytest.mark.asyncio
async def test_los_componentes_viajan_como_bytes_sin_decodificar() -> None:
    """Mutación: volver a `.text` (un XML en latin-1 cambiaría de bytes y de huella)."""
    svc, tid, eventos, _ = _svc()
    latin = "<c>año</c>".encode("latin-1")
    dl, au, _m = _externos(
        eventos, contenidos={str(F_IDX): latin}, capturas={str(F_IDX): hashlib.sha256(latin).hexdigest()}
    )
    with dl, au:
        paquete, _ = await svc.paquete_entrega(tid, Actor(id=ADMIN))
    assert _abrir(paquete)["indice/indice-electronico.xades.xml"] == latin
    paquete.close()


@pytest.mark.asyncio
async def test_sin_huellas_de_captura_es_503() -> None:
    svc, tid, eventos, _ = _svc()
    dl, au, _m = _externos(eventos)
    with dl, au, patch(
        "storage.api.get_file_hashes", new=AsyncMock(return_value={})
    ), pytest.raises(HTTPException) as exc:
        await svc.paquete_entrega(tid, Actor(id=ADMIN))
    assert exc.value.status_code == 503


@pytest.mark.asyncio
@pytest.mark.parametrize(("tipo", "estado"), [("primaria", "recibida"), ("secundaria", "enviada")])
async def test_solo_secundaria_recibida(tipo: str, estado: str) -> None:
    svc, tid, eventos, _ = _svc(tipo=tipo, estado=estado)
    dl, au, descargas = _externos(eventos)
    with dl, au, pytest.raises(HTTPException) as exc:
        await svc.paquete_entrega(tid, Actor(id=ADMIN))
    assert exc.value.status_code == 409
    assert exc.value.detail["error"] == "paquete_solo_secundaria_recibida"
    descargas.assert_not_awaited()


@pytest.mark.asyncio
async def test_no_read_up_es_404_neutro_antes_de_cualquier_409() -> None:
    """Un expediente que el llamante no puede leer es 404 aunque la transferencia sea primaria:
    el 409 no es un oráculo. El clearance viaja a la consulta del expediente."""
    svc, tid, eventos, archive = _svc(visible=False, tipo="primaria")
    dl, au, _m = _externos(eventos)
    with dl, au, pytest.raises(HTTPException) as exc:
        await svc.paquete_entrega(tid, Actor(id=ADMIN))
    assert exc.value.status_code == 404
    assert archive.get_expediente_by_id.await_args.kwargs["max_clearance"] == 2


@pytest.mark.asyncio
async def test_componente_que_el_almacen_no_entrega_es_503_sin_asientos() -> None:
    svc, tid, eventos, _ = _svc()
    dl, au, descargas = _externos(eventos)
    descargas.side_effect = None
    descargas.return_value = None
    with dl, au, pytest.raises(HTTPException) as exc:
        await svc.paquete_entrega(tid, Actor(id=ADMIN))
    assert exc.value.status_code == 503
    assert not [e for e in eventos if isinstance(e, tuple) and e[0] == "audit"]


@pytest.mark.asyncio
async def test_el_endpoint_exige_administracion_nivel_3(
    client_with_conn: tuple[AsyncClient, AsyncMock],
) -> None:
    """Mutación: `min_crud=2` o sin gate."""
    client, mock_conn = client_with_conn
    mock_conn.fetchval.return_value = False
    resp = await client.post(
        f"/api/v1/transferencias/{uuid.uuid4()}/paquete-entrega", headers=TENANT_HEADERS
    )
    assert resp.status_code == 403
    consulta = next(c for c in mock_conn.fetchval.call_args_list if "auth_permissions" in c.args[0])
    assert consulta.args[2:] == ("USUA_PERM_ADMIN", 3)


@pytest.mark.asyncio
async def test_el_endpoint_sirve_un_zip_con_su_longitud(
    client_with_conn: tuple[AsyncClient, AsyncMock],
) -> None:
    client, mock_conn = client_with_conn
    mock_conn.fetchval.return_value = True
    tid = uuid.uuid4()
    svc, _t, eventos, _a = _svc()
    dl, au, _m = _externos(eventos)
    original = TransferenciaService.paquete_entrega

    async def _delegado(self, transferencia_id, actor):
        return await original(svc, tid, actor)

    with dl, au, patch(
        "archive.routers.transferencias.TransferenciaService.paquete_entrega", new=_delegado
    ):
        resp = await client.post(f"/api/v1/transferencias/{tid}/paquete-entrega", headers=TENANT_HEADERS)
    assert resp.status_code == 200, resp.text
    assert resp.headers["content-type"] == "application/zip"
    assert int(resp.headers["content-length"]) == len(resp.content)
    assert "nota-entrega.xml" in zipfile.ZipFile(io.BytesIO(resp.content)).namelist()


# --- guardián: ni OAI, ni EAD, ni CMIS ven la cadena de excepciones ---------------------------

_APP = Path(__file__).resolve().parents[2] / "archive"
_PROHIBIDO = re.compile(r"transferencia_acta_firma_excepcion|paquete_entrega|nota-entrega|sobre_file_id")


def _interop() -> list[Path]:
    return [
        p
        for p in _APP.rglob("*.py")
        if re.search(r"oai|ead|cmis|public", p.name) and "paquete" not in p.name
    ]


def test_guardian_interoperabilidad_no_toca_la_cadena_de_excepciones() -> None:
    interop = _interop()
    assert {p.name for p in interop} >= {"oai.py", "oai_service.py", "oai_repository.py"}  # control positivo
    ofensores = [p.name for p in interop if _PROHIBIDO.search(p.read_text(encoding="utf-8"))]
    assert not ofensores, ofensores
    # control: el guardián SÍ ve la tabla donde corresponde
    assert _PROHIBIDO.search((_APP / "repositories" / "transferencia_repository.py").read_text())
