# OrpycaMCP — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
# Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
# Contacto: aurigadl@gmail.com
#
# Software libre: este archivo se distribuye bajo la Licencia Pública General
# Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
# conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
# SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.

"""Written foliation of an expediente (ADR-055 §3).

The act assigns a consecutive page range to each vigente link. `folios` on the
link is the declared page count; a missing or zero count occupies one folio so
every document has a place in the sequence.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence

from archive.models.archive import Expediente, ExpedienteRadicado


def page_count(folios: int | None) -> int:
    if folios is None or folios < 1:
        return 1
    return folios


def assign_folio_ranges(
    radicados: Sequence[ExpedienteRadicado],
) -> list[tuple[uuid.UUID, int, int]]:
    vigentes = [r for r in radicados if r.estado == "vinculado"]
    vigentes.sort(
        key=lambda r: (
            r.orden_documental is None,
            r.orden_documental if r.orden_documental is not None else 0,
            r.added_at,
        )
    )
    cursor = 1
    assigned: list[tuple[uuid.UUID, int, int]] = []
    for radicado in vigentes:
        count = page_count(radicado.folios)
        assigned.append((radicado.radicado_id, cursor, cursor + count - 1))
        cursor += count
    return assigned


def is_fully_foliated(expediente: Expediente) -> bool:
    if expediente.foliated_at is None:
        return False
    vigentes = [r for r in expediente.radicados if r.estado == "vinculado"]
    return all(r.folio_from is not None and r.folio_to is not None for r in vigentes)


def written_total_folios(radicados: Sequence[ExpedienteRadicado]) -> int:
    ends = [
        r.folio_to
        for r in radicados
        if r.estado == "vinculado" and r.folio_to is not None
    ]
    return max(ends) if ends else 0
