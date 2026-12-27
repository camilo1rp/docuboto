# OrpycaMCP — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
# Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
# Contacto: aurigadl@gmail.com
#
# Software libre: este archivo se distribuye bajo la Licencia Pública General
# Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
# conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
# SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.

"""Identidad de la entidad: escudo PNG, color y rutas públicas (CR-001 §4.4)."""

from __future__ import annotations

import json
import struct
import uuid
import zlib
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from orpycamcp_common.database import get_tenant_conn

from storage import api as storage_api
from tenant.core.entity_identity import (
    SHIELD_MAX_BYTES,
    is_png,
    is_valid_color,
    shield_version,
)
from tests.tenant.app import app

_HDRS = {"X-User-Id": str(uuid.uuid4()), "X-Tenant-Slug": "demo"}
_PUBLIC = "/api/v1/public/demo/entity"
_FILE_ID = uuid.uuid4()
_SHIELD_URL = f"{_PUBLIC}/shield?v={shield_version(_FILE_ID)}"


def _chunk(kind: bytes, body: bytes) -> bytes:
    return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body))


def make_png(width: int = 1, height: int = 1, padding: int = 0) -> bytes:
    return (
        b"\x89PNG\r\n\x1a\n"
        + _chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 0, 0, 0, 0))
        + (_chunk(b"tEXt", b"k\0" + b"x" * padding) if padding else b"")
        + _chunk(b"IDAT", zlib.compress(b"\0\0"))
        + _chunk(b"IEND", b"")
    )


PNG = make_png()


# --- reglas puras -----------------------------------------------------------


def test_un_png_entero_se_admite() -> None:
    assert is_png(PNG)
    assert is_png(make_png(4000, 4000))


@pytest.mark.parametrize(
    "data",
    [
        b"",
        b"<svg xmlns='http://www.w3.org/2000/svg'><script>alert(1)</script></svg>",
        b"\xff\xd8\xff\xe0 jpeg",
        PNG[:8],
        PNG[:-5],
        PNG + b"<script>",
        PNG.replace(b"IDAT", b"IDAX"),
        make_png(4001, 1),
        make_png(0, 1),
    ],
    ids=["vacio", "svg", "jpeg", "solo-firma", "cortado", "con-cola", "crc", "ancho", "sin-lado"],
)
def test_lo_que_no_es_un_png_entero_se_rechaza(data: bytes) -> None:
    assert not is_png(data)


@pytest.mark.parametrize("color", ["#000000", "#0B5394", "#767676"])
def test_colores_legibles(color: str) -> None:
    assert is_valid_color(color)


@pytest.mark.parametrize(
    "color", ["#777777", "#FFFF99", "#ffffff", "0B5394", "#fff", "red", "#0B5394;", "#0B5394\n", 5, None]
)
def test_colores_claros_o_mal_escritos(color: object) -> None:
    assert not is_valid_color(color)


def test_la_version_del_escudo_cambia_y_no_revela_el_id() -> None:
    otro = uuid.uuid4()
    assert shield_version(_FILE_ID) == shield_version(_FILE_ID) != shield_version(otro)
    assert shield_version(_FILE_ID) not in (str(_FILE_ID), _FILE_ID.hex)
    assert str(_FILE_ID) not in _SHIELD_URL


# --- administración ----------------------------------------------------------


@asynccontextmanager
async def _noop_tx() -> AsyncGenerator[None, None]:
    yield


@pytest_asyncio.fixture
async def admin() -> AsyncGenerator[SimpleNamespace, None]:
    conn = AsyncMock()
    conn.fetchval.side_effect = lambda sql, *a: '""' if "sgd_param_admin" in sql else True
    conn.transaction = MagicMock(side_effect=lambda *a, **k: _noop_tx())

    async def override() -> AsyncGenerator[AsyncMock, None]:
        yield conn

    app.dependency_overrides[get_tenant_conn] = override
    saved = storage_api.UploadedFile(file_id=_FILE_ID, sha256="ab" * 32, file_size=len(PNG))
    with (
        patch("tenant.core.audit._audit.append", new=AsyncMock(return_value="h")) as audit,
        patch.object(storage_api, "upload_file", new=AsyncMock(return_value=saved)) as upload,
    ):
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test", headers=_HDRS
        ) as client:
            yield SimpleNamespace(client=client, conn=conn, audit=audit, upload=upload)
    app.dependency_overrides.pop(get_tenant_conn, None)


def _writes(conn: AsyncMock) -> list[str]:
    return [str(c) for c in conn.execute.await_args_list if "INSERT" in str(c)]


