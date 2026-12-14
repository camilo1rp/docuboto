# OrpycaMCP — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
# Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
# Contacto: aurigadl@gmail.com
#
# Software libre: este archivo se distribuye bajo la Licencia Pública General
# Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
# conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
# SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.

"""ADR-050: el sello `transfer_received` del ACTA de transferencia firmada.

`TransferenciaService._resolve_seal_retention_acta` (retención desde la TRD del expediente,
fail-closed, ancla `fecha_inicio` en `firmado_at` del acta -- NO en el cierre del expediente)
y `TransferenciaService.sellar_acta` (petición best-effort, marca idempotente + asiento,
backoff/agotamiento) -- espejo de `test_index_service_seal.py` para su gemela del acta.

Todo pure-unit (conexión mockeada) -- la atomicidad/idempotencia REAL contra Postgres se
prueba en `tests/archive/integration/test_transferencia_acta_seal_atomicity.py`.
"""

from __future__ import annotations

import json
import uuid
from datetime import UTC, date, datetime
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from archive.core.constants import SYSTEM_RECONCILER_ID
from archive.services.transferencia_service import TransferenciaService
from docuboto.config import archive as settings
from storage import api as storage_api
from tests.archive.conftest import USER_ID, make_expediente_record, make_trd_serie_record

TENANT = "demo"


def _mock_conn() -> AsyncMock:
    conn = AsyncMock()
    conn.execute.return_value = None
    conn.fetch.return_value = []
    conn.fetchrow.return_value = None
    conn.fetchval.return_value = None
    conn.transaction = MagicMock(return_value=AsyncMock())
    return conn


def _acta_firma_row(**overrides) -> dict:
    base = {
        "transferencia_id": uuid.uuid4(),
        "estado": "firmado",
        "firma_id": uuid.uuid4(),
        "firmado_file_id": uuid.uuid4(),
        "xades_level": "XAdES-T",
        "acreditado": False,
        "last_error": None,
        "reconcile_intentos": 0,
        "reconcile_proximo_at": None,
        "reconcile_agotado": False,
        "created_at": datetime.now(tz=UTC),
        "firmado_at": datetime(2026, 4, 1, tzinfo=UTC),
        "seal_requested_at": None,
        "seal_id": None,
        "seal_request_intentos": 0,
        "seal_request_proximo_at": None,
        "seal_request_ultimo_error": None,
        "seal_request_agotado": False,
    }
    base.update(overrides)
    return base


def _transferencia_row(*, expediente_id: uuid.UUID | None = None, **overrides) -> dict:
    base = {
        "id": uuid.uuid4(),
        "tipo": "primaria",
        "estado": "recibida",
        "expediente_id": expediente_id or uuid.uuid4(),
        "ubicacion_origen_id": None,
        "ubicacion_destino_id": None,
        "creada_por": "itest",
        "observacion": None,
        "created_at": datetime.now(tz=UTC),
        "enviada_at": datetime.now(tz=UTC),
        "enviada_por": "itest",
        "recibida_at": datetime.now(tz=UTC),
        "decidida_por": "itest",
        "motivo_rechazo": None,
        "rechazada_at": None,
    }
    base.update(overrides)
    return base


def _outcome(seal_id: uuid.UUID | None = None) -> storage_api.SealRequestOutcome:
    return storage_api.SealRequestOutcome(seal_id=seal_id or uuid.uuid4(), status="pending", created=True)


def _calls(conn: AsyncMock, fragmento: str) -> list:
    return [c for c in conn.execute.call_args_list if c.args and fragmento in str(c.args[0])]


def _bump_calls(conn: AsyncMock) -> list:
    return _calls(conn, "seal_request_intentos = seal_request_intentos + 1")


def _audit_calls(conn: AsyncMock) -> list:
    return _calls(conn, "INSERT INTO public.audit_log")


def _preparar(conn: AsyncMock, service: TransferenciaService, *, firma_row=None, expediente_id=None,
              retention=(5, date(2026, 4, 1))):
    firma_row = firma_row or _acta_firma_row()
    transferencia = _transferencia_row(expediente_id=expediente_id)
    conn.fetchrow.side_effect = [firma_row, transferencia]
    service._resolve_seal_retention_acta = AsyncMock(return_value=retention)  # type: ignore[method-assign]
    return firma_row, transferencia


