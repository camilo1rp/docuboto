# OrpycaMCP — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
# Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
# Contacto: aurigadl@gmail.com
#
# Software libre: este archivo se distribuye bajo la Licencia Pública General
# Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
# conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
# SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.


"""AREA-07-10 / ADR-050: el XML de cada firma PERSONAL del acta se sella (`transfer_signature`).

Se cablea como el acta: la petición nace en `transferencia_seal_request` en la MISMA tx que la
firma, se pide post-commit best-effort y la barrida `run_once_transfer_seal_request` la repite
con backoff. Lo que NO entra aquí es la decisión de dominio «firma_inobtenible»: esto solo sella
lo firmado.
"""

from __future__ import annotations

import json
import uuid
from contextlib import asynccontextmanager
from datetime import UTC, date, datetime
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from archive.core.actor import Actor
from archive.core.constants import SYSTEM_RECONCILER_ID
from archive.services.transferencia_service import TransferenciaService
from docuboto.config import archive as settings
from signature.api import SignPersonalOutcome
from storage import api as storage_api
from tests.archive.conftest import (
    SELLAR_FIRMA_PERSONAL_REAL,
    USER_ID,
    make_expediente_record,
)
from tests.archive.test_transferencia_acta_firma_personal import _personal_row, _signed_personal
from tests.archive.test_transferencias import _acta_row, _transfer_row

TENANT = "demo"
FILE_ID = uuid.UUID("97f980c9-d491-50b2-9fae-35d10215f749")


def _conn() -> AsyncMock:
    conn = AsyncMock()
    conn.execute.return_value = "UPDATE 1"
    conn.fetch.return_value = []
    conn.fetchval.return_value = None
    conn.transaction = MagicMock(return_value=AsyncMock())
    return conn


def _fila_sello(rol: str = "recibe", **kw) -> dict:
    tid = kw.pop("transferencia_id", uuid.uuid4())
    base = {
        "event": "transfer_signature",
        "owner_type": "transferencia",
        "owner_id": f"{tid}:{rol}",
        "transferencia_id": tid,
        "firma_personal_id": uuid.uuid4(),
        "excepcion_id": None,
        "revocacion_id": None,
        "seal_requested_at": None,
        "seal_id": None,
        "seal_request_intentos": 0,
        "expediente_id": uuid.uuid4(),
        "actuada_en": datetime(2026, 10, 1, tzinfo=UTC),
        "rol": rol,
    }
    base.update(kw)
    return base


def _preparar(conn: AsyncMock, fila: dict, *, file_id: uuid.UUID | None = FILE_ID) -> None:
    """`get_seal_request` -> la petición; `seal_request_files` -> la firma personal."""
    conn.fetchrow.side_effect = [fila, {"rol": fila["rol"], "firmado_file_id": file_id}]


def _con_retencion(svc: TransferenciaService, resultado=(10, date(2026, 10, 1))):
    svc._resolve_seal_retention_acta = AsyncMock(return_value=resultado)  # type: ignore[method-assign]


def _outcome(seal_id: uuid.UUID | None = None) -> storage_api.SealRequestOutcome:
    return storage_api.SealRequestOutcome(seal_id=seal_id or uuid.uuid4(), status="pending", created=True)


def _calls(conn: AsyncMock, fragmento: str) -> list:
    return [c for c in conn.execute.call_args_list if c.args and fragmento in str(c.args[0])]


async def _sellar(svc: TransferenciaService, fila: dict, *, actor_id, origen):
    return await SELLAR_FIRMA_PERSONAL_REAL(
        svc, fila["transferencia_id"], fila["rol"], actor_id=actor_id, origen=origen
    )