@pytest.mark.asyncio
async def test_subir_el_escudo(admin: SimpleNamespace) -> None:
    resp = await admin.client.put("/api/v1/config/shield", files={"file": ("e.png", PNG)})
    assert resp.status_code == 200, resp.text
    assert resp.json() == {"shield_url": _SHIELD_URL}
    kwargs = admin.upload.await_args.kwargs
    assert (kwargs["tenant_slug"], kwargs["mime_type"], kwargs["data"]) == ("demo", "image/png", PNG)
    # Con autor habría deduplicación, y el escudo compartiría fila con un anexo.
    assert kwargs.get("uploaded_by") is None
    asiento = admin.audit.await_args.kwargs
    assert asiento["object_ref"] == "entidad_escudo"
    assert asiento["payload"]["despues"] == str(_FILE_ID)
    assert asiento["payload"]["sha256"] == "ab" * 32


@pytest.mark.asyncio
async def test_retirar_el_escudo(admin: SimpleNamespace) -> None:
    resp = await admin.client.delete("/api/v1/config/shield")
    assert resp.status_code == 200
    assert resp.json() == {"shield_url": None}
    assert admin.audit.await_args.kwargs["payload"]["despues"] == ""


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("data", "code", "error"),
    [
        (b"<svg/>", 422, "shield_invalid"),
        (make_png(padding=SHIELD_MAX_BYTES), 413, "shield_too_large"),
    ],
    ids=["svg", "pesado"],
)
async def test_escudo_rechazado_no_guarda_nada(
    admin: SimpleNamespace, data: bytes, code: int, error: str
) -> None:
    resp = await admin.client.put("/api/v1/config/shield", files={"file": ("e.png", data)})
    assert resp.status_code == code
    assert resp.json()["detail"]["error"] == error
    assert admin.upload.await_count == 0
    assert not _writes(admin.conn)


@pytest.mark.asyncio
async def test_si_el_almacen_falla_no_cambia_el_escudo(admin: SimpleNamespace) -> None:
    admin.upload.side_effect = storage_api.StorageError("disco")
    resp = await admin.client.put("/api/v1/config/shield", files={"file": ("e.png", PNG)})
    assert resp.status_code == 503
    assert resp.json()["detail"]["error"] == "shield_unavailable"
    assert not _writes(admin.conn)


@pytest.mark.asyncio
@pytest.mark.parametrize("metodo", ["PUT", "DELETE"])
async def test_el_escudo_exige_nivel_3(admin: SimpleNamespace, metodo: str) -> None:
    admin.conn.fetchval.side_effect = lambda sql, *a: (a[-1] <= 1) if "auth_users" in sql else None
    files = {"file": ("e.png", PNG)} if metodo == "PUT" else None
    resp = await admin.client.request(metodo, "/api/v1/config/shield", files=files)
    assert resp.status_code == 403
    assert admin.upload.await_count == 0


@pytest.mark.asyncio
async def test_el_put_generico_no_escribe_el_escudo(admin: SimpleNamespace) -> None:
    """Apuntarlo a un documento reservado lo publicaría sin sesión."""
    resp = await admin.client.put(
        "/api/v1/config/params/entidad_escudo", json={"value": str(uuid.uuid4())}
    )
    assert resp.status_code == 422
    assert resp.json()["detail"]["error"] == "config_param_desconocido"
    assert not _writes(admin.conn)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("valor", "code"), [("#0B5394", 200), ("", 200), ("#FFFF99", 422), ("azul", 422), (7, 422)]
)
async def test_color_por_el_put_generico(admin: SimpleNamespace, valor: object, code: int) -> None:
    resp = await admin.client.put("/api/v1/config/params/entidad_color", json={"value": valor})
    assert resp.status_code == code, resp.text
    if code == 422:
        assert resp.json()["detail"]["error"] == "valor_invalido"


# --- rutas públicas -----------------------------------------------------------


@pytest_asyncio.fixture
async def public() -> AsyncGenerator[SimpleNamespace, None]:
    state = SimpleNamespace(params={}, exists=True, held=0)
    conn = AsyncMock()

    async def fetchval(sql: str, *args: object) -> object:
        if "to_regnamespace" in sql:
            if isinstance(state.exists, Exception):
                raise state.exists
            return state.exists
        if "public.tenants" in sql:
            return "Alcaldía Demo"
        value = state.params.get(args[0])
        return None if value is None else json.dumps(value)

    async def fetch(sql: str, *args: object) -> list[dict[str, str]]:
        return [{"key": k, "value": json.dumps(v)} for k, v in state.params.items()]

    conn.fetchval.side_effect = fetchval
    conn.fetch.side_effect = fetch

    @asynccontextmanager
    async def acquire() -> AsyncGenerator[AsyncMock, None]:
        state.held += 1
        try:
            yield conn
        finally:
            state.held -= 1

    app.state.db_pool = SimpleNamespace(acquire=acquire)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        yield SimpleNamespace(client=client, state=state, conn=conn)
    del app.state.db_pool


