# OrpycaMCP — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
# Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
# Contacto: aurigadl@gmail.com
#
# Software libre: este archivo se distribuye bajo la Licencia Pública General
# Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
# conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
# SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.

"""Sello del cierre del expediente (ADR-050 §1):
`IndexService._resolve_seal_retention` (derivación de retención desde la TRD,
fail-closed) y `IndexService.sellar_expediente` (petición best-effort del sello con
el índice firmado y los anexos vigentes, marca atómica + asiento,
backoff/agotamiento).

Todo pure-unit (conexión mockeada) — la atomicidad/idempotencia REAL contra
Postgres se prueba aparte en `tests/archive/integration/test_indice_seal_atomicity.py`.
"""

from __future__ import annotations

import json
import uuid
from datetime import UTC, date, datetime
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from archive.core.constants import SYSTEM_RECONCILER_ID
from archive.services.index_service import IndexService
from archive.services.retention_math import RetencionDiferida
from archive.services.valoracion_service import ValoracionHoldError
from docuboto.config import archive as settings
from document.api import DocumentUnavailableError
from storage.api import SealInvalidError, SealRequestOutcome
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


def _indice_row(**overrides) -> dict:
    base = {
        "id": uuid.uuid4(),
        "expediente_id": uuid.uuid4(),
        "estado": "firmado",
        "firmado_file_id": uuid.uuid4(),
        "version": 1,
        "seal_requested_at": None,
        "seal_id": None,
        "seal_request_intentos": 0,
        "seal_request_proximo_at": None,
        "seal_request_ultimo_error": None,
        "seal_request_agotado": False,
    }
    base.update(overrides)
    return base


# ---------------------------------------------------------------------------
# _resolve_seal_retention — derivación fail-closed desde la TRD
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_resolve_seal_retention_sums_gestion_and_central_years() -> None:
    conn = _mock_conn()
    index = IndexService(conn, TENANT)
    serie_id = uuid.uuid4()
    expediente_id = uuid.uuid4()
    closed_at = datetime(2026, 3, 15, tzinfo=UTC)
    conn.fetchrow.side_effect = [
        make_expediente_record(
            exp_id=expediente_id, trd_serie_id=serie_id, exp_status="closed", closed_at=closed_at
        ),
        make_trd_serie_record(
            serie_id=serie_id, archivo_gestion_years=5, archivo_central_years=8
        ),
    ]

    result = await index._resolve_seal_retention(expediente_id)

    assert result == (13, date(2026, 3, 15))


@pytest.mark.asyncio
async def test_resolve_seal_retention_none_when_expediente_missing() -> None:
    conn = _mock_conn()
    index = IndexService(conn, TENANT)
    conn.fetchrow.return_value = None

    assert await index._resolve_seal_retention(uuid.uuid4()) is None


@pytest.mark.asyncio
async def test_resolve_seal_retention_none_when_not_closed() -> None:
    conn = _mock_conn()
    index = IndexService(conn, TENANT)
    conn.fetchrow.return_value = make_expediente_record(
        trd_serie_id=uuid.uuid4(), exp_status="open", closed_at=None
    )

    assert await index._resolve_seal_retention(uuid.uuid4()) is None


@pytest.mark.asyncio
async def test_resolve_seal_retention_none_when_no_trd_serie() -> None:
    conn = _mock_conn()
    index = IndexService(conn, TENANT)
    conn.fetchrow.return_value = make_expediente_record(
        trd_serie_id=None, exp_status="closed", closed_at=datetime.now(tz=UTC)
    )

    assert await index._resolve_seal_retention(uuid.uuid4()) is None


@pytest.mark.asyncio
async def test_resolve_seal_retention_none_when_serie_not_found() -> None:
    conn = _mock_conn()
    index = IndexService(conn, TENANT)
    serie_id = uuid.uuid4()
    conn.fetchrow.side_effect = [
        make_expediente_record(
            trd_serie_id=serie_id, exp_status="closed", closed_at=datetime.now(tz=UTC)
        ),
        None,  # get_trd_serie_by_id: serie borrada/no encontrada
    ]

    assert await index._resolve_seal_retention(uuid.uuid4()) is None


