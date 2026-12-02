# OrpycaMCP — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
# Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
# Contacto: aurigadl@gmail.com
#
# Software libre: este archivo se distribuye bajo la Licencia Pública General
# Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
# conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
# SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.

"""Delta de remediación (Postgres REAL): no-read-up de
`GET /expedientes/indices/pendientes-renovacion`
(`IndexService.list_pendientes_renovacion` ->
`TransferenciaRepository.list_worm_renovacion_visibilidad`, E10 debt). Desde ADR-050
el endpoint lista solo lo que sigue bajo WORM (actas y sus firmas): el índice se sella
con el cierre.

El invariante CRÍTICO de este endpoint (riesgo de oráculo) es que el filtro
`e.nivel_seguridad <= $max_clearance` vive EN LA CONSULTA SQL del
repositorio -- un mock nunca ejecuta ese `WHERE`, así que aquí se siembra
contra un schema desechable real y se contrasta un llamante de clearance
bajo contra uno con clearance suficiente sobre el MISMO conjunto de datos.
Mismo criterio no-read-up que `list_expedientes`
(`tests/test_archive.py::test_list_expedientes_total_count_shares_clearance_filter_with_page`)
y que `GET .../acta` (`tests/integration/test_transferencia_acta.py`,
garantía 5) -- espejados aquí para el eje de renovación WORM.

Reutiliza los seed helpers de `test_worm_renovacion_ct_filter.py` (acta
protegida bajo WORM, con `disposition` parametrizable) y el helper RBAC
mínimo de `test_transferencia_acta.py` (`_grant_clearance`) -- mismo patrón
de reuso cross-file ya establecido en este directorio
(`test_transferencia_tenencia_fisica.py`, `test_transferencia_acta_immutable.py`).

El resto de la matriz de selección (CT estructural, ventana, agotado/backoff)
para el eje de RENOVACIÓN ya está cubierto por
`test_worm_renovacion_ct_filter.py` sobre `list_worm_renovacion_pending`
(consumido por el job); aquí se prueba la variante `..._visibilidad`
(consumida por ESTE endpoint), que difiere deliberadamente: SÍ incluye
agotados sin importar la fecha, y NO respeta el backoff del job (ver
docstring de `TransferenciaRepository.list_worm_renovacion_visibilidad`)."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import asyncpg
import pytest
from orpycamcp_common.database import tenant_schema
from orpycamcp_common.rbac import CLASIFICADA

from archive.services.index_service import IndexService

from .test_transferencia_acta import _grant_clearance
from .test_worm_renovacion_ct_filter import (
    _LEJOS_DE_VENCER,
    _PRONTO_A_VENCER,
    _mark_acta_protegido,
    _seed_acta_firmada,
)

_now = lambda: datetime.now(tz=UTC)  # noqa: E731


async def _set_nivel_seguridad(
    conn: asyncpg.Connection, slug: str, expediente_id: uuid.UUID, nivel: int
) -> None:
    """Bypasea el gate M3 (no-write-up al crear, ya cubierto aparte en
    `tests/test_archive.py`) -- aquí solo interesa el nivel FINAL del
    expediente para ejercitar el no-read-up de LECTURA de este endpoint."""
    schema = tenant_schema(slug)
    await conn.execute(
        f'UPDATE "{schema}".expedientes SET nivel_seguridad = $2 WHERE id = $1',
        expediente_id,
        nivel,
    )


async def _expediente_code(conn: asyncpg.Connection, slug: str, expediente_id: uuid.UUID) -> str:
    schema = tenant_schema(slug)
    return await conn.fetchval(
        f'SELECT code FROM "{schema}".expedientes WHERE id = $1', expediente_id
    )


# ---------------------------------------------------------------------------
# (A) No-read-up -- CRÍTICO: ni el expediente_id ni el expediente_code de un
# artefacto por encima del clearance del llamante deben aparecer.
# ---------------------------------------------------------------------------


async def _acta(conn, slug, name: str, *, retain_until, agotado: bool, disposition: str = "CT") -> uuid.UUID:
    transferencia_id, expediente_id = await _seed_acta_firmada(conn, slug, name, disposition=disposition)
    await _mark_acta_protegido(conn, slug, transferencia_id, retain_until=retain_until, agotado=agotado)
    return expediente_id


@pytest.mark.integration
async def test_no_read_up_acta_hides_classified_from_low_clearance_caller(
    tenant_ctx: tuple[str, asyncpg.Connection],
) -> None:
    slug, conn = tenant_ctx

    hidden_id = await _acta(conn, slug, "itest renovacion acta oculta", retain_until=_PRONTO_A_VENCER, agotado=True)
    await _set_nivel_seguridad(conn, slug, hidden_id, CLASIFICADA)
    hidden_code = await _expediente_code(conn, slug, hidden_id)
    visible_id = await _acta(conn, slug, "itest renovacion acta visible", retain_until=_PRONTO_A_VENCER, agotado=True)

    no_lector = uuid.uuid4()  # sin fila en auth_users -> resolve_caller_clearance = PUBLICA(1)
    items, total = await IndexService(conn, slug).list_pendientes_renovacion(
        page=1, size=20, user_id=no_lector
    )

    ids = {it.expediente_id for it in items}
    codes = {it.expediente_code for it in items}
    assert visible_id in ids
    assert hidden_id not in ids
    assert hidden_code not in codes
    assert total == 1  # X-Total-Count (post-filtro) NO cuenta el oculto
    assert next(it for it in items if it.expediente_id == visible_id).tipo == "acta_transferencia"


@pytest.mark.integration
async def test_no_read_up_acta_visible_with_sufficient_clearance(
    tenant_ctx: tuple[str, asyncpg.Connection],
) -> None:
    """La ÚNICA variable es el clearance real del llamante (provisionado vía RBAC) --
    confirma que la ocultación es por clearance, no por un bug que oculte todo."""
    slug, conn = tenant_ctx
    schema = tenant_schema(slug)
    classified_id = await _acta(
        conn, slug, "itest renovacion acta clasificada p-lector", retain_until=_PRONTO_A_VENCER, agotado=True
    )
    await _set_nivel_seguridad(conn, slug, classified_id, CLASIFICADA)
    lector_legitimo = uuid.uuid4()
    await _grant_clearance(conn, schema, lector_legitimo, CLASIFICADA)

    items, total = await IndexService(conn, slug).list_pendientes_renovacion(
        page=1, size=20, user_id=lector_legitimo
    )

    assert classified_id in {it.expediente_id for it in items}
    assert total == 1


@pytest.mark.integration
async def test_no_read_up_total_count_is_post_filter_not_raw(
    tenant_ctx: tuple[str, asyncpg.Connection],
) -> None:
    slug, conn = tenant_ctx
    for i in range(3):
        exp_id = await _acta(conn, slug, f"itest renovacion oculto {i}", retain_until=_PRONTO_A_VENCER, agotado=True)
        await _set_nivel_seguridad(conn, slug, exp_id, CLASIFICADA)
    for i in range(2):
        await _acta(conn, slug, f"itest renovacion visible {i}", retain_until=_PRONTO_A_VENCER, agotado=True)

    items, total = await IndexService(conn, slug).list_pendientes_renovacion(
        page=1, size=20, user_id=uuid.uuid4()
    )

    assert total == 2
    assert len(items) == 2


@pytest.mark.integration
async def test_no_read_up_visible_expediente_without_pending_renewal_is_silently_absent(
    tenant_ctx: tuple[str, asyncpg.Connection],
) -> None:
    """Un acta visible pero sana (lejos de vencer, no agotada) no aparece: la lista es de
    artefactos EN RIESGO, no un inventario."""
    slug, conn = tenant_ctx
    sano_id = await _acta(conn, slug, "itest renovacion sano", retain_until=_LEJOS_DE_VENCER, agotado=False)

    items, total = await IndexService(conn, slug).list_pendientes_renovacion(
        page=1, size=20, user_id=uuid.uuid4()
    )

    assert sano_id not in {it.expediente_id for it in items}
    assert total == 0


# ---------------------------------------------------------------------------
# (B) Criterio de selección de `..._visibilidad` -- SÍ incluye agotados sin
# importar la fecha; NUNCA series no CT.
# ---------------------------------------------------------------------------


@pytest.mark.integration
async def test_agotado_appears_even_far_from_expiry(
    tenant_ctx: tuple[str, asyncpg.Connection],
) -> None:
    slug, conn = tenant_ctx
    exp_id = await _acta(conn, slug, "itest agotado lejos", retain_until=_LEJOS_DE_VENCER, agotado=True)

    items, _total = await IndexService(conn, slug).list_pendientes_renovacion(
        page=1, size=20, user_id=uuid.uuid4()
    )

    (item,) = [it for it in items if it.expediente_id == exp_id]
    assert item.worm_renovacion_agotado is True


@pytest.mark.integration
async def test_non_ct_never_appears_even_when_agotado_and_pronto(
    tenant_ctx: tuple[str, asyncpg.Connection],
) -> None:
    slug, conn = tenant_ctx
    ct_id = await _acta(conn, slug, "itest CT agotado", retain_until=_PRONTO_A_VENCER, agotado=True)
    e_id = await _acta(
        conn, slug, "itest E agotado", retain_until=_PRONTO_A_VENCER, agotado=True, disposition="E"
    )

    items, _total = await IndexService(conn, slug).list_pendientes_renovacion(
        page=1, size=20, user_id=uuid.uuid4()
    )

    ids = {it.expediente_id for it in items}
    assert ct_id in ids
    assert e_id not in ids


@pytest.mark.integration
async def test_orders_agotado_first_then_soonest(
    tenant_ctx: tuple[str, asyncpg.Connection],
) -> None:
    slug, conn = tenant_ctx
    agotado_id = await _acta(conn, slug, "itest orden agotado", retain_until=_LEJOS_DE_VENCER, agotado=True)
    lejano_id = await _acta(conn, slug, "itest orden 20d", retain_until=_now() + timedelta(days=20), agotado=False)
    proximo_id = await _acta(conn, slug, "itest orden 5d", retain_until=_now() + timedelta(days=5), agotado=False)

    items, _total = await IndexService(conn, slug).list_pendientes_renovacion(
        page=1, size=20, user_id=uuid.uuid4()
    )

    assert [it.expediente_id for it in items] == [agotado_id, proximo_id, lejano_id]


# ---------------------------------------------------------------------------
# (C) Paginación en memoria: page/size + total post-filtro.
# ---------------------------------------------------------------------------


@pytest.mark.integration
async def test_pagination_respects_page_size_with_post_filter_total_count(
    tenant_ctx: tuple[str, asyncpg.Connection],
) -> None:
    slug, conn = tenant_ctx
    for i in range(5):
        await _acta(conn, slug, f"itest paginacion {i}", retain_until=_PRONTO_A_VENCER, agotado=True)

    svc = IndexService(conn, slug)
    page1, total1 = await svc.list_pendientes_renovacion(page=1, size=2, user_id=uuid.uuid4())
    page3, total3 = await svc.list_pendientes_renovacion(page=3, size=2, user_id=uuid.uuid4())

    assert total1 == total3 == 5
    assert len(page1) == 2
    assert len(page3) == 1
