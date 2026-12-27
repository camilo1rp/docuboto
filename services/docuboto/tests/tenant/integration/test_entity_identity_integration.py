# OrpycaMCP — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
# Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
# Contacto: aurigadl@gmail.com
#
# Software libre: este archivo se distribuye bajo la Licencia Pública General
# Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
# conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
# SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.

"""El escudo, de la subida a la lectura sin sesión, con Postgres y disco REALES (CR-001 §4.4)."""

from __future__ import annotations

import os
import urllib.parse
import uuid
from collections.abc import AsyncGenerator
from pathlib import Path
from unittest.mock import AsyncMock, patch

import asyncpg
import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from orpycamcp_common import database

from docuboto.config import storage as storage_settings
from tests.tenant.app import app
from tests.tenant.integration.provision import drop_schema, provision_schema
from tests.tenant.test_entity_identity import make_png

pytestmark = pytest.mark.skipif(
    os.environ.get("RUN_INTEGRATION") != "1", reason="carril de integración: RUN_INTEGRATION=1"
)

_RAW = os.environ.get("MIGRATIONS_DATABASE_URL", "") or os.environ.get("DATABASE_URL", "")
_OWNER_DSN = _RAW.replace("postgresql+asyncpg://", "postgresql://")


@pytest_asyncio.fixture
async def entidad(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> AsyncGenerator[tuple[AsyncClient, asyncpg.Connection, str], None]:
    host = urllib.parse.urlparse(_OWNER_DSN).hostname
    if host not in {"postgres", "localhost", "127.0.0.1"}:
        raise RuntimeError(f"host {host!r} fuera de la allowlist de integración")
    sufijo = uuid.uuid4().hex[:8]
    slug, schema = f"itest-{sufijo}", f"tenant_itest_{sufijo}"
    conn = await asyncpg.connect(_OWNER_DSN)
    pool = await asyncpg.create_pool(_OWNER_DSN, min_size=1, max_size=3)
    monkeypatch.setattr(storage_settings, "data_dir", str(tmp_path))
    monkeypatch.setattr(database, "_pool", pool)
    monkeypatch.setattr(app.state, "db_pool", pool, raising=False)
    try:
        await provision_schema(conn, schema)
        await conn.execute(
            "INSERT INTO public.tenants (slug, name, code) VALUES ($1, 'Alcaldía de Prueba', $2)",
            slug,
            sufijo.upper(),
        )
        # El gate se prueba en `test_entity_identity.py`; aquí importa el resto.
        with patch("tenant.core.authz.check_permission", new=AsyncMock(return_value=True)):
            async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
                yield c, conn, slug
    finally:
        await conn.execute("DELETE FROM public.tenants WHERE slug = $1", slug)
        await drop_schema(conn, schema)
        await conn.close()
        await pool.close()


@pytest.mark.asyncio
async def test_el_escudo_se_sube_se_reemplaza_y_se_retira(
    entidad: tuple[AsyncClient, asyncpg.Connection, str],
) -> None:
    client, conn, slug = entidad
    hdrs = {"X-User-Id": str(uuid.uuid4()), "X-Tenant-Slug": slug}
    publica = f"/api/v1/public/{slug}/entity"

    inicial = (await client.get(publica)).json()
    assert inicial.pop("name") == "Alcaldía de Prueba"
    assert set(inicial.values()) == {None}

    urls = []
    for png in (make_png(1, 1), make_png(2, 1)):
        resp = await client.put(
            "/api/v1/config/shield", headers=hdrs, files={"file": ("e.png", png)}
        )
        assert resp.status_code == 200, resp.text
        urls.append(resp.json()["shield_url"])
        assert (await client.get(publica)).json()["shield_url"] == urls[-1]
        escudo = await client.get(urls[-1])
        assert (escudo.status_code, escudo.content) == (200, png)
    assert urls[0] != urls[1]

    asientos = await conn.fetchval(
        "SELECT count(*) FROM public.audit_log WHERE tenant_slug = $1 AND object_ref = 'entidad_escudo'",
        slug,
    )
    assert asientos == 2

    assert (await client.delete("/api/v1/config/shield", headers=hdrs)).status_code == 200
    assert (await client.get(publica)).json()["shield_url"] is None
    assert (await client.get(urls[-1])).status_code == 404


@pytest.mark.asyncio
async def test_horario_y_color_salen_en_la_identidad(
    entidad: tuple[AsyncClient, asyncpg.Connection, str],
) -> None:
    client, _, slug = entidad
    hdrs = {"X-User-Id": str(uuid.uuid4()), "X-Tenant-Slug": slug}
    for key, value in (("entidad_color", "#0B5394"), ("entidad_horario", "Lunes a viernes")):
        resp = await client.put(f"/api/v1/config/params/{key}", headers=hdrs, json={"value": value})
        assert resp.status_code == 200, resp.text
    body = (await client.get(f"/api/v1/public/{slug}/entity")).json()
    assert (body["color"], body["opening_hours"]) == ("#0b5394", "Lunes a viernes")