@pytest.mark.asyncio
async def test_resolve_seal_retention_none_when_total_is_zero() -> None:
    """TRD sin años de retención declarados (ambos None/0) — fail-closed, NO
    se inventa una retención mínima arbitraria."""
    conn = _mock_conn()
    index = IndexService(conn, TENANT)
    serie_id = uuid.uuid4()
    conn.fetchrow.side_effect = [
        make_expediente_record(
            trd_serie_id=serie_id, exp_status="closed", closed_at=datetime.now(tz=UTC)
        ),
        make_trd_serie_record(serie_id=serie_id, archivo_gestion_years=None, archivo_central_years=None),
    ]

    assert await index._resolve_seal_retention(uuid.uuid4()) is None


@pytest.mark.asyncio
async def test_resolve_seal_retention_none_when_total_exceeds_100_years() -> None:
    """Defensa en profundidad: el mismo techo [1, 100] que exige
    `RetentionMixin` de storage-service, verificado TAMBIÉN en este lado."""
    conn = _mock_conn()
    index = IndexService(conn, TENANT)
    serie_id = uuid.uuid4()
    conn.fetchrow.side_effect = [
        make_expediente_record(
            trd_serie_id=serie_id, exp_status="closed", closed_at=datetime.now(tz=UTC)
        ),
        make_trd_serie_record(serie_id=serie_id, archivo_gestion_years=60, archivo_central_years=60),
    ]

    assert await index._resolve_seal_retention(uuid.uuid4()) is None


# ---------------------------------------------------------------------------
# sellar_expediente — petición best-effort del sello del cierre
# ---------------------------------------------------------------------------

_VIGENTE = uuid.uuid4()
_EXCLUIDO = uuid.uuid4()


def _expediente(expediente_id: uuid.UUID) -> MagicMock:
    """Expediente cerrado con UN radicado vigente y uno excluido (su hueco ya está en el
    índice: sus anexos NO se sellan)."""
    exp = MagicMock()
    exp.id = expediente_id
    exp.code = "EXP-2026-0007"
    exp.closed_at = datetime(2026, 3, 15, tzinfo=UTC)
    exp.trd_serie_id = uuid.uuid4()
    exp.radicados = [
        MagicMock(radicado_id=_VIGENTE, estado="vinculado"),
        MagicMock(radicado_id=_EXCLUIDO, estado="excluido"),
    ]
    return exp


def _preparar(index: IndexService, row: dict, *, retencion=(10, date(2026, 3, 15))) -> MagicMock:
    exp = _expediente(row["expediente_id"])
    index._resolve_seal_retention = AsyncMock(return_value=retencion)
    index._archive.get_expediente_by_id = AsyncMock(return_value=exp)
    index._archive.get_trd_serie_by_id = AsyncMock(return_value=MagicMock(code="S-100"))
    return exp


def _anexos(row: dict) -> dict:
    """Dos anexos del radicado vigente (uno repite el `file_id` del índice: no se duplica)
    y uno del excluido (no debe sellarse)."""
    return {
        str(_VIGENTE): [
            {"file_id": str(uuid.uuid4()), "filename": "oficio.pdf"},
            {"file_id": str(row["firmado_file_id"]), "filename": "duplicado.xml"},
        ],
        str(_EXCLUIDO): [{"file_id": str(uuid.uuid4()), "filename": "no-va.pdf"}],
    }


def _bumps(conn: AsyncMock) -> list:
    return [
        c
        for c in conn.execute.call_args_list
        if c.args and "seal_request_intentos = seal_request_intentos + 1" in c.args[0]
    ]


