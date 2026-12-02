# OrpycaMCP — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
# Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
# Contacto: aurigadl@gmail.com
#
# Software libre: este archivo se distribuye bajo la Licencia Pública General
# Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
# conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
# SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.

"""C7 (ADR-043): el sello del cierre (ADR-050) ante `RetencionDiferida`.

Lo que se comprueba es la PETICIÓN SALIENTE a storage (no el resolutor aislado):
  * fondo vencido -> `retencion_diferida="valoracion_pendiente"` y NINGÚN `retencion_anios` /
    `fecha_inicio` (mutación: pasar también los años -> storage rechazaría por exclusión);
  * calendario normal -> años + fecha y `retencion_diferida=None` (control positivo);
  * hold no fijado -> backoff con motivo propio y NO se pide el sello
    (mutación: tragarse `ValoracionHoldError` y sellar igual -> contenido sin hold).
"""

from __future__ import annotations

import uuid
from datetime import date
from unittest.mock import AsyncMock, patch

import pytest

from archive.services.index_service import IndexService
from archive.services.retention_math import RetencionDiferida
from archive.services.valoracion_service import ValoracionHoldError
from storage.api import SealRequestOutcome
from tests.archive.conftest import USER_ID
from tests.archive.test_index_service_seal import _indice_row, _mock_conn, _preparar

TENANT = "demo"


async def _sellar(resolver_value=None, *, side_effect=None):
    conn = _mock_conn()
    index = IndexService(conn, TENANT)
    row = _indice_row()
    conn.fetchrow.return_value = row
    conn.execute.return_value = "UPDATE 1"
    _preparar(index, row)
    index._resolve_worm_retention = AsyncMock(return_value=resolver_value, side_effect=side_effect)
    index._index.bump_seal_request_intento = AsyncMock()
    with (
        patch("document.api.fetch_anexos", new=AsyncMock(return_value={})),
        patch(
            "storage.api.seal",
            new=AsyncMock(return_value=SealRequestOutcome(uuid.uuid4(), "pending", True)),
        ) as seal,
    ):
        res = await index.sellar_expediente(
            row["expediente_id"], row["id"], actor_id=str(USER_ID), origen="close"
        )
    return res, seal, index, conn


@pytest.mark.asyncio
async def test_sello_de_fondo_vencido_se_pide_solo_con_el_hold() -> None:
    res, seal, _index, conn = await _sellar(RetencionDiferida())
    assert res == "pedido"
    kw = seal.await_args.kwargs
    assert kw["retencion_diferida"] == "valoracion_pendiente"
    assert kw["retencion_anios"] is None and kw["fecha_inicio"] is None
    # y el asiento dice que este sello no lleva calendario
    audit = [c for c in conn.execute.call_args_list if c.args and "INSERT INTO public.audit_log" in c.args[0]]
    assert any("valoracion_pendiente" in str(c.args) for c in audit)


@pytest.mark.asyncio
async def test_sello_con_calendario_normal_no_difiere_nada() -> None:
    res, seal, _i, _c = await _sellar((5, date(2026, 1, 1)))
    assert res == "pedido"
    kw = seal.await_args.kwargs
    assert kw["retencion_anios"] == 5 and kw["fecha_inicio"] == date(2026, 1, 1)
    assert kw["retencion_diferida"] is None


@pytest.mark.asyncio
async def test_sello_si_no_se_pudo_fijar_el_hold_pospone_y_no_sella() -> None:
    res, seal, index, _c = await _sellar(side_effect=ValoracionHoldError("storage caído"))
    assert res == "pendiente"
    seal.assert_not_awaited()
    index._index.bump_seal_request_intento.assert_awaited_once()
    assert (
        index._index.bump_seal_request_intento.await_args.kwargs["ultimo_error"]
        == "hold_valoracion_no_fijado"
    )