# ---------------------------------------------------------------------------
# _resolve_seal_retention_acta -- derivación fail-closed desde la TRD,
# fecha_inicio = firmado_at del ACTA (no el cierre del expediente).
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_resolve_seal_retention_acta_sums_gestion_and_central_years() -> None:
    conn = _mock_conn()
    service = TransferenciaService(conn, TENANT)
    serie_id = uuid.uuid4()
    expediente_id = uuid.uuid4()
    transferencia_id = uuid.uuid4()
    firmado_at = datetime(2026, 4, 1, tzinfo=UTC)
    conn.fetchrow.side_effect = [
        make_expediente_record(exp_id=expediente_id, trd_serie_id=serie_id),
        make_trd_serie_record(serie_id=serie_id, archivo_gestion_years=5, archivo_central_years=8),
    ]

    result = await service._resolve_seal_retention_acta(
        transferencia_id, expediente_id, firmado_at=firmado_at
    )

    assert result == (13, date(2026, 4, 1))


@pytest.mark.asyncio
async def test_resolve_seal_retention_acta_none_when_firmado_at_missing() -> None:
    """Fail-closed sin siquiera tocar BD: `firmado_at=None` no debería
    ocurrir con `estado='firmado'` (ver `mark_acta_firmada`), pero el método
    no lo asume."""
    conn = _mock_conn()
    service = TransferenciaService(conn, TENANT)

    result = await service._resolve_seal_retention_acta(
        uuid.uuid4(), uuid.uuid4(), firmado_at=None
    )

    assert result is None
    conn.fetchrow.assert_not_called()


@pytest.mark.asyncio
async def test_resolve_seal_retention_acta_none_when_expediente_missing() -> None:
    conn = _mock_conn()
    service = TransferenciaService(conn, TENANT)
    conn.fetchrow.return_value = None

    result = await service._resolve_seal_retention_acta(
        uuid.uuid4(), uuid.uuid4(), firmado_at=datetime.now(tz=UTC)
    )

    assert result is None


@pytest.mark.asyncio
async def test_resolve_seal_retention_acta_none_when_no_trd_serie() -> None:
    conn = _mock_conn()
    service = TransferenciaService(conn, TENANT)
    conn.fetchrow.return_value = make_expediente_record(trd_serie_id=None)

    result = await service._resolve_seal_retention_acta(
        uuid.uuid4(), uuid.uuid4(), firmado_at=datetime.now(tz=UTC)
    )

    assert result is None


@pytest.mark.asyncio
async def test_resolve_seal_retention_acta_none_when_serie_not_found() -> None:
    conn = _mock_conn()
    service = TransferenciaService(conn, TENANT)
    serie_id = uuid.uuid4()
    conn.fetchrow.side_effect = [
        make_expediente_record(trd_serie_id=serie_id),
        None,  # get_trd_serie_by_id: serie borrada/no encontrada
    ]

    result = await service._resolve_seal_retention_acta(
        uuid.uuid4(), uuid.uuid4(), firmado_at=datetime.now(tz=UTC)
    )

    assert result is None


@pytest.mark.asyncio
async def test_resolve_seal_retention_acta_none_when_total_is_zero() -> None:
    conn = _mock_conn()
    service = TransferenciaService(conn, TENANT)
    serie_id = uuid.uuid4()
    conn.fetchrow.side_effect = [
        make_expediente_record(trd_serie_id=serie_id),
        make_trd_serie_record(
            serie_id=serie_id, archivo_gestion_years=None, archivo_central_years=None
        ),
    ]

    result = await service._resolve_seal_retention_acta(
        uuid.uuid4(), uuid.uuid4(), firmado_at=datetime.now(tz=UTC)
    )

    assert result is None


@pytest.mark.asyncio
async def test_resolve_seal_retention_acta_none_when_total_exceeds_100_years() -> None:
    conn = _mock_conn()
    service = TransferenciaService(conn, TENANT)
    serie_id = uuid.uuid4()
    conn.fetchrow.side_effect = [
        make_expediente_record(trd_serie_id=serie_id),
        make_trd_serie_record(
            serie_id=serie_id, archivo_gestion_years=60, archivo_central_years=60
        ),
    ]

    result = await service._resolve_seal_retention_acta(
        uuid.uuid4(), uuid.uuid4(), firmado_at=datetime.now(tz=UTC)
    )

    assert result is None