@pytest.mark.asyncio
async def test_firmar_personal_deja_la_peticion_en_la_tx_y_pide_el_sello(
    _firma_personal_sello_doble,
) -> None:
    """La petición se escribe junto a la firma (no se pierde si el proceso muere antes del
    disparo) y el sello se pide post-commit con la transferencia, el rol y el actor."""
    conn = _conn()
    tid, exp_id = uuid.uuid4(), uuid.uuid4()
    inserted = _personal_row(transferencia_id=tid)
    conn.fetchrow.side_effect = [
        _transfer_row(id=tid, expediente_id=exp_id, estado="recibida", decidida_por=str(USER_ID)),
        None,
        make_expediente_record(exp_id=exp_id, nivel_seguridad=1),
        _acta_row(transferencia_id=tid),
        None,
        None,  # get_acta_firma_excepcion -> sin excepción (AREA-07-10)
        inserted,
    ]
    svc = TransferenciaService(conn, TENANT)

    with patch(
        "signature.api.sign_personal",
        new=AsyncMock(return_value=SignPersonalOutcome(signed=_signed_personal())),
    ):
        await svc.firmar_personal(tid, Actor(id=USER_ID), "123456")

    peticion = _calls(conn, "INSERT INTO transferencia_seal_request")
    assert len(peticion) == 1
    rol = inserted["rol"]
    # (event, owner_type, owner_id, transferencia_id, firma_personal_id, excepcion_id, revocacion_id)
    assert peticion[0].args[1:] == (
        "transfer_signature",
        "transferencia",
        f"{tid}:{rol}",
        tid,
        inserted["id"],
        None,
        None,
    )
    assert "ON CONFLICT" in peticion[0].args[0]
    _firma_personal_sello_doble.assert_awaited_once()
    assert _firma_personal_sello_doble.await_args.args == (tid, rol)
    assert _firma_personal_sello_doble.await_args.kwargs == {
        "actor_id": str(USER_ID),
        "origen": "close",
    }


@pytest.mark.asyncio
@pytest.mark.parametrize("rol", ["elabora", "entrega", "recibe"])
async def test_el_sello_lleva_el_dueno_del_rol_y_marca_el_asiento(rol: str) -> None:
    conn = _conn()
    fila = _fila_sello(rol)
    _preparar(conn, fila)
    svc = TransferenciaService(conn, TENANT)
    _con_retencion(svc)
    seal_id = uuid.uuid4()

    with patch("storage.api.seal", new=AsyncMock(return_value=_outcome(seal_id))) as seal:
        resultado = await _sellar(svc, fila, actor_id=str(USER_ID), origen="close")

    assert resultado == "pedido"
    kw = seal.await_args.kwargs
    assert kw["event"] == "transfer_signature"
    assert kw["owner_type"] == "transferencia"
    assert kw["owner_id"] == f"{fila['transferencia_id']}:{rol}"
    # file_id derivado de la fila de la firma personal, nunca de una entrada externa
    assert kw["artifacts"] == [
        storage_api.SealArtifactInput(FILE_ID, "signature", f"firma-personal-{rol}.xml")
    ]
    assert kw["expediente_id"] == str(fila["expediente_id"])
    assert kw["retencion_anios"] == 10
    assert kw["metadata"]["rol"] == rol
    assert kw["requested_by"] == str(USER_ID)
    # la base de la retención es el instante de la FIRMA personal, sin ancla de cadena
    svc._resolve_seal_retention_acta.assert_awaited_once_with(  # type: ignore[attr-defined]
        fila["transferencia_id"], fila["expediente_id"], firmado_at=fila["actuada_en"]
    )
    marca = _calls(conn, "seal_requested_at = now()")
    assert len(marca) == 1 and "seal_requested_at IS NULL" in marca[0].args[0]
    assert marca[0].args[1:] == ("transfer_signature", "transferencia", fila["owner_id"], seal_id)
    asiento = _calls(conn, "INSERT INTO public.audit_log")
    assert len(asiento) == 1
    assert asiento[0].args[5] == "archive.transferencia_seal_requested"
    payload = json.loads(asiento[0].args[8])
    assert payload["event"] == "transfer_signature"
    assert payload["owner_id"] == fila["owner_id"]
    assert payload["seal_id"] == str(seal_id)
    assert payload["objects"] == 1


@pytest.mark.asyncio
async def test_la_reconciliacion_pide_como_el_reconciliador() -> None:
    conn = _conn()
    fila = _fila_sello()
    _preparar(conn, fila)
    svc = TransferenciaService(conn, TENANT)
    _con_retencion(svc)

    with patch("storage.api.seal", new=AsyncMock(return_value=_outcome())) as seal:
        resultado = await _sellar(svc, fila, actor_id=None, origen="reconciliation")

    assert resultado == "pedido"
    assert seal.await_args.kwargs["requested_by"] == str(SYSTEM_RECONCILER_ID)
    asiento = _calls(conn, "INSERT INTO public.audit_log")[0]
    assert str(SYSTEM_RECONCILER_ID) in asiento.args and "system" in asiento.args