def _audits(conn: AsyncMock) -> list:
    return [
        c
        for c in conn.execute.call_args_list
        if c.args and "INSERT INTO public.audit_log" in c.args[0]
    ]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "row",
    [
        None,
        _indice_row(estado="pendiente_firma"),
        _indice_row(seal_requested_at=datetime.now(tz=UTC)),
        _indice_row(firmado_file_id=None),
    ],
    ids=["sin-indice", "sin-firmar", "ya-pedido", "sin-xml-firmado"],
)
async def test_sellar_expediente_omitido_sin_tocar_storage(row) -> None:
    conn = _mock_conn()
    index = IndexService(conn, TENANT)
    conn.fetchrow.return_value = row

    with patch("storage.api.seal", new=AsyncMock()) as seal:
        resultado = await index.sellar_expediente(
            uuid.uuid4(), uuid.uuid4(), actor_id=str(USER_ID), origen="close"
        )

    assert resultado == "omitido"
    seal.assert_not_awaited()
    assert _bumps(conn) == []


@pytest.mark.asyncio
async def test_sellar_expediente_pide_el_sello_con_indice_y_anexos_vigentes_y_la_retencion_trd() -> None:
    conn = _mock_conn()
    index = IndexService(conn, TENANT)
    row = _indice_row()
    conn.fetchrow.return_value = row
    conn.execute.return_value = "UPDATE 1"  # mark_seal_requested: affected=1
    _preparar(index, row)
    seal_id = uuid.uuid4()
    anexos = _anexos(row)

    with (
        patch("document.api.fetch_anexos", new=AsyncMock(return_value=anexos)) as fetch,
        patch(
            "storage.api.seal",
            new=AsyncMock(return_value=SealRequestOutcome(seal_id, "pending", True)),
        ) as seal,
    ):
        resultado = await index.sellar_expediente(
            row["expediente_id"], row["id"], actor_id=str(USER_ID), origen="close"
        )

    assert resultado == "pedido"
    # Solo se piden los anexos de los radicados VIGENTES.
    assert fetch.await_args.kwargs["radicado_ids"] == [_VIGENTE]
    kw = seal.await_args.kwargs
    assert kw["event"] == "expediente_closed"
    assert kw["owner_type"] == "expediente"
    assert kw["owner_id"] == str(row["expediente_id"])
    assert kw["retencion_anios"] == 10
    assert kw["fecha_inicio"] == date(2026, 3, 15)
    assert kw["retencion_diferida"] is None
    assert kw["requested_by"] == str(USER_ID)
    assert kw["metadata"]["expediente_code"] == "EXP-2026-0007"
    assert kw["metadata"]["trd_serie"] == "S-100"
    artefactos = [(a.file_id, a.role) for a in kw["artifacts"]]
    assert artefactos == [
        (row["firmado_file_id"], "index"),
        (uuid.UUID(anexos[str(_VIGENTE)][0]["file_id"]), "document"),
    ]

    marca = [c for c in conn.execute.call_args_list if c.args and "seal_requested_at = now()" in c.args[0]]
    assert len(marca) == 1
    assert marca[0].args[1:] == (row["id"], seal_id)

    audits = _audits(conn)
    assert len(audits) == 1
    assert audits[0].args[5] == "archive.expediente_seal_requested"
    assert audits[0].args[6] == "expediente_indice"
    payload = json.loads(audits[0].args[8])
    assert payload["seal_id"] == str(seal_id)
    assert payload["objects"] == 2
    assert payload["retencion_anios"] == 10
    assert payload["origen"] == "close"


@pytest.mark.asyncio
async def test_sellar_expediente_sin_radicados_vigentes_sella_solo_el_indice() -> None:
    conn = _mock_conn()
    index = IndexService(conn, TENANT)
    row = _indice_row()
    conn.fetchrow.return_value = row
    conn.execute.return_value = "UPDATE 1"
    exp = _preparar(index, row)
    exp.radicados = []

    with (
        patch("document.api.fetch_anexos", new=AsyncMock()) as fetch,
        patch(
            "storage.api.seal",
            new=AsyncMock(return_value=SealRequestOutcome(uuid.uuid4(), "pending", True)),
        ) as seal,
    ):
        resultado = await index.sellar_expediente(
            row["expediente_id"], row["id"], actor_id=None, origen="reconciliation"
        )

    assert resultado == "pedido"
    fetch.assert_not_awaited()
    assert [a.role for a in seal.await_args.kwargs["artifacts"]] == ["index"]
    # Acto de sistema: lo pide el reconciliador.
    assert seal.await_args.kwargs["requested_by"] == str(SYSTEM_RECONCILER_ID)