@pytest.mark.asyncio
async def test_resolve_seal_retention_acta_anchors_on_firmado_at_not_closed_at() -> None:
    """El plazo se ancla en la FECHA DE FIRMA del acta, no en el cierre del
    expediente -- un acta puede sellarse mucho después del cierre (H-H,
    transferencia primaria/secundaria), y anclar al cierre subestimaría el
    plazo real de custodia del acta como artefacto derivado."""
    conn = _mock_conn()
    service = TransferenciaService(conn, TENANT)
    serie_id = uuid.uuid4()
    # closed_at deliberadamente MUY anterior a firmado_at -- si el método
    # usara closed_at por error, la fecha resultante sería 2020, no 2027.
    conn.fetchrow.side_effect = [
        make_expediente_record(
            trd_serie_id=serie_id, exp_status="transferred", closed_at=datetime(2020, 1, 1, tzinfo=UTC)
        ),
        make_trd_serie_record(serie_id=serie_id, archivo_gestion_years=3, archivo_central_years=2),
    ]

    result = await service._resolve_seal_retention_acta(
        uuid.uuid4(), uuid.uuid4(), firmado_at=datetime(2027, 6, 15, tzinfo=UTC)
    )

    assert result == (5, date(2027, 6, 15))


# ---------------------------------------------------------------------------
# sellar_acta -- petición best-effort, espejo de IndexService.sellar_expediente
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_sellar_acta_omitted_when_firma_row_missing() -> None:
    conn = _mock_conn()
    service = TransferenciaService(conn, TENANT)

    with patch("storage.api.seal", new=AsyncMock()) as seal:
        resultado = await service.sellar_acta(uuid.uuid4(), actor_id=str(USER_ID), origen="close")

    assert resultado == "omitido"
    seal.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "overrides",
    [
        {"estado": "pendiente_firma"},
        {"seal_requested_at": datetime(2026, 4, 2, tzinfo=UTC)},
        {"firmado_file_id": None},
    ],
    ids=["no-firmado", "ya-pedido", "sin-xml"],
)
async def test_sellar_acta_omitted_when_not_eligible(overrides: dict) -> None:
    conn = _mock_conn()
    service = TransferenciaService(conn, TENANT)
    conn.fetchrow.return_value = _acta_firma_row(**overrides)

    with patch("storage.api.seal", new=AsyncMock()) as seal:
        resultado = await service.sellar_acta(uuid.uuid4(), actor_id=str(USER_ID), origen="close")

    assert resultado == "omitido"
    seal.assert_not_awaited()
    assert _bump_calls(conn) == []


@pytest.mark.asyncio
async def test_sellar_acta_omitted_when_transferencia_missing() -> None:
    """El acta existe y está firmada, pero `TransferenciaRepository.get` devuelve `None`
    (caso defensivo: no debería ocurrir con una FK real, pero el método no lo asume)."""
    conn = _mock_conn()
    service = TransferenciaService(conn, TENANT)
    firma_row = _acta_firma_row()
    conn.fetchrow.side_effect = [firma_row, None]

    with patch("storage.api.seal", new=AsyncMock()) as seal:
        resultado = await service.sellar_acta(
            firma_row["transferencia_id"], actor_id=str(USER_ID), origen="close"
        )

    assert resultado == "omitido"
    seal.assert_not_awaited()


@pytest.mark.asyncio
async def test_sellar_acta_requests_transfer_received_seal_of_the_signed_xml() -> None:
    """El sello lleva el evento, el dueño, el expediente (un hold lo alcanza), la retención
    resuelta y el `file_id` derivado de la fila del acta -- nunca de una entrada externa."""
    conn = _mock_conn()
    service = TransferenciaService(conn, TENANT)
    expediente_id = uuid.uuid4()
    conn.execute.return_value = "UPDATE 1"
    firma_row, _ = _preparar(conn, service, expediente_id=expediente_id, retention=(5, date(2026, 4, 1)))

    with patch("storage.api.seal", new=AsyncMock(return_value=_outcome())) as seal:
        resultado = await service.sellar_acta(
            firma_row["transferencia_id"], actor_id=str(USER_ID), origen="close"
        )

    assert resultado == "pedido"
    seal.assert_awaited_once()
    kw = seal.await_args.kwargs
    assert kw["tenant_slug"] == TENANT
    assert kw["event"] == "transfer_received"
    assert kw["owner_type"] == "transferencia"
    assert kw["owner_id"] == str(firma_row["transferencia_id"])
    assert kw["expediente_id"] == str(expediente_id)
    assert kw["artifacts"] == [
        storage_api.SealArtifactInput(firma_row["firmado_file_id"], "acta", "acta-fuid.xml")
    ]
    assert kw["retencion_anios"] == 5
    assert kw["fecha_inicio"] == date(2026, 4, 1)
    assert kw["metadata"]["transferencia_id"] == str(firma_row["transferencia_id"])
    assert kw["requested_by"] == str(USER_ID)
    # La retención se resuelve con el instante de la FIRMA del acta.
    service._resolve_seal_retention_acta.assert_awaited_once_with(  # type: ignore[attr-defined]
        firma_row["transferencia_id"], expediente_id, firmado_at=firma_row["firmado_at"]
    )