@pytest.mark.asyncio
async def test_carrera_perdida_no_escribe_asiento_fantasma() -> None:
    conn = _conn()
    conn.execute.return_value = "UPDATE 0"
    fila = _fila_sello()
    _preparar(conn, fila)
    svc = TransferenciaService(conn, TENANT)
    _con_retencion(svc)

    with patch("storage.api.seal", new=AsyncMock(return_value=_outcome())):
        resultado = await _sellar(svc, fila, actor_id=str(USER_ID), origen="close")

    assert resultado == "omitido"
    assert _calls(conn, "INSERT INTO public.audit_log") == []


@pytest.mark.asyncio
async def test_si_storage_rechaza_reprograma_y_no_lanza(monkeypatch) -> None:
    monkeypatch.setattr(settings, "indice_reconciliation_max_intentos", 8)
    conn = _conn()
    fila = _fila_sello(seal_request_intentos=1)
    _preparar(conn, fila)
    svc = TransferenciaService(conn, TENANT)
    _con_retencion(svc)

    with patch(
        "storage.api.seal", new=AsyncMock(side_effect=storage_api.SealInvalidError("archivo"))
    ):
        resultado = await _sellar(svc, fila, actor_id=str(USER_ID), origen="close")

    assert resultado == "pendiente"
    bump = _calls(conn, "seal_request_intentos = seal_request_intentos + 1")
    assert len(bump) == 1
    _, event, owner_type, owner_id, proximo_at, error, agotado = bump[0].args
    assert (event, owner_type, owner_id) == ("transfer_signature", "transferencia", fila["owner_id"])
    assert error == "sello_invalido" and agotado is False and proximo_at is not None
    assert _calls(conn, "INSERT INTO public.audit_log") == []


@pytest.mark.asyncio
async def test_agotado_asienta_la_alarma() -> None:
    conn = _conn()
    fila = _fila_sello(seal_request_intentos=settings.indice_reconciliation_max_intentos - 1)
    _preparar(conn, fila)
    svc = TransferenciaService(conn, TENANT)
    _con_retencion(svc)

    with patch(
        "storage.api.seal", new=AsyncMock(side_effect=storage_api.SealInvalidError("retención"))
    ):
        resultado = await _sellar(svc, fila, actor_id=None, origen="reconciliation")

    assert resultado == "agotado"
    bump = _calls(conn, "seal_request_intentos = seal_request_intentos + 1")[0]
    assert bump.args[4] is None and bump.args[6] is True
    asiento = _calls(conn, "INSERT INTO public.audit_log")
    assert len(asiento) == 1
    assert asiento[0].args[5] == "archive.transferencia_seal_request_agotado"
    payload = json.loads(asiento[0].args[8])
    assert payload["event"] == "transfer_signature" and payload["owner_id"] == fila["owner_id"]
    assert payload["motivo"] == "sello_invalido"
    assert payload["seal_request_intentos"] == settings.indice_reconciliation_max_intentos


@pytest.mark.asyncio
async def test_sin_retencion_resoluble_no_se_sella_con_una_fecha_inventada() -> None:
    conn = _conn()
    fila = _fila_sello()
    _preparar(conn, fila)
    svc = TransferenciaService(conn, TENANT)
    _con_retencion(svc, resultado=None)

    with patch("storage.api.seal", new=AsyncMock()) as seal:
        resultado = await _sellar(svc, fila, actor_id=str(USER_ID), origen="close")

    assert resultado == "pendiente"
    seal.assert_not_awaited()
    bump = _calls(conn, "seal_request_intentos = seal_request_intentos + 1")
    assert bump[0].args[5] == "trd_sin_retencion"


@pytest.mark.asyncio
async def test_ya_pedido_sin_peticion_o_sin_archivo_se_omite() -> None:
    svc = TransferenciaService(_conn(), TENANT)
    with patch("storage.api.seal", new=AsyncMock()) as seal:
        ya = _fila_sello(seal_requested_at=datetime.now(tz=UTC))
        svc._conn.fetchrow.side_effect = [ya]  # type: ignore[attr-defined]
        assert await _sellar(svc, ya, actor_id="x", origen="close") == "omitido"
        svc._conn.fetchrow.side_effect = [None]  # type: ignore[attr-defined]
        assert await _sellar(svc, _fila_sello(), actor_id="x", origen="close") == "omitido"
        sin = _fila_sello()
        _preparar(svc._conn, sin, file_id=None)  # type: ignore[arg-type]
        assert await _sellar(svc, sin, actor_id="x", origen="close") == "omitido"
    seal.assert_not_awaited()


