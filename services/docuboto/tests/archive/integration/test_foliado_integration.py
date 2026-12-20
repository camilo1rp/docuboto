# OrpycaMCP — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
# Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
# Contacto: aurigadl@gmail.com
#
# Software libre: este archivo se distribuye bajo la Licencia Pública General
# Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
# conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
# SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.

"""ADR-055 §3 against real Postgres: foliation is an act that writes ranges."""

from __future__ import annotations

import pytest
from fastapi import HTTPException

from archive.schemas.archive import ExpedienteCreate, RadicadoLink
from archive.services.archive_service import ArchiveService
from tests.archive.conftest import datos_radicado

pytestmark = pytest.mark.integration


async def _open_with_links(archive: ArchiveService, pages: list[int | None]):
    exp = await archive.create_expediente(
        ExpedienteCreate(name="itest foliado"),
        opened_by=None,
    )
    linked = []
    for folios in pages:
        payload = datos_radicado()
        if folios is not None:
            payload["folios"] = folios
        linked.append(await archive.link_radicado(exp.id, RadicadoLink(**payload), user_id=None))
    return exp, linked


@pytest.mark.asyncio
async def test_get_foliado_without_act_is_409(tenant_ctx) -> None:
    slug, conn = tenant_ctx
    archive = ArchiveService(conn, slug)
    exp, _ = await _open_with_links(archive, [2])

    with pytest.raises(HTTPException) as exc:
        await archive.get_foliado(exp.id)
    assert exc.value.status_code == 409
    assert exc.value.detail["error"] == "expediente_sin_foliar"


@pytest.mark.asyncio
async def test_post_foliado_writes_ranges_from_page_counts(tenant_ctx) -> None:
    slug, conn = tenant_ctx
    archive = ArchiveService(conn, slug)
    exp, linked = await _open_with_links(archive, [2, None])

    written = await archive.foliate_expediente(exp.id, user_id=None)
    assert written.total_folios == 3
    assert written.items[0].folio_from == 1
    assert written.items[0].folio_to == 2
    assert written.items[1].folio_from == 3
    assert written.items[1].folio_to == 3
    assert written.foliated_at is not None

    read = await archive.get_foliado(exp.id)
    assert read.total_folios == 3
    row = await conn.fetchrow(
        """
        SELECT folio_from, folio_to FROM expediente_radicados
         WHERE expediente_id = $1 AND radicado_id = $2
        """,
        exp.id,
        linked[0].radicado_id,
    )
    assert row["folio_from"] == 1
    assert row["folio_to"] == 2


@pytest.mark.asyncio
async def test_new_link_after_foliation_requires_foliate_again(tenant_ctx) -> None:
    slug, conn = tenant_ctx
    archive = ArchiveService(conn, slug)
    exp, _ = await _open_with_links(archive, [1])
    await archive.foliate_expediente(exp.id, user_id=None)

    extra = datos_radicado()
    extra["folios"] = 2
    await archive.link_radicado(exp.id, RadicadoLink(**extra), user_id=None)

    with pytest.raises(HTTPException) as exc:
        await archive.get_foliado(exp.id)
    assert exc.value.detail["error"] == "expediente_sin_foliar"

    written = await archive.foliate_expediente(exp.id, user_id=None)
    assert written.total_folios == 3
    assert written.items[1].folio_from == 2
    assert written.items[1].folio_to == 3


@pytest.mark.asyncio
async def test_refoliate_rewrites_complete_sequence(tenant_ctx) -> None:
    slug, conn = tenant_ctx
    archive = ArchiveService(conn, slug)
    exp, linked = await _open_with_links(archive, [1])
    await archive.foliate_expediente(exp.id, user_id=None)

    with pytest.raises(HTTPException) as already:
        await archive.foliate_expediente(exp.id, user_id=None, refoliate=False)
    assert already.value.detail["error"] == "expediente_ya_foliado"

    await conn.execute(
        """
        UPDATE expediente_radicados SET folios = 4
         WHERE expediente_id = $1 AND radicado_id = $2
        """,
        exp.id,
        linked[0].radicado_id,
    )
    rewritten = await archive.foliate_expediente(exp.id, user_id=None, refoliate=True)
    assert rewritten.total_folios == 4
    assert rewritten.items[0].folio_to == 4