@pytest.mark.asyncio
async def test_sellar_acta_reconciliation_requests_as_system_reconciler() -> None:
    """Desde la barrida no hay actor humano: pide (y asienta) el reconciliador del sistema."""
    conn = _mock_conn()
    service = TransferenciaService(conn, TENANT)
    conn.execute.return_value = "UPDATE 1"
    firma_row, _ = _preparar(conn, service)

    with patch("storage.api.seal", new=AsyncMock(return_value=_outcome())) as seal:
        resultado = await service.sellar_acta(
            firma_row["transferencia_id"], actor_id=None, origen="reconciliation"
        )

    assert resultado == "pedido"
    assert seal.await_args.kwargs["requested_by"] == str(SYSTEM_RECONCILER_ID)
    audit = _audit_calls(conn)
    assert len(audit) == 1
    assert str(SYSTEM_RECONCILER_ID) in audit[0].args
    assert "system" in audit[0].args


@pytest.mark.asyncio
async def test_sellar_acta_success_marks_atomically_and_audits() -> None:
    conn = _mock_conn()
    service = TransferenciaService(conn, TENANT)
    expediente_id = uuid.uuid4()
    conn.execute.return_value = "UPDATE 1"  # mark_acta_seal_requested: affected=1
    firma_row, _ = _preparar(conn, service, expediente_id=expediente_id)
    seal_id = uuid.uuid4()

    with patch("storage.api.seal", new=AsyncMock(return_value=_outcome(seal_id))):
        resultado = await service.sellar_acta(
            firma_row["transferencia_id"], actor_id=str(USER_ID), origen="close"
        )

    assert resultado == "pedido"
    conn.transaction.assert_called()
    marca = _calls(conn, "seal_requested_at = now()")
    assert len(marca) == 1
    assert "seal_requested_at IS NULL" in marca[0].args[0]  # idempotente
    assert marca[0].args[1:] == (firma_row["transferencia_id"], seal_id)

    audit = _audit_calls(conn)
    assert len(audit) == 1
    assert audit[0].args[5] == "archive.acta_seal_requested"
    assert audit[0].args[6] == "transferencia_acta"
    payload = json.loads(audit[0].args[8])
    assert payload["seal_id"] == str(seal_id)
    assert payload["expediente_id"] == str(expediente_id)
    assert payload["retencion_anios"] == 5
    assert payload["origen"] == "close"
    assert _bump_calls(conn) == []


@pytest.mark.asyncio
async def test_sellar_acta_lost_race_does_not_write_phantom_audit() -> None:
    """`mark_acta_seal_requested` casa 0 filas (el disparo post-commit y una barrida pidieron a
    la vez; storage deduplica por dueño) -> NO se escribe el asiento fantasma."""
    conn = _mock_conn()
    service = TransferenciaService(conn, TENANT)
    conn.execute.return_value = "UPDATE 0"  # affected=0: perdió la carrera
    firma_row, _ = _preparar(conn, service)

    with patch("storage.api.seal", new=AsyncMock(return_value=_outcome())):
        resultado = await service.sellar_acta(
            firma_row["transferencia_id"], actor_id=str(USER_ID), origen="close"
        )

    assert resultado == "omitido"
    assert _audit_calls(conn) == []


