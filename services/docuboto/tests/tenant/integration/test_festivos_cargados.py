# OrpycaMCP — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
# Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
# Contacto: aurigadl@gmail.com
#
# Software libre: este archivo se distribuye bajo la Licencia Pública General
# Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
# conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
# SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.

"""Una entidad nace con sus festivos, y si le faltan el sistema lo dice (Postgres real).

Sin festivos los plazos legales salen cortos, sin ningún error que lo delate.
"""

from __future__ import annotations

import importlib.util
import logging
import os
import urllib.parse
import uuid
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from datetime import date
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import asyncpg
import pytest
import pytest_asyncio

from tenant import api
from tenant.repositories.config_repository import ConfigRepository
from tests.tenant.integration.provision import drop_schema, provision_schema

pytestmark = pytest.mark.skipif(
    os.environ.get("RUN_INTEGRATION") != "1", reason="carril de integración: RUN_INTEGRATION=1"
)

_RAW = os.environ.get("MIGRATIONS_DATABASE_URL", "") or os.environ.get("DATABASE_URL", "")
_OWNER_DSN = _RAW.replace("postgresql+asyncpg://", "postgresql://")
SCRIPT = Path(__file__).resolve().parents[5] / "scripts" / "init_tenant.py"


@pytest_asyncio.fixture
async def entidad() -> AsyncGenerator[tuple[str, asyncpg.Connection], None]:
    host = urllib.parse.urlparse(_OWNER_DSN).hostname
    if host not in {"postgres", "localhost", "127.0.0.1"}:
        raise RuntimeError(f"host {host!r} fuera de la allowlist de integración")
    c = await asyncpg.connect(_OWNER_DSN)
    slug = f"itest-{uuid.uuid4().hex[:8]}"
    schema = "tenant_" + slug.replace("-", "_")
    try:
        await provision_schema(c, schema)
        yield slug, c
    finally:
        await drop_schema(c, schema)
        await c.close()


def _init_tenant() -> Any:
    spec = importlib.util.spec_from_file_location("init_tenant_festivos", SCRIPT)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


async def test_el_alta_carga_cinco_anios_y_no_repone_lo_que_la_entidad_quito(
    entidad: tuple[str, asyncpg.Connection],
) -> None:
    slug, conn = entidad
    sembrar = _init_tenant().sembrar_festivos
    repo = ConfigRepository(conn)
    assert await repo.years_without_holidays(range(2026, 2032)) == list(range(2026, 2032))

    creados = await sembrar(conn, slug, desde=2026)
    assert creados == await conn.fetchval("SELECT count(*) FROM non_business_days") > 80
    assert await repo.years_without_holidays(range(2026, 2032)) == [2031]
    assert await conn.fetchval(
        "SELECT count(*) FROM public.audit_log WHERE tenant_slug = $1 "
        "AND action = 'config.festivos_sembrados'",
        slug,
    ) == 1

    await conn.execute("DELETE FROM non_business_days WHERE fecha = '2026-12-25'")
    assert await sembrar(conn, slug, desde=2026) == 0


async def test_un_dia_civico_no_cuenta_como_calendario_cargado(
    entidad: tuple[str, asyncpg.Connection],
) -> None:
    _, conn = entidad
    await conn.execute(
        "INSERT INTO non_business_days (fecha, descripcion, tipo, is_national) "
        "VALUES ('2026-03-05', 'Día cívico', 'especial', false)"
    )
    assert await ConfigRepository(conn).years_without_holidays([2026]) == [2026]


async def test_calcular_un_plazo_y_arrancar_sin_festivos_lo_avisan(
    entidad: tuple[str, asyncpg.Connection],
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    slug, conn = entidad

    @asynccontextmanager
    async def _misma(*_: Any) -> AsyncGenerator[Any, None]:
        yield conn

    publica = MagicMock(fetch=_filas(slug))

    @asynccontextmanager
    async def _publica() -> AsyncGenerator[Any, None]:
        yield publica

    monkeypatch.setattr(api, "_tenant_conn", _misma)
    monkeypatch.setattr(api, "local_today", lambda: date(2026, 12, 20))
    pool: Any = MagicMock(acquire=_publica)
    dias = {"tenant_slug": slug, "from_date": date(2026, 12, 23), "business_days": 6}

    with caplog.at_level(logging.WARNING, logger="tenant.api"):
        assert await api.calculate_due_date(**dias) == date(2026, 12, 31)
        await api.warn_missing_holidays(pool)
    assert ["2026" in m and "festivos" in m for m in caplog.messages] == [True, True]
    assert "2026, 2027" in caplog.messages[1]

    caplog.clear()
    await _init_tenant().sembrar_festivos(conn, slug, desde=2026)
    with caplog.at_level(logging.WARNING, logger="tenant.api"):
        # Navidad y Año Nuevo ya no cuentan como hábiles.
        assert await api.calculate_due_date(**dias) == date(2027, 1, 4)
        await api.warn_missing_holidays(pool)
    assert caplog.messages == []


def _filas(slug: str) -> Any:
    async def _fetch(*_: Any) -> list[dict[str, str]]:
        return [{"slug": slug}]

    return _fetch