@pytest.mark.asyncio
async def test_identidad_completa(public: SimpleNamespace) -> None:
    public.state.params = {
        "entidad_nombre": " Alcaldía de Silvania ",
        "entidad_sigla": "AMS",
        "entidad_nit": "800-1",
        "entidad_direccion": "Calle 1",
        "entidad_telefono": "601",
        "entidad_email": "a@b.co",
        "entidad_web": "https://b.co",
        "entidad_horario": "Lunes a viernes, 8 a. m. a 5 p. m.",
        "entidad_color": "#0B5394",
        "entidad_escudo": str(_FILE_ID),
        "dias_bloqueo": 15,
    }
    resp = await public.client.get(_PUBLIC)
    assert resp.status_code == 200, resp.text
    # Igualdad exacta: ningún otro parámetro de la entidad sale sin sesión.
    assert resp.json() == {
        "name": "Alcaldía de Silvania",
        "acronym": "AMS",
        "tax_id": "800-1",
        "address": "Calle 1",
        "phone": "601",
        "email": "a@b.co",
        "website": "https://b.co",
        "opening_hours": "Lunes a viernes, 8 a. m. a 5 p. m.",
        "color": "#0b5394",
        "shield_url": _SHIELD_URL,
    }


@pytest.mark.asyncio
async def test_lo_no_declarado_llega_nulo_y_el_nombre_es_el_del_alta(
    public: SimpleNamespace,
) -> None:
    public.state.params = {"entidad_nombre": "", "entidad_telefono": 601, "entidad_color": "red"}
    body = (await public.client.get(_PUBLIC)).json()
    assert body.pop("name") == "Alcaldía Demo"
    assert set(body.values()) == {None}


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("valor", "sale"),
    [
        (" https://b.co/inicio ", "https://b.co/inicio"),
        ("HTTP://b.co", "HTTP://b.co"),
        ("javascript:alert(1)", None),
        ("data:text/html,x", None),
        ("https://b.co\njavascript:alert(1)", None),
        ('https://b.co" onclick="x', None),
        ("www.b.co", None),
    ],
)
async def test_el_sitio_web_solo_sale_si_es_http(
    public: SimpleNamespace, valor: str, sale: str | None
) -> None:
    public.state.params = {"entidad_web": valor}
    assert (await public.client.get(_PUBLIC)).json()["website"] == sale


@pytest.mark.asyncio
@pytest.mark.parametrize("ruta", ["", "/shield"])
async def test_entidad_que_no_existe_es_el_404_neutro(public: SimpleNamespace, ruta: str) -> None:
    neutro = {"error": "not_found", "detail": "No encontrado", "status": 404}
    malformado = await public.client.get(f"/api/v1/public/NO_VALIDO/entity{ruta}")
    assert (malformado.status_code, malformado.json()["detail"]) == (404, neutro)
    for exists in (None, False):
        public.state.exists = exists
        resp = await public.client.get(_PUBLIC + ruta)
        assert (resp.status_code, resp.json()["detail"]) == (404, neutro)
    public.state.exists = OSError("sin registro")
    assert (await public.client.get(_PUBLIC + ruta)).status_code == 503


@pytest.mark.asyncio
async def test_escudo_publico(public: SimpleNamespace) -> None:
    public.state.params = {"entidad_escudo": str(_FILE_ID)}

    async def read(**kwargs: object) -> bytes:
        # Leer el archivo pide otra conexión: retener esta agotaría el pool.
        assert public.state.held == 0
        assert kwargs == {"tenant_slug": "demo", "file_id": _FILE_ID}
        return PNG

    with patch.object(storage_api, "read_object", new=AsyncMock(side_effect=read)) as mock:
        resp = await public.client.get(_PUBLIC + "/shield")
        assert resp.status_code == 200
        assert resp.content == PNG
        assert resp.headers["content-type"] == "image/png"
        assert str(_FILE_ID) not in str(resp.headers)
        again = await public.client.get(
            _PUBLIC + "/shield", headers={"If-None-Match": resp.headers["etag"]}
        )
        assert again.status_code == 304
        assert mock.await_count == 1
        mock.side_effect = storage_api.StorageError("disco")
        assert (await public.client.get(_PUBLIC + "/shield")).status_code == 503


@pytest.mark.asyncio
@pytest.mark.parametrize("valor", ["", None, "no-es-un-id"])
async def test_sin_escudo_es_404(public: SimpleNamespace, valor: str | None) -> None:
    public.state.params = {"entidad_escudo": valor}
    assert (await public.client.get(_PUBLIC + "/shield")).status_code == 404
