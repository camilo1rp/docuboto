# OrpycaMCP — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
# Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
# Contacto: aurigadl@gmail.com
#
# Software libre: este archivo se distribuye bajo la Licencia Pública General
# Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
# conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
# SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.

"""
Tests del gate de sello en `StorageService.purge_for_disposition` (ADR-050).

La disposición de un expediente se rechaza entera mientras el sello de su CONTENIDO
(`owner_type='expediente'`) esté pendiente, con retención vigente o con hold, o mientras
haya un hold activo en el registro. Se ejercita la capa de servicio con `conn` mockeado
y la recolección del blob interceptada; el SQL real (que solo cuentan los sellos de
contenido) lo prueba `tests/storage/integration/test_seal_real_sql.py`.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from storage.services.storage_service import SealLockActiveError, StorageService
from tests.storage.conftest import TENANT_SLUG, make_file_record, vista_de_citas


def _mock_conn() -> AsyncMock:
    conn = AsyncMock()
    conn.execute.return_value = None
    conn.fetchrow.return_value = None
    conn.fetchval.return_value = None
    conn.fetch.return_value = []
    conn.transaction = MagicMock(return_value=AsyncMock())
    return conn


def _sello(status: str = "sealed", *, retain_until=None, legal_hold: bool = False) -> dict:
    return {"id": uuid.uuid4(), "status": status, "retain_until": retain_until, "legal_hold": legal_hold}


def _asientos(conn: AsyncMock) -> list:
    return [
        c
        for c in conn.execute.call_args_list
        if c.args and "INSERT INTO public.audit_log" in c.args[0]
    ]


def _con_hold_en_registro(conn: AsyncMock, hold: dict) -> None:
    """El registro de holds (`LegalHoldRepository.activo_del_expediente`, vía `fetch`)
    devuelve `hold` para el expediente."""

    async def _fetch(*args, **_kwargs):
        sql = args[0] if args and isinstance(args[0], str) else ""
        if "FROM preservacion_legal_hold" in sql:
            return [hold]
        return []

    conn.fetch.side_effect = _fetch


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("status", "retain_until", "legal_hold"),
    [
        ("pending", None, False),
        ("sealed", datetime.now(tz=UTC) + timedelta(days=10), False),
        ("sealed", datetime.now(tz=UTC) - timedelta(days=1), True),
    ],
)
async def test_purge_blocked_by_content_seal_of_the_expediente(status, retain_until, legal_hold) -> None:
    """El sello del cierre (pendiente, con retención vigente o con hold) bloquea la
    disposición, y la purga bloqueada deja su asiento."""
    conn = _mock_conn()
    file_id = uuid.uuid4()
    record = make_file_record(file_id=file_id)
    conn.fetchrow.side_effect = [record, _sello(status, retain_until=retain_until, legal_hold=legal_hold)]

    with patch(
        "storage.services.storage_service.blobs.recolectar", new_callable=AsyncMock
    ) as recolectar:
        service = StorageService(conn, TENANT_SLUG)
        with pytest.raises(SealLockActiveError):
            await service.purge_for_disposition(file_id, "EXP-SELLO", reason="disposicion_final")

        recolectar.assert_not_awaited()
    consulta = conn.fetchrow.call_args_list[1]
    assert "FROM seal" in consulta.args[0] and "owner_type = 'expediente'" in consulta.args[0]
    assert consulta.args[1] == "EXP-SELLO"
    asientos = _asientos(conn)
    assert len(asientos) == 1
    assert asientos[0].args[5] == "file.purga_bloqueada_sello"
    assert not any("DELETE FROM files" in (c.args[0] if c.args else "") for c in conn.execute.call_args_list)


@pytest.mark.asyncio
async def test_purge_blocked_by_registered_hold_without_any_seal() -> None:
    """C-5/C7 (H2): un hold del registro bloquea aunque el expediente no tenga sello."""
    conn = _mock_conn()
    file_id = uuid.uuid4()
    record = make_file_record(file_id=file_id)
    conn.fetchrow.side_effect = [record, None]  # ningún sello de contenido
    _con_hold_en_registro(conn, {"id": uuid.uuid4(), "motivo_tipo": "judicial"})

    with patch(
        "storage.services.storage_service.blobs.recolectar", new_callable=AsyncMock
    ) as recolectar:
        service = StorageService(conn, TENANT_SLUG)
        with pytest.raises(SealLockActiveError):
            await service.purge_for_disposition(file_id, "EXP-HOLD", reason="disposicion_final")

        recolectar.assert_not_awaited()
    asientos = _asientos(conn)
    assert len(asientos) == 1 and asientos[0].args[5] == "file.purga_bloqueada_sello"


@pytest.mark.asyncio
async def test_purge_allowed_without_seal_nor_hold() -> None:
    """Sin sello que bloquee (vencido o nunca sellado) ni hold → la purga procede."""
    conn = _mock_conn()
    file_id = uuid.uuid4()
    record = make_file_record(file_id=file_id)
    conn.fetchrow.side_effect = [record, None]
    vista_de_citas(conn)  # C-5/C14: la vista contrato existe y nadie cita el archivo
    conn.execute.return_value = "DELETE 1"

    with patch(
        "storage.services.storage_service.blobs.recolectar", new_callable=AsyncMock
    ) as recolectar:
        service = StorageService(conn, TENANT_SLUG)
        purged = await service.purge_for_disposition(file_id, "EXP-3", reason="disposicion_final")

        assert purged is True
        # El blob se recolecta tras el commit, por su huella (ADR-050).
        recolectar.assert_awaited_once()
        assert recolectar.await_args.args[1] == record["sha256"]


@pytest.mark.asyncio
async def test_purge_canonicalizes_expediente_id_before_gate_query() -> None:
    """El `expediente_id` se normaliza con la MISMA regla que el sello: un espacio
    incidental distinto rompería el gate, que llavea por igualdad exacta."""
    conn = _mock_conn()
    file_id = uuid.uuid4()
    record = make_file_record(file_id=file_id)
    conn.fetchrow.side_effect = [record, _sello(retain_until=datetime.now(tz=UTC) + timedelta(days=10))]

    with patch("storage.services.storage_service.blobs.recolectar", new_callable=AsyncMock):
        service = StorageService(conn, TENANT_SLUG)
        with pytest.raises(SealLockActiveError):
            await service.purge_for_disposition(file_id, "  EXP   RARO  ", reason="disposicion_final")

    assert conn.fetchrow.call_args_list[1].args[1] == "EXP RARO"


@pytest.mark.asyncio
async def test_purge_not_found_returns_false_without_gate_query() -> None:
    """Si el archivo no existe, ni siquiera se consultan los sellos."""
    conn = _mock_conn()
    conn.fetchrow.return_value = None

    with patch(
        "storage.services.storage_service.blobs.recolectar", new_callable=AsyncMock
    ) as recolectar:
        service = StorageService(conn, TENANT_SLUG)
        purged = await service.purge_for_disposition(uuid.uuid4(), "EXP-4", reason="disposicion_final")

        assert purged is False
        recolectar.assert_not_awaited()

    assert conn.fetchrow.call_count == 1
