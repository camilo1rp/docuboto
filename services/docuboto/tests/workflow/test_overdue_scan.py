# OrpycaMCP — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
# Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
# Contacto: aurigadl@gmail.com
#
# Software libre: este archivo se distribuye bajo la Licencia Pública General
# Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
# conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
# SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.

"""El barrido periódico de vencidos: apagado por defecto y aislado por entidad."""

from __future__ import annotations

from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest

from docuboto.config import WorkflowSettings
from workflow.jobs import overdue_scan


class _Ctx:
    def __init__(self, conn: Any) -> None:
        self._conn = conn

    async def __aenter__(self) -> Any:
        return self._conn

    async def __aexit__(self, *_: Any) -> bool:
        return False


def test_esta_apagado_por_defecto(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("OVERDUE_SCAN_ENABLED", raising=False)
    assert WorkflowSettings().overdue_scan_enabled is False
    monkeypatch.setenv("OVERDUE_SCAN_ENABLED", "true")
    assert WorkflowSettings().overdue_scan_enabled is True


async def test_el_fallo_de_una_entidad_no_deja_sin_avisar_a_las_demas(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    publica = AsyncMock()
    publica.fetch.return_value = [{"slug": "rota"}, {"slug": "silvania"}]
    monkeypatch.setattr(
        overdue_scan, "get_pool", lambda: MagicMock(acquire=lambda: _Ctx(publica))
    )
    monkeypatch.setattr(overdue_scan, "acquire_tenant", lambda slug: _Ctx(slug))

    def _servicio(_conn: Any, slug: str) -> Any:
        fallo = RuntimeError("sin esquema") if slug == "rota" else None
        return MagicMock(scan_overdue=AsyncMock(return_value=3, side_effect=fallo))

    monkeypatch.setattr(overdue_scan, "WorkflowService", _servicio)
    assert await overdue_scan.run_once() == {"alerted": 3, "failed": 1}
