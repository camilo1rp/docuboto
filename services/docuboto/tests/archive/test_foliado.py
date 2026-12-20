# OrpycaMCP — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
# Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
# Contacto: aurigadl@gmail.com
#
# Software libre: este archivo se distribuye bajo la Licencia Pública General
# Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
# conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
# SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.

"""ADR-055 §3: foliation is written, not inferred from list position."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

from archive.core.foliado import assign_folio_ranges, is_fully_foliated, page_count
from archive.models.archive import Expediente, ExpedienteRadicado

NOW = datetime.now(tz=UTC)


def _link(
    *,
    orden: int,
    folios: int | None = None,
    estado: str = "vinculado",
    folio_from: int | None = None,
    folio_to: int | None = None,
) -> ExpedienteRadicado:
    return ExpedienteRadicado(
        expediente_id=uuid.uuid4(),
        radicado_id=uuid.uuid4(),
        tracking_number=f"2026-E-{orden:03d}",
        added_at=NOW,
        folios=folios,
        orden_documental=orden,
        estado=estado,
        folio_from=folio_from,
        folio_to=folio_to,
    )


def test_page_count_treats_missing_or_zero_as_one() -> None:
    assert page_count(None) == 1
    assert page_count(0) == 1
    assert page_count(3) == 3


def test_assign_folio_ranges_uses_declared_page_counts() -> None:
    first = _link(orden=1, folios=2)
    second = _link(orden=2, folios=None)
    ranges = assign_folio_ranges([second, first])
    assert ranges == [
        (first.radicado_id, 1, 2),
        (second.radicado_id, 3, 3),
    ]


def test_assign_folio_ranges_skips_excluded_links() -> None:
    vigente = _link(orden=1, folios=2)
    excluido = _link(orden=2, folios=5, estado="excluido")
    ranges = assign_folio_ranges([vigente, excluido])
    assert ranges == [(vigente.radicado_id, 1, 2)]


def test_is_fully_foliated_requires_stamp_and_ranges() -> None:
    exp = Expediente(
        id=uuid.uuid4(),
        code="EXP-2026-0001",
        name="itest",
        description=None,
        trd_serie_id=None,
        status="open",
        opened_by=None,
        opened_at=NOW,
        closed_at=None,
        updated_at=NOW,
        radicados=[_link(orden=1, folio_from=1, folio_to=1)],
    )
    assert is_fully_foliated(exp) is False
    exp.foliated_at = NOW
    assert is_fully_foliated(exp) is True
    exp.radicados.append(_link(orden=2))
    assert is_fully_foliated(exp) is False