@pytest.mark.asyncio
async def test_sellar_expediente_fondo_acumulado_vencido_pide_retencion_diferida() -> None:
    """ADR-043: calendario vencido -> sin fecha, solo el hold `valoracion_pendiente`."""
    conn = _mock_conn()
    index = IndexService(conn, TENANT)
    row = _indice_row()
    conn.fetchrow.return_value = row
    conn.execute.return_value = "UPDATE 1"
    _preparar(index, row, retencion=RetencionDiferida())

    with (
        patch("document.api.fetch_anexos", new=AsyncMock(return_value={})),
        patch(
            "storage.api.seal",
            new=AsyncMock(return_value=SealRequestOutcome(uuid.uuid4(), "pending", True)),
        ) as seal,
    ):
        resultado = await index.sellar_expediente(
            row["expediente_id"], row["id"], actor_id=None, origen="reconciliation"
        )

    assert resultado == "pedido"
    kw = seal.await_args.kwargs
    assert kw["retencion_diferida"] == "valoracion_pendiente"
    assert kw["retencion_anios"] is None and kw["fecha_inicio"] is None
    payload = json.loads(_audits(conn)[0].args[8])
    assert payload["retencion_diferida"] == "valoracion_pendiente"


@pytest.mark.asyncio
async def test_sellar_expediente_carrera_perdida_no_escribe_asiento_fantasma() -> None:
    """`mark_seal_requested` casa 0 filas (otra llamada ya lo marcó) -> sin asiento."""
    conn = _mock_conn()
    index = IndexService(conn, TENANT)
    row = _indice_row()
    conn.fetchrow.return_value = row
    conn.execute.return_value = "UPDATE 0"
    _preparar(index, row)

    with (
        patch("document.api.fetch_anexos", new=AsyncMock(return_value={})),
        patch(
            "storage.api.seal",
            new=AsyncMock(return_value=SealRequestOutcome(uuid.uuid4(), "pending", False)),
        ),
    ):
        resultado = await index.sellar_expediente(
            row["expediente_id"], row["id"], actor_id=str(USER_ID), origen="close"
        )

    assert resultado == "omitido"
    assert _audits(conn) == []


@pytest.mark.asyncio
async def test_sellar_expediente_trd_sin_retencion_entra_al_backoff() -> None:
    """Fail-closed sin TRD resoluble: backoff, no agotado inmediato (la serie se puede
    corregir y la próxima barrida reintenta)."""
    conn = _mock_conn()
    index = IndexService(conn, TENANT)
    row = _indice_row()
    conn.fetchrow.return_value = row
    _preparar(index, row, retencion=None)

    with patch("storage.api.seal", new=AsyncMock()) as seal:
        resultado = await index.sellar_expediente(
            row["expediente_id"], row["id"], actor_id=None, origen="reconciliation"
        )

    assert resultado == "pendiente"
    seal.assert_not_awaited()
    bumps = _bumps(conn)
    assert len(bumps) == 1
    # params: (indice_id, proximo_at, ultimo_error, agotado)
    assert bumps[0].args[3] == "trd_sin_retencion"
    assert bumps[0].args[4] is False
    assert bumps[0].args[2] is not None


@pytest.mark.asyncio
async def test_sellar_expediente_hold_de_valoracion_no_fijado_entra_al_backoff() -> None:
    conn = _mock_conn()
    index = IndexService(conn, TENANT)
    row = _indice_row()
    conn.fetchrow.return_value = row
    _preparar(index, row)
    index._resolve_seal_retention = AsyncMock(side_effect=ValoracionHoldError("storage caído"))

    with patch("storage.api.seal", new=AsyncMock()) as seal:
        resultado = await index.sellar_expediente(
            row["expediente_id"], row["id"], actor_id=None, origen="reconciliation"
        )

    assert resultado == "pendiente"
    seal.assert_not_awaited()
    assert _bumps(conn)[0].args[3] == "hold_valoracion_no_fijado"


