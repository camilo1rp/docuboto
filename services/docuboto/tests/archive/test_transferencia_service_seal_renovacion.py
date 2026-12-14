# OrpycaMCP — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
# Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
# Contacto: aurigadl@gmail.com
#
# Software libre: este archivo se distribuye bajo la Licencia Pública General
# Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
# conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
# SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.

"""ADR-050 (A3): la retención de los sellos de la CADENA de firma inobtenible de un rol.

Cada constancia de firma inobtenible y cada revocación piden su sello `transfer_exception`
(XML sellado + firma personal de quien actúa + sobre). La retención se ancla al ÚLTIMO acto
de la cadena del rol (`_ancla_cadena`), y al pedir un eslabón nuevo los ya pedidos se extienden
a su retención (`_alinear_cadena` -> `storage_api.renew_seal`): ningún eslabón vence antes que
los que lo siguen.

La renovación de conservación total ya no es por artefacto: `run_once_seal_renovacion` renueva
cualquier sello con `expediente_id` de una serie CT (pure-unit en
`test_indice_reconciliation_seal.py`, SQL real en
`tests/archive/integration/test_seal_renovacion_ct_filter.py`).
"""

from __future__ import annotations

import json
import uuid
from datetime import UTC, date, datetime
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from archive.services.transferencia_service import TransferenciaService
from storage import api as storage_api
from tests.archive.conftest import USER_ID

TENANT = "demo"
ACTA = uuid.UUID("11111111-1111-4111-8111-111111111111")
PERSONAL = uuid.UUID("22222222-2222-4222-8222-222222222222")
SOBRE = uuid.UUID("33333333-3333-4333-8333-333333333333")


def _conn() -> AsyncMock:
    conn = AsyncMock()
    conn.execute.return_value = "UPDATE 1"
    conn.fetch.return_value = []
    conn.fetchrow.return_value = None
    conn.fetchval.return_value = None
    conn.transaction = MagicMock(return_value=AsyncMock())
    return conn


def _fila(acto: str = "excepcion", **kw) -> dict:
    acto_id = uuid.uuid4()
    owner_id = str(acto_id) if acto == "excepcion" else f"revocacion:{acto_id}"
    base = {
        "event": "transfer_exception",
        "owner_type": "acto",
        "owner_id": owner_id,
        "transferencia_id": uuid.uuid4(),
        "firma_personal_id": None,
        "excepcion_id": acto_id if acto == "excepcion" else None,
        "revocacion_id": acto_id if acto == "revocacion" else None,
        "seal_requested_at": None,
        "seal_id": None,
        "seal_request_intentos": 0,
        "expediente_id": uuid.uuid4(),
        "actuada_en": datetime(2026, 5, 1, tzinfo=UTC),
        "rol": "entrega",
    }
    base.update(kw)
    return base


def _preparar(
    conn: AsyncMock,
    fila: dict,
    *,
    ultimo_acto: datetime | None = None,
    acta_firmada: datetime | None = datetime(2026, 4, 1, tzinfo=UTC),
    cadena: list[dict] | None = None,
) -> None:
    """get_seal_request -> la petición; seal_request_files -> los tres archivos del acto;
    `_ancla_cadena` -> último acto del rol (fetchval) y el acta firmada (fetchrow);
    `_alinear_cadena` -> los sellos ya pedidos de la cadena (fetch)."""
    conn.fetchrow.side_effect = [
        fila,
        {"firmado_file_id": ACTA, "firmado_personal_file_id": PERSONAL, "sobre_file_id": SOBRE},
        {"firmado_at": acta_firmada} if acta_firmada is not None else None,
    ]

    async def _fetchval(sql, *args):
        return ultimo_acto if "GREATEST(MAX(e.declarada_en)" in sql else None

    conn.fetchval.side_effect = _fetchval
    conn.fetch.return_value = cadena or []


def _svc(conn: AsyncMock, retention=(30, date(2026, 6, 1))) -> TransferenciaService:
    svc = TransferenciaService(conn, TENANT)
    svc._resolve_seal_retention_acta = AsyncMock(return_value=retention)  # type: ignore[method-assign]
    return svc


def _outcome(seal_id: uuid.UUID | None = None) -> storage_api.SealRequestOutcome:
    return storage_api.SealRequestOutcome(seal_id=seal_id or uuid.uuid4(), status="pending", created=True)


async def _pedir(svc: TransferenciaService, fila: dict):
    return await svc.sellar_acto_transferencia(
        fila["event"], fila["owner_type"], fila["owner_id"], actor_id=str(USER_ID), origen="close"
    )


