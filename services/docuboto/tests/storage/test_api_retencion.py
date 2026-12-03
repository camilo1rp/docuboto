# OrpycaMCP — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
# Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
# Contacto: aurigadl@gmail.com
#
# Software libre: este archivo se distribuye bajo la Licencia Pública General
# Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
# conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
# SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.

"""Las fuentes de la retención que acepta `storage.api` y la retención diferida de los
sellos (ADR-043, ADR-050). El SQL real de `resolve_deferred` lo cubre
`tests/storage/integration/test_seal_real_sql.py`."""

import contextlib
import uuid
from datetime import date
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from docuboto import config as config_module
from storage import api as storage_api
from storage.api import StorageLegalHoldError


@contextlib.asynccontextmanager
async def _sin_bd(_slug):
    yield MagicMock()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "fuentes",
    [
        {"retencion_anios": 5, "fecha_inicio": date(2026, 1, 1), "retencion_diferida": "valoracion_pendiente"},
        {},
        {"retencion_anios": 5},
    ],
)
async def test_mezclar_u_omitir_las_fuentes_es_sello_invalido_sin_tocar_la_base(fuentes) -> None:
    """`retencion_diferida` no se mezcla con años+fecha, ni se omite todo: falla antes de
    abrir conexión, como `SealInvalidError` (no como un fallo transitorio)."""
    abrir = MagicMock(side_effect=AssertionError("no debe abrir conexión"))
    with patch("orpycamcp_common.database.acquire_tenant", new=abrir):
        with pytest.raises(storage_api.SealInvalidError):
            await storage_api.seal(
                tenant_slug="demo",
                event="expediente_closed",
                owner_type="expediente",
                owner_id="EXP-1",
                artifacts=[storage_api.SealArtifactInput(uuid.uuid4(), "index")],
                **fuentes,
            )
    abrir.assert_not_called()


def test_el_hold_de_sistema_no_lleva_persona() -> None:
    """`valoracion_pendiente` lo fija el SISTEMA: sin persona no hay `fijado_por`, y con
    ella el acto es suyo. Mutación: atribuir a un humano el hold de sistema -> rojo."""
    from storage.core.constants import SYSTEM_RECONCILER_ID

    assert storage_api._hold_actor(None) == (str(SYSTEM_RECONCILER_ID), None)
    persona = "11111111-1111-1111-1111-111111111111"
    actor, actor_id = storage_api._hold_actor(persona)
    assert actor == persona and str(actor_id) == persona


# ── set_deferred_retention (valoración CT): solo sellos diferidos ─────────────


async def _fijar_retencion(resolver: AsyncMock, **kw) -> dict:
    with (
        patch("orpycamcp_common.database.acquire_tenant", new=_sin_bd),
        patch("storage.services.seal_service.SealService.resolve_deferred", new=resolver),
    ):
        return await storage_api.set_deferred_retention(
            tenant_slug="demo",
            expediente_id=kw.get("expediente_id", "  EXP   1 "),
            retencion_anios=kw.get("retencion_anios", 10),
            fecha_inicio=kw.get("fecha_inicio", date(2026, 10, 1)),
        )


@pytest.mark.asyncio
async def test_fijar_retencion_resuelve_los_sellos_diferidos(monkeypatch) -> None:
    """Resuelve la fecha (años calendario desde `fecha_inicio`) y la pasa a los sellos
    diferidos del expediente canónico; devuelve cuántos resolvió."""
    monkeypatch.setattr(config_module.storage, "preservation_enabled", True)
    resolver = AsyncMock(return_value=2)

    res = await _fijar_retencion(resolver)

    assert res["expediente_id"] == "EXP 1" and res["sellos_resueltos"] == 2
    assert res["retain_until"].startswith("2036-10-01")
    expediente, hasta = resolver.await_args.args
    assert expediente == "EXP 1" and hasta.isoformat() == res["retain_until"]


@pytest.mark.asyncio
async def test_fijar_retencion_con_preservacion_desactivada_es_503(monkeypatch) -> None:
    monkeypatch.setattr(config_module.storage, "preservation_enabled", False)
    resolver = AsyncMock(return_value=0)

    with pytest.raises(StorageLegalHoldError) as exc:
        await _fijar_retencion(resolver)

    assert exc.value.status == 503 and exc.value.code == "preservation_disabled"
    resolver.assert_not_awaited()


@pytest.mark.asyncio
async def test_fijar_retencion_respeta_el_techo_de_storage(monkeypatch) -> None:
    """Fuera del techo `preservation_max_retention_years` es `invalid_retention`: lo
    rechaza `resolve_deferred` antes de tocar ningún sello."""
    monkeypatch.setattr(config_module.storage, "preservation_enabled", True)
    conn = AsyncMock()

    @contextlib.asynccontextmanager
    async def _con(_slug):
        yield conn

    with patch("orpycamcp_common.database.acquire_tenant", new=_con):
        with pytest.raises(StorageLegalHoldError) as exc:
            await storage_api.set_deferred_retention(
                tenant_slug="demo",
                expediente_id="EXP-1",
                retencion_anios=100,
                fecha_inicio=date(2100, 1, 1),
            )

    assert exc.value.code == "invalid_retention"
    conn.execute.assert_not_awaited()
    conn.fetch.assert_not_awaited()