@pytest.mark.asyncio
async def test_sellar_expediente_document_no_responde_entra_al_backoff() -> None:
    conn = _mock_conn()
    index = IndexService(conn, TENANT)
    row = _indice_row()
    conn.fetchrow.return_value = row
    _preparar(index, row)

    with (
        patch(
            "document.api.fetch_anexos",
            new=AsyncMock(side_effect=DocumentUnavailableError("caído")),
        ),
        patch("storage.api.seal", new=AsyncMock()) as seal,
    ):
        resultado = await index.sellar_expediente(
            row["expediente_id"], row["id"], actor_id=None, origen="reconciliation"
        )

    assert resultado == "pendiente"
    seal.assert_not_awaited()
    assert _bumps(conn)[0].args[3] == "document_service_error"


@pytest.mark.asyncio
async def test_sellar_expediente_sello_invalido_entra_al_backoff() -> None:
    conn = _mock_conn()
    index = IndexService(conn, TENANT)
    row = _indice_row()
    conn.fetchrow.return_value = row
    _preparar(index, row)

    with (
        patch("document.api.fetch_anexos", new=AsyncMock(return_value={})),
        patch("storage.api.seal", new=AsyncMock(side_effect=SealInvalidError("archivo inexistente"))),
    ):
        resultado = await index.sellar_expediente(
            row["expediente_id"], row["id"], actor_id=None, origen="reconciliation"
        )

    assert resultado == "pendiente"
    assert _bumps(conn)[0].args[3] == "sello_invalido"
    marca = [c for c in conn.execute.call_args_list if c.args and "seal_requested_at = now()" in c.args[0]]
    assert marca == []


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("retencion", "efecto", "motivo"),
    [
        (None, None, "trd_sin_retencion"),
        ((5, date(2026, 1, 1)), DocumentUnavailableError("caído"), "document_service_error"),
        ((5, date(2026, 1, 1)), SealInvalidError("retención fuera de rango"), "sello_invalido"),
    ],
    ids=["trd", "document", "sello-invalido"],
)
async def test_sellar_expediente_se_agota_tras_el_maximo_y_lo_asienta(retencion, efecto, motivo) -> None:
    conn = _mock_conn()
    index = IndexService(conn, TENANT)
    row = _indice_row(seal_request_intentos=settings.indice_reconciliation_max_intentos - 1)
    conn.fetchrow.return_value = row
    _preparar(index, row, retencion=retencion)
    fetch = AsyncMock(side_effect=efecto) if isinstance(efecto, DocumentUnavailableError) else AsyncMock(return_value={})
    seal = AsyncMock(side_effect=efecto) if isinstance(efecto, SealInvalidError) else AsyncMock()

    with patch("document.api.fetch_anexos", new=fetch), patch("storage.api.seal", new=seal):
        resultado = await index.sellar_expediente(
            row["expediente_id"], row["id"], actor_id=None, origen="reconciliation"
        )

    assert resultado == "agotado"
    bump = _bumps(conn)[0]
    assert bump.args[3] == motivo
    assert bump.args[4] is True  # agotado
    assert bump.args[2] is None  # sin próximo intento
    audits = _audits(conn)
    assert len(audits) == 1
    assert audits[0].args[5] == "archive.expediente_seal_request_agotado"
    payload = json.loads(audits[0].args[8])
    assert payload["motivo"] == motivo
    assert payload["seal_request_intentos"] == settings.indice_reconciliation_max_intentos


@pytest.mark.asyncio
async def test_sellar_expediente_nunca_lanza_ante_una_excepcion_imprevista() -> None:
    """Best-effort real: el cierre ya es un hecho consumado."""
    conn = _mock_conn()
    index = IndexService(conn, TENANT)
    conn.fetchrow.side_effect = RuntimeError("boom (itest)")

    resultado = await index.sellar_expediente(
        uuid.uuid4(), uuid.uuid4(), actor_id=str(USER_ID), origen="close"
    )

    assert resultado == "pendiente"