# --- el dueño del sello de cada acto ------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("acto", "prefijo"), [("excepcion", ""), ("revocacion", "revocacion:")]
)
async def test_sellar_acto_nombra_al_dueno_del_acto(acto: str, prefijo: str) -> None:
    svc = TransferenciaService(_conn(), TENANT)
    acto_id = uuid.uuid4()
    with patch.object(
        TransferenciaService, "sellar_acto_transferencia", AsyncMock(return_value="pedido")
    ) as generico:
        resultado = await svc.sellar_acto(acto, acto_id, actor_id="x", origen="reconciliation")

    assert resultado == "pedido"
    assert generico.await_args.args == ("transfer_exception", "acto", f"{prefijo}{acto_id}")
    assert generico.await_args.kwargs == {"actor_id": "x", "origen": "reconciliation"}


@pytest.mark.asyncio
@pytest.mark.parametrize(("acto", "nombre"), [("excepcion", "constancia"), ("revocacion", "revocacion")])
async def test_el_sello_del_acto_lleva_constancia_firma_personal_y_sobre(acto: str, nombre: str) -> None:
    conn = _conn()
    fila = _fila(acto)
    _preparar(conn, fila)
    svc = _svc(conn)

    with patch("storage.api.seal", new=AsyncMock(return_value=_outcome())) as seal:
        assert await _pedir(svc, fila) == "pedido"

    kw = seal.await_args.kwargs
    assert kw["event"] == "transfer_exception"
    assert kw["owner_type"] == "acto" and kw["owner_id"] == fila["owner_id"]
    assert kw["expediente_id"] == str(fila["expediente_id"])
    assert kw["artifacts"] == [
        storage_api.SealArtifactInput(ACTA, "acta", f"{nombre}.xml"),
        storage_api.SealArtifactInput(PERSONAL, "signature", f"{nombre}-firma-personal.xml"),
        storage_api.SealArtifactInput(SOBRE, "envelope", f"{nombre}-sobre.xml"),
    ]
    payload = json.loads(
        next(
            c.args[8] for c in conn.execute.call_args_list
            if c.args and "INSERT INTO public.audit_log" in str(c.args[0])
        )
    )
    assert payload["objects"] == 3 and payload["event"] == "transfer_exception"


# --- el ancla común de la cadena ----------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("ultimo", "acta", "esperado"),
    [
        # una revocación posterior manda sobre la declaración propia
        (datetime(2026, 9, 1, tzinfo=UTC), datetime(2026, 4, 1, tzinfo=UTC), datetime(2026, 9, 1, tzinfo=UTC)),
        # el acta sellada después de la declaración manda
        (None, datetime(2026, 7, 1, tzinfo=UTC), datetime(2026, 7, 1, tzinfo=UTC)),
        # sin nada posterior, el propio acto
        (None, None, datetime(2026, 5, 1, tzinfo=UTC)),
    ],
    ids=["ultimo-acto", "acta-firmada", "propio"],
)
async def test_la_retencion_se_ancla_al_ultimo_acto_de_la_cadena(ultimo, acta, esperado) -> None:
    conn = _conn()
    fila = _fila(actuada_en=datetime(2026, 5, 1, tzinfo=UTC))
    _preparar(conn, fila, ultimo_acto=ultimo, acta_firmada=acta)
    svc = _svc(conn)

    with patch("storage.api.seal", new=AsyncMock(return_value=_outcome())):
        await _pedir(svc, fila)

    svc._resolve_seal_retention_acta.assert_awaited_once_with(  # type: ignore[attr-defined]
        fila["transferencia_id"], fila["expediente_id"], firmado_at=esperado
    )
    ancla = [c for c in conn.fetchval.await_args_list if "GREATEST(MAX(e.declarada_en)" in c.args[0]]
    assert len(ancla) == 1
    assert ancla[0].args[1:] == (fila["transferencia_id"], "entrega")


@pytest.mark.asyncio
async def test_la_firma_personal_no_usa_el_ancla_de_la_cadena() -> None:
    """`transfer_signature` no es eslabón de la cadena: su base es su propia firma y no
    alinea a nadie."""
    conn = _conn()
    tid = uuid.uuid4()
    fila = _fila(
        event="transfer_signature",
        owner_type="transferencia",
        owner_id=f"{tid}:entrega",
        transferencia_id=tid,
        firma_personal_id=uuid.uuid4(),
        excepcion_id=None,
    )
    conn.fetchrow.side_effect = [fila, {"rol": "entrega", "firmado_file_id": ACTA}]
    svc = _svc(conn)

    with (
        patch("storage.api.seal", new=AsyncMock(return_value=_outcome())),
        patch("storage.api.renew_seal", new=AsyncMock()) as renew,
    ):
        assert await _pedir(svc, fila) == "pedido"

    svc._resolve_seal_retention_acta.assert_awaited_once_with(  # type: ignore[attr-defined]
        tid, fila["expediente_id"], firmado_at=fila["actuada_en"]
    )
    assert not [
        c for c in conn.fetchval.await_args_list if "GREATEST(MAX(e.declarada_en)" in c.args[0]
    ]
    conn.fetch.assert_not_awaited()
    renew.assert_not_awaited()


