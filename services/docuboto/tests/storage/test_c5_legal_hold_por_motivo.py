# OrpycaMCP — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
# Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
# Contacto: aurigadl@gmail.com
#
# Software libre: este archivo se distribuye bajo la Licencia Pública General
# Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
# conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
# SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.

"""Retenciones legales por MOTIVO (C-5/C7, ADR-043) sobre los sellos (ADR-050). Unitarias
(conexión de mentira); el SQL real, el lock y lo que el hold hace en los sellos viven en
`tests/storage/integration/test_legal_hold_real_sql.py` y `test_seal_real_sql.py`.

Sin rutas HTTP (ADR-047): se llama a `storage.api`. Fijar o levantar escribe el registro
(`preservacion_legal_hold`) y su asiento en una transacción, bajo el lock exclusivo del hold
del expediente, y después lleva el registro a los sellos con `SealService.sync_legal_hold`
(best-effort: el bucle `seal-pending` repara la diferencia). Aquí `sync_legal_hold` es un doble
que anota cuándo se llamó.

Cada prueba dice qué MUTACIÓN del código la pondría en rojo.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from unittest.mock import AsyncMock, patch

import pytest
from pydantic import ValidationError

from docuboto import config as config_module
from storage import api as storage_api
from storage.api import StorageLegalHoldError
from storage.core.hold_lock import hold_lock_key
from storage.schemas.preservacion import HoldFijarRequest, HoldLevantarRequest
from tests.storage.conftest import TENANT_SLUG

_EXP = "EXP-1"
_ACTOR = str(uuid.uuid4())


@pytest.fixture(autouse=True)
def _preservation_enabled(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(config_module.storage, "preservation_enabled", True)


async def _fijar(*, actor_id: str | None = _ACTOR, **overrides: str) -> dict:
    cuerpo = {**_CUERPO_FIJAR, **overrides}
    return await storage_api.set_legal_hold(tenant_slug=TENANT_SLUG, actor_id=actor_id, **cuerpo)


async def _levantar(hold_id: uuid.UUID, motivo: str, *, actor_id: str | None = _ACTOR) -> dict:
    return await storage_api.lift_legal_hold(
        tenant_slug=TENANT_SLUG, actor_id=actor_id, hold_id=hold_id, **_cuerpo_levantar(motivo)
    )


def _hold(
    motivo: str = "judicial",
    *,
    expediente_id: str = _EXP,
    levantado: bool = False,
    hold_id: uuid.UUID | None = None,
) -> dict:
    ahora = datetime.now(tz=UTC)
    return {
        "id": hold_id or uuid.uuid4(),
        "expediente_id": expediente_id,
        "motivo_tipo": motivo,
        "fundamento": "Orden del juzgado 12 por proceso en curso",
        "acta_ref": "ACTA-2026-044",
        "fijado_por": None if motivo == "valoracion_pendiente" else uuid.uuid4(),
        "fijado_at": ahora,
        "levantado_por": None,
        "levantado_at": ahora if levantado else None,
        "levantado_fundamento": "x" * 12 if levantado else None,
        "levantado_acta_ref": "ACTA-L" if levantado else None,
    }


class _Tx:
    def __init__(self, db: _Db) -> None:
        self._db = db

    async def __aenter__(self) -> None:
        self._db.eventos.append("tx_enter")

    async def __aexit__(self, *exc: object) -> bool:
        self._db.eventos.append("tx_exit")
        return False


class _Db:
    """Doble en memoria del registro de holds, despachando por la forma del SQL. Registra el
    ORDEN de lo que importa (lock, registro, asientos, sincronización de sellos)."""

    def __init__(self, holds: list[dict] | None = None, *, sellos_cambiados: int = 0) -> None:
        self.holds = {h["id"]: dict(h) for h in (holds or [])}
        self.eventos: list[str] = []
        self.acciones: list[str] = []
        self.locks: list[tuple[str, int]] = []
        self.sync = AsyncMock(side_effect=self._sync)
        self._sellos_cambiados = sellos_cambiados

    def instalar(self, conn: AsyncMock) -> _Db:
        conn.transaction = lambda: _Tx(self)
        conn.execute.side_effect = self.execute
        conn.fetch.side_effect = self.fetch
        conn.fetchrow.side_effect = self.fetchrow
        conn.fetchval.return_value = None
        return self

    async def _sync(self, expediente_id: str, *, actor: str | None) -> int:
        self.eventos.append("sync")
        return self._sellos_cambiados

    async def execute(self, sql: str, *args: object) -> None:
        if "INSERT INTO public.audit_log" in sql:
            self.eventos.append("audit")
            self.acciones.append(str(args[4]))
        elif "pg_advisory_lock(" in sql:
            self.eventos.append("lock")
            self.locks.append(("lock", int(args[0])))
        elif "pg_advisory_unlock(" in sql:
            self.eventos.append("unlock")
            self.locks.append(("unlock", int(args[0])))
        return None

    def _activos(self, exp: str) -> list[dict]:
        return [h for h in self.holds.values() if h["expediente_id"] == exp and h["levantado_at"] is None]

    async def fetch(self, sql: str, *args: object) -> list[dict]:
        if "id <> $2" in sql:
            return [h for h in self._activos(str(args[0])) if h["id"] != args[1]]
        if "FROM preservacion_legal_hold" in sql and "ORDER BY" in sql:
            return [h for h in self.holds.values() if h["expediente_id"] == args[0]]
        raise AssertionError(f"fetch no previsto: {sql[:90]}")

    async def fetchrow(self, sql: str, *args: object) -> dict | None:
        if "INSERT INTO preservacion_legal_hold" in sql:
            h = _hold(str(args[1]), expediente_id=str(args[0]))
            h["fundamento"], h["acta_ref"], h["fijado_por"] = args[2], args[3], args[4]
            self.holds[h["id"]] = h
            self.eventos.append("insert_hold")
            return h
        if "UPDATE preservacion_legal_hold" in sql:
            h = self.holds[args[0]]
            if h["levantado_at"] is not None:
                return None
            h["levantado_at"] = datetime.now(tz=UTC)
            h["levantado_por"] = args[1]
            self.eventos.append("levantar_hold")
            return h
        if "motivo_tipo = 'valoracion_pendiente'" in sql and "FROM preservacion_legal_hold" in sql:
            return next(
                (h for h in self._activos(str(args[0])) if h["motivo_tipo"] == "valoracion_pendiente"),
                None,
            )
        if "FROM preservacion_legal_hold WHERE id = $1" in sql:
            return self.holds.get(args[0])
        raise AssertionError(f"fetchrow no previsto: {sql[:90]}")

    def parche(self):
        return patch("storage.services.seal_service.SealService.sync_legal_hold", new=self.sync)


_CUERPO_FIJAR = {
    "expediente_id": _EXP,
    "motivo_tipo": "judicial",
    "fundamento": "Orden del juzgado 12 por proceso en curso",
    "acta_ref": "ACTA-2026-044",
}


def _cuerpo_levantar(motivo: str) -> dict:
    return {
        "motivo_tipo_esperado": motivo,
        "fundamento": "Se levanta por orden del juzgado 12",
        "acta_ref": "ACTA-L-1",
    }


# ── fijar ─────────────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_fijar_hold_sobre_expediente_sin_sellos_lo_crea(client_with_conn) -> None:
    """H2: un expediente sin sellos todavía se puede congelar (los sellos que nazcan después
    heredan el hold), y deja asiento aunque no haya sello que alcanzar.

    Mutación: exigir sellos antes de fijar -> lanza y este test cae."""
    _client, conn, _minio = client_with_conn
    db = _Db(sellos_cambiados=0).instalar(conn)

    with db.parche():
        cuerpo = await _fijar()

    assert cuerpo["creado"] is True and cuerpo["objetos_afectados"] == 0
    assert db.acciones == ["preservacion.legal_hold_fijado"]
    assert len(db._activos(_EXP)) == 1


@pytest.mark.asyncio
async def test_fijar_hold_registra_y_luego_lo_lleva_a_los_sellos_bajo_el_lock(client_with_conn) -> None:
    """Orden: lock exclusivo -> registro + asiento (una tx) -> `sync_legal_hold` -> unlock.
    `objetos_afectados` es lo que cambió la sincronización.

    Mutación: sincronizar antes de registrar -> `sync_legal_hold` relee un registro sin el
    hold nuevo; el índice de 'sync' ya no sigue al de 'tx_exit' y este test cae."""
    _client, conn, _minio = client_with_conn
    db = _Db(sellos_cambiados=3).instalar(conn)

    with db.parche():
        cuerpo = await _fijar()

    assert cuerpo["objetos_afectados"] == 3
    ev = db.eventos
    assert ev.index("lock") < ev.index("tx_enter") < ev.index("insert_hold") < ev.index("audit")
    assert ev.index("audit") < ev.index("tx_exit") < ev.index("sync") < ev.index("unlock")
    db.sync.assert_awaited_once()
    assert db.sync.await_args.args == (_EXP,) and db.sync.await_args.kwargs["actor"] == _ACTOR
    clave = hold_lock_key(TENANT_SLUG, _EXP)
    assert db.locks == [("lock", clave), ("unlock", clave)]


@pytest.mark.asyncio
async def test_si_la_sincronizacion_falla_el_hold_queda_declarado(client_with_conn) -> None:
    """Best-effort: un fallo al llevar el hold a los sellos no deshace el acto (el gate de
    disposición ya bloquea por el registro y `seal-pending` repara la diferencia), y el lock
    se suelta igual.

    Mutación: dejar subir la excepción de `sync_legal_hold` -> 503 y este test cae."""
    _client, conn, _minio = client_with_conn
    db = _Db().instalar(conn)
    db.sync.side_effect = RuntimeError("nube caída")

    with db.parche():
        cuerpo = await _fijar()

    assert cuerpo["creado"] is True and cuerpo["objetos_afectados"] == 0
    assert len(db._activos(_EXP)) == 1
    assert db.acciones == ["preservacion.legal_hold_fijado"]
    assert db.eventos[-1] == "unlock"


@pytest.mark.asyncio
async def test_fijar_hold_registra_a_la_persona_que_lo_fija(client_with_conn) -> None:
    """`fijado_por` sale del `actor_id` que pasa archive, no de una cabecera."""
    _client, conn, _minio = client_with_conn
    db = _Db().instalar(conn)

    with db.parche():
        cuerpo = await _fijar(actor_id=_ACTOR)

    assert db.holds[uuid.UUID(cuerpo["hold_id"])]["fijado_por"] == uuid.UUID(_ACTOR)


@pytest.mark.asyncio
async def test_fijar_hold_judicial_sin_actor_identificado_es_actor_requerido(
    client_with_conn,
) -> None:
    """Un hold que no es de sistema necesita persona detrás (CHECK `ck_plh_fijado_por`).
    Mutación: quitar `HoldActorRequeridoError` -> fallo genérico (503) por violación del CHECK."""
    _client, conn, _minio = client_with_conn
    db = _Db().instalar(conn)

    with db.parche(), pytest.raises(StorageLegalHoldError) as exc:
        await _fijar(actor_id=None)

    assert exc.value.status == 422 and exc.value.code == "actor_requerido"
    assert db.eventos == [] and not db.sync.await_count


@pytest.mark.asyncio
async def test_fijar_valoracion_pendiente_es_idempotente_y_sin_actor(client_with_conn) -> None:
    """El hold de SISTEMA nace sin persona; repetirlo no crea otro (`creado=false`) ni vuelve a
    sincronizar. Mutación: quitar la consulta `valoracion_activa` -> doble alta y rebota
    `ux_plh_valoracion_activa`."""
    _client, conn, _minio = client_with_conn
    db = _Db().instalar(conn)
    cuerpo = {"motivo_tipo": "valoracion_pendiente", "acta_ref": "TVD S-1 v2"}

    with db.parche():
        primero = await _fijar(actor_id=None, **cuerpo)
        segundo = await _fijar(actor_id=None, **cuerpo)

    assert primero["creado"] is True and segundo["creado"] is False
    assert primero["hold_id"] == segundo["hold_id"] and segundo["objetos_afectados"] == 0
    assert len(db._activos(_EXP)) == 1
    assert db.holds[uuid.UUID(primero["hold_id"])]["fijado_por"] is None
    assert db.sync.await_count == 1
    assert db.locks[-1][0] == "unlock", "el atajo idempotente también suelta el lock"


@pytest.mark.asyncio
async def test_fijar_con_un_motivo_fuera_del_catalogo_es_422(client_with_conn) -> None:
    _client, conn, _ = client_with_conn
    db = _Db().instalar(conn)
    with db.parche(), pytest.raises(StorageLegalHoldError) as exc:
        await _fijar(motivo_tipo="capricho")
    assert exc.value.status == 422


@pytest.mark.asyncio
async def test_hold_con_preservacion_desactivada_es_503(client_with_conn, monkeypatch) -> None:
    monkeypatch.setattr(config_module.storage, "preservation_enabled", False)
    _client, conn, _ = client_with_conn
    db = _Db([_hold("judicial")]).instalar(conn)
    with db.parche(), pytest.raises(StorageLegalHoldError) as fijar:
        await _fijar()
    with db.parche(), pytest.raises(StorageLegalHoldError) as levantar:
        await _levantar(next(iter(db.holds)), "judicial")
    assert fijar.value.status == 503 and fijar.value.code == "preservation_disabled"
    assert levantar.value.status == 503 and levantar.value.code == "preservation_disabled"
    assert db.eventos == []


# ── levantar ──────────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_levantar_valoracion_con_un_hold_judicial_vivo_cuenta_el_restante(
    client_with_conn,
) -> None:
    """H1: levantar la valoración no levanta el judicial, y la respuesta dice que queda uno.
    Que los sellos sigan con hold lo decide `sync_legal_hold` releyendo el registro (lo prueba
    `test_legal_hold_real_sql.py` contra Postgres real).

    Mutación: contar los activos sin excluir el que se levanta -> `holds_restantes == 2`."""
    _client, conn, _minio = client_with_conn
    judicial = _hold("judicial")
    valoracion = _hold("valoracion_pendiente")
    db = _Db([judicial, valoracion], sellos_cambiados=0).instalar(conn)

    with db.parche():
        res = await _levantar(valoracion["id"], "valoracion_pendiente")

    assert res == {
        "hold_id": str(valoracion["id"]),
        "objetos_liberados_s3": 0,
        "holds_restantes": 1,
    }
    assert db.holds[judicial["id"]]["levantado_at"] is None
    assert db.holds[valoracion["id"]]["levantado_at"] is not None


@pytest.mark.asyncio
async def test_levantar_el_ultimo_hold_registra_y_luego_sincroniza_los_sellos(
    client_with_conn,
) -> None:
    """Orden al LEVANTAR: lock -> registro + asiento (una tx) -> `sync_legal_hold` -> unlock.
    `objetos_liberados_s3` es lo que cambió la sincronización. Mutación: sincronizar antes de
    levantar en el registro -> los sellos seguirían con hold (el registro aún lo tiene activo)."""
    _client, conn, _minio = client_with_conn
    judicial = _hold("judicial")
    db = _Db([judicial], sellos_cambiados=2).instalar(conn)

    with db.parche():
        res = await _levantar(judicial["id"], "judicial")

    assert res["objetos_liberados_s3"] == 2 and res["holds_restantes"] == 0
    ev = db.eventos
    assert ev.index("lock") < ev.index("levantar_hold") < ev.index("audit") < ev.index("tx_exit")
    assert ev.index("tx_exit") < ev.index("sync") < ev.index("unlock")
    assert db.acciones == ["preservacion.legal_hold_levantado"]
    assert db.holds[judicial["id"]]["levantado_por"] == uuid.UUID(_ACTOR)


@pytest.mark.asyncio
async def test_levantar_confirmando_otro_motivo_es_409_y_no_toca_nada(client_with_conn) -> None:
    """Un acto no puede levantar el hold de otro. Mutación: quitar la comparación de
    `motivo_tipo` -> el hold judicial queda levantado por un acto de valoración."""
    _client, conn, _minio = client_with_conn
    judicial = _hold("judicial")
    db = _Db([judicial]).instalar(conn)

    with db.parche(), pytest.raises(StorageLegalHoldError) as exc:
        await _levantar(judicial["id"], "valoracion_pendiente")

    assert exc.value.status == 409 and exc.value.code == "motivo_no_coincide"
    assert db.holds[judicial["id"]]["levantado_at"] is None
    assert db.acciones == [] and not db.sync.await_count
    assert db.eventos[-1] == "unlock"


@pytest.mark.asyncio
async def test_levantar_un_hold_ya_levantado_es_409_y_uno_inexistente_404(client_with_conn) -> None:
    _client, conn, _minio = client_with_conn
    viejo = _hold("judicial", levantado=True)
    db = _Db([viejo]).instalar(conn)

    with db.parche():
        with pytest.raises(StorageLegalHoldError) as ya:
            await _levantar(viejo["id"], "judicial")
        with pytest.raises(StorageLegalHoldError) as no:
            await _levantar(uuid.uuid4(), "judicial")

    assert ya.value.status == 409 and ya.value.code == "hold_ya_levantado"
    assert no.value.status == 404 and no.value.code == "hold_not_found"
    assert not db.sync.await_count


@pytest.mark.asyncio
async def test_levantar_relee_el_hold_bajo_el_lock(client_with_conn) -> None:
    """El estado que cuenta es el de DESPUÉS de esperar el lock: si otro acto lo levantó
    mientras tanto, es 409 y no un segundo levantamiento.

    Mutación: decidir con la lectura previa al lock -> intenta levantar y el doble lo vería."""
    _client, conn, _minio = client_with_conn
    judicial = _hold("judicial")
    db = _Db([judicial]).instalar(conn)
    original = db.execute

    async def _execute(sql: str, *args: object) -> None:
        await original(sql, *args)
        if "pg_advisory_lock(" in sql:  # otro acto lo levantó mientras se esperaba el lock
            db.holds[judicial["id"]]["levantado_at"] = datetime.now(tz=UTC)

    conn.execute.side_effect = _execute

    with db.parche(), pytest.raises(StorageLegalHoldError) as exc:
        await _levantar(judicial["id"], "judicial")

    assert exc.value.code == "hold_ya_levantado"
    assert "levantar_hold" not in db.eventos and db.acciones == []


@pytest.mark.asyncio
async def test_listar_devuelve_activos_y_levantados(client_with_conn) -> None:
    _client, conn, _ = client_with_conn
    a, b = _hold("judicial"), _hold("fiscal", levantado=True)
    _Db([a, b]).instalar(conn)

    holds = await storage_api.list_legal_holds(tenant_slug=TENANT_SLUG, expediente_id=_EXP)

    assert {h["motivo_tipo"] for h in holds} == {"judicial", "fiscal"}
    assert sum(1 for h in holds if h["levantado_at"] is not None) == 1


def test_la_clave_del_lock_es_estable_y_distingue_tenant_y_expediente() -> None:
    """SHA-256 y no `hash()`: la misma clave en todos los procesos, en rango bigint."""
    clave = hold_lock_key(TENANT_SLUG, _EXP)
    assert clave == hold_lock_key(TENANT_SLUG, _EXP)
    assert -(2**63) <= clave < 2**63
    assert clave != hold_lock_key(TENANT_SLUG, "EXP-2")
    assert clave != hold_lock_key("otro", _EXP)


def test_levantar_ddhh_exige_el_acto_de_la_autoridad_explicado() -> None:
    """`ddhh_memoria_historica` (conservación permanente, Acuerdo 001/2024 art. 9.1.2.2)
    es un motivo válido y su levantamiento exige un fundamento de al menos 50 caracteres
    (defensa en profundidad del mismo criterio que archive-service)."""
    HoldFijarRequest(
        expediente_id=_EXP, motivo_tipo="ddhh_memoria_historica",
        fundamento="Orden de preservación de archivos de DDHH", acta_ref="A-1",
    )
    with pytest.raises(ValidationError):
        HoldLevantarRequest(motivo_tipo_esperado="ddhh_memoria_historica", fundamento="x" * 20, acta_ref="A")
    HoldLevantarRequest(motivo_tipo_esperado="ddhh_memoria_historica", fundamento="x" * 50, acta_ref="A")
    HoldLevantarRequest(motivo_tipo_esperado="judicial", fundamento="x" * 10, acta_ref="A")