@pytest.mark.asyncio
async def test_sellar_acta_rejected_seal_schedules_backoff_not_agotado() -> None:
    conn = _mock_conn()
    service = TransferenciaService(conn, TENANT)
    firma_row, _ = _preparar(conn, service, firma_row=_acta_firma_row(seal_request_intentos=0))

    with patch(
        "storage.api.seal", new=AsyncMock(side_effect=storage_api.SealInvalidError("archivo inexistente"))
    ):
        resultado = await service.sellar_acta(
            firma_row["transferencia_id"], actor_id=str(USER_ID), origen="close"
        )

    assert resultado == "pendiente"
    bump = _bump_calls(conn)
    assert len(bump) == 1
    # params: (transferencia_id, proximo_at, ultimo_error, agotado)
    assert bump[0].args[1] == firma_row["transferencia_id"]
    assert bump[0].args[2] is not None  # próximo intento programado
    assert bump[0].args[3] == "sello_invalido"
    assert bump[0].args[4] is False
    assert _calls(conn, "seal_requested_at = now()") == []
    assert _audit_calls(conn) == []


@pytest.mark.asyncio
async def test_sellar_acta_exhausts_after_max_intentos_and_audits() -> None:
    conn = _mock_conn()
    service = TransferenciaService(conn, TENANT)
    max_intentos = settings.indice_reconciliation_max_intentos
    firma_row, _ = _preparar(
        conn, service, firma_row=_acta_firma_row(seal_request_intentos=max_intentos - 1)
    )

    with patch(
        "storage.api.seal", new=AsyncMock(side_effect=storage_api.SealInvalidError("retención"))
    ):
        resultado = await service.sellar_acta(
            firma_row["transferencia_id"], actor_id=None, origen="reconciliation"
        )

    assert resultado == "agotado"
    bump = _bump_calls(conn)
    assert bump[0].args[4] is True  # agotado
    assert bump[0].args[2] is None  # sin próximo intento programado

    audit = _audit_calls(conn)
    assert len(audit) == 1
    assert audit[0].args[5] == "archive.acta_seal_request_agotado"
    payload = json.loads(audit[0].args[8])
    assert payload == {"seal_request_intentos": max_intentos, "motivo": "sello_invalido"}


@pytest.mark.asyncio
async def test_sellar_acta_trd_sin_retencion_uses_backoff_not_immediate_agotado() -> None:
    """Fail-closed sin TRD resoluble: no se pide un sello con una fecha inventada; entra al
    MISMO backoff que cualquier otro fallo (no se agota en el primer intento)."""
    conn = _mock_conn()
    service = TransferenciaService(conn, TENANT)
    firma_row, _ = _preparar(conn, service, retention=None)

    with patch("storage.api.seal", new=AsyncMock()) as seal:
        resultado = await service.sellar_acta(
            firma_row["transferencia_id"], actor_id=None, origen="reconciliation"
        )

    assert resultado == "pendiente"
    seal.assert_not_awaited()
    bump = _bump_calls(conn)
    assert bump[0].args[3] == "trd_sin_retencion"
    assert bump[0].args[4] is False


@pytest.mark.asyncio
async def test_sellar_acta_unexpected_storage_failure_counts_attempt_without_mark() -> None:
    """Un fallo imprevisto de storage (la BD no responde) no marca ni asienta, pero cuenta
    como intento (`storage_error`) con el mismo backoff: nunca se reintenta sin límite."""
    conn = _mock_conn()
    service = TransferenciaService(conn, TENANT)
    firma_row, _ = _preparar(conn, service)

    with patch("storage.api.seal", new=AsyncMock(side_effect=RuntimeError("storage caído"))):
        resultado = await service.sellar_acta(
            firma_row["transferencia_id"], actor_id=str(USER_ID), origen="close"
        )

    assert resultado == "pendiente"
    assert _calls(conn, "seal_requested_at = now()") == []
    assert _audit_calls(conn) == []
    bump = _bump_calls(conn)
    assert bump[0].args[3] == "storage_error"
    assert bump[0].args[4] is False


@pytest.mark.asyncio
async def test_sellar_acta_never_raises_on_unexpected_exception() -> None:
    """Best-effort real: una excepción NO prevista queda contenida -- NUNCA se propaga al
    llamador (el sellado XAdES del acta ya es un hecho consumado)."""
    conn = _mock_conn()
    service = TransferenciaService(conn, TENANT)
    conn.fetchrow.side_effect = RuntimeError("boom (itest)")

    resultado = await service.sellar_acta(uuid.uuid4(), actor_id=str(USER_ID), origen="close")

    assert resultado == "pendiente"