# --- la alineación de los eslabones ya sellados -------------------------------------------


@pytest.mark.asyncio
async def test_pedir_un_eslabon_extiende_los_anteriores_a_su_retencion() -> None:
    conn = _conn()
    fila = _fila("revocacion")
    anterior_1, anterior_2 = uuid.uuid4(), uuid.uuid4()
    cadena = [
        {"owner_id": str(uuid.uuid4()), "seal_id": anterior_1},
        {"owner_id": fila["owner_id"], "seal_id": uuid.uuid4()},  # el propio: se excluye
        {"owner_id": f"revocacion:{uuid.uuid4()}", "seal_id": anterior_2},
    ]
    _preparar(conn, fila, cadena=cadena)
    svc = _svc(conn, retention=(30, date(2026, 6, 1)))

    with (
        patch("storage.api.seal", new=AsyncMock(return_value=_outcome())),
        patch("storage.api.renew_seal", new=AsyncMock(return_value=None)) as renew,
    ):
        assert await _pedir(svc, fila) == "pedido"

    assert [c.kwargs for c in renew.await_args_list] == [
        {"tenant_slug": TENANT, "seal_id": anterior_1, "retencion_anios": 30, "fecha_inicio": date(2026, 6, 1)},
        {"tenant_slug": TENANT, "seal_id": anterior_2, "retencion_anios": 30, "fecha_inicio": date(2026, 6, 1)},
    ]
    sql, *params = conn.fetch.await_args.args
    assert "r.event = 'transfer_exception'" in sql and "r.seal_id IS NOT NULL" in sql
    assert params == [fila["transferencia_id"], "entrega"]


@pytest.mark.asyncio
async def test_carrera_perdida_no_alinea_la_cadena() -> None:
    """Si otra llamada ya anotó el sello (affected=0), la alineación ya la hizo esa llamada."""
    conn = _conn()
    conn.execute.return_value = "UPDATE 0"
    fila = _fila()
    _preparar(conn, fila, cadena=[{"owner_id": "otro", "seal_id": uuid.uuid4()}])
    svc = _svc(conn)

    with (
        patch("storage.api.seal", new=AsyncMock(return_value=_outcome())),
        patch("storage.api.renew_seal", new=AsyncMock()) as renew,
    ):
        assert await _pedir(svc, fila) == "omitido"

    renew.assert_not_awaited()


@pytest.mark.asyncio
async def test_peticion_rechazada_no_alinea_la_cadena() -> None:
    conn = _conn()
    fila = _fila()
    _preparar(conn, fila, cadena=[{"owner_id": "otro", "seal_id": uuid.uuid4()}])
    svc = _svc(conn)

    with (
        patch("storage.api.seal", new=AsyncMock(side_effect=storage_api.SealInvalidError("x"))),
        patch("storage.api.renew_seal", new=AsyncMock()) as renew,
    ):
        assert await _pedir(svc, fila) == "pendiente"

    renew.assert_not_awaited()


@pytest.mark.asyncio
async def test_si_la_alineacion_falla_la_peticion_sigue_hecha() -> None:
    """Best-effort: la petición ya es un hecho (marcada y asentada); la renovación CT es la
    red de seguridad de la retención."""
    conn = _conn()
    fila = _fila()
    _preparar(conn, fila, cadena=[{"owner_id": "otro", "seal_id": uuid.uuid4()}])
    svc = _svc(conn)

    with (
        patch("storage.api.seal", new=AsyncMock(return_value=_outcome())),
        patch("storage.api.renew_seal", new=AsyncMock(side_effect=RuntimeError("storage"))),
    ):
        assert await _pedir(svc, fila) == "pedido"

    marca = [c for c in conn.execute.call_args_list if c.args and "seal_requested_at = now()" in str(c.args[0])]
    assert len(marca) == 1


@pytest.mark.asyncio
async def test_sin_retencion_resoluble_no_pide_ni_alinea() -> None:
    conn = _conn()
    fila = _fila()
    _preparar(conn, fila, cadena=[{"owner_id": "otro", "seal_id": uuid.uuid4()}])
    svc = _svc(conn, retention=None)

    with (
        patch("storage.api.seal", new=AsyncMock()) as seal,
        patch("storage.api.renew_seal", new=AsyncMock()) as renew,
    ):
        assert await _pedir(svc, fila) == "pendiente"

    seal.assert_not_awaited()
    renew.assert_not_awaited()
    bump = [
        c for c in conn.execute.call_args_list
        if c.args and "seal_request_intentos = seal_request_intentos + 1" in str(c.args[0])
    ]
    assert bump[0].args[1:4] == ("transfer_exception", "acto", fila["owner_id"])
    assert bump[0].args[5] == "trd_sin_retencion"