@pytest.mark.asyncio
async def test_el_metodo_real_nunca_lanza() -> None:
    svc = TransferenciaService(_conn(), TENANT)
    svc._conn.fetchrow.side_effect = RuntimeError("la base se cayó")  # type: ignore[attr-defined]
    resultado = await SELLAR_FIRMA_PERSONAL_REAL(
        svc, uuid.uuid4(), "recibe", actor_id="x", origen="close"
    )
    assert resultado == "pendiente"


# --- la barrida ---------------------------------------------------------------------------


def _pool() -> MagicMock:
    pool = MagicMock()
    glob = AsyncMock()
    glob.fetch.return_value = [{"slug": "tenant-a"}]
    pool.acquire.return_value.__aenter__ = AsyncMock(return_value=glob)
    pool.acquire.return_value.__aexit__ = AsyncMock(return_value=False)
    return pool


@pytest.mark.asyncio
async def test_la_barrida_recoge_actas_firmas_y_constancias_sin_sello() -> None:
    from archive.jobs import indice_reconciliation

    conn = _conn()
    conn.fetchval.return_value = True
    tid = uuid.uuid4()
    exc_id = uuid.uuid4()

    async def _fetch(sql, *args):
        if "FROM transferencia_acta_firma" in sql and "transferencia_seal_request" not in sql:
            return [{"transferencia_id": tid, "seal_request_intentos": 0}]
        if "FROM transferencia_seal_request" in sql:
            return [
                {"event": "transfer_signature", "owner_type": "transferencia",
                 "owner_id": f"{tid}:recibe", "seal_request_intentos": 0},
                {"event": "transfer_exception", "owner_type": "acto",
                 "owner_id": str(exc_id), "seal_request_intentos": 1},
            ]
        return []

    conn.fetch.side_effect = _fetch

    @asynccontextmanager
    async def _acquire(_slug: str):
        yield conn

    acta = AsyncMock(return_value="pedido")
    acto = AsyncMock(side_effect=["pedido", "agotado"])
    with (
        patch("archive.jobs.indice_reconciliation.get_pool", return_value=_pool()),
        patch("archive.jobs.indice_reconciliation.acquire_tenant", _acquire),
        patch.object(TransferenciaService, "sellar_acta", acta),
        patch.object(TransferenciaService, "sellar_acto_transferencia", acto),
    ):
        resumen = await indice_reconciliation.run_once_transfer_seal_request()

    assert resumen == {"pendientes_vistos": 3, "pedidos": 2, "fallidos": 0, "agotados": 1}
    assert acta.await_args.args == (tid,)
    assert acta.await_args.kwargs == {"actor_id": None, "origen": "reconciliation"}
    assert [c.args for c in acto.await_args_list] == [
        ("transfer_signature", "transferencia", f"{tid}:recibe"),
        ("transfer_exception", "acto", str(exc_id)),
    ]
    assert all(
        c.kwargs == {"actor_id": None, "origen": "reconciliation"} for c in acto.await_args_list
    )
    sqls = [c.args[0] for c in conn.fetch.await_args_list]
    assert any("seal_requested_at IS NULL" in s and "seal_request_agotado = FALSE" in s for s in sqls)
    # lock propio de la fase, y se libera
    lock = conn.fetchval.await_args
    assert "pg_try_advisory_lock" in lock.args[0]
    assert lock.args[1] == "orpycamcp:archive:transfer_seal_request"
    unlock = _calls(conn, "pg_advisory_unlock")
    assert len(unlock) == 1 and unlock[0].args[1] == "orpycamcp:archive:transfer_seal_request"


@pytest.mark.asyncio
async def test_la_barrida_con_el_lock_ocupado_no_pide_nada() -> None:
    from archive.jobs import indice_reconciliation

    conn = _conn()
    conn.fetchval.return_value = False

    @asynccontextmanager
    async def _acquire(_slug: str):
        yield conn

    acta = AsyncMock()
    with (
        patch("archive.jobs.indice_reconciliation.get_pool", return_value=_pool()),
        patch("archive.jobs.indice_reconciliation.acquire_tenant", _acquire),
        patch.object(TransferenciaService, "sellar_acta", acta),
    ):
        resumen = await indice_reconciliation.run_once_transfer_seal_request()

    assert resumen["pendientes_vistos"] == 0
    conn.fetch.assert_not_awaited()
    acta.assert_not_awaited()
    assert _calls(conn, "pg_advisory_unlock") == []
