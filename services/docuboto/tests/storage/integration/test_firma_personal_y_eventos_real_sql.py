# OrpycaMCP — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
# Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
# Contacto: aurigadl@gmail.com
#
# Software libre: este archivo se distribuye bajo la Licencia Pública General
# Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
# conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
# SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.


"""T12 en storage contra Postgres REAL: lo que los mocks no ven de los eventos PREMIS.

- AREA-07-05: `find_evento_por_dedup` + `insert_evento` con `detalle.dedup_key`: el POST
  interno de archive es idempotente sobre un registro append-only.
- AREA-07-15: `list_eventos` con VARIOS `object_ref` (`= ANY($1::text[])`).

Lo que valía aquí para las firmas personales del acta (no posponen la disposición del
contenido, un legal hold sí las alcanza) es hoy de sus sellos (ADR-050) y lo prueba
`test_seal_real_sql.py`.
"""

from __future__ import annotations

import uuid

import asyncpg
import pytest

from storage.repositories.preservacion_repository import PreservacionRepository

pytestmark = pytest.mark.integration


@pytest.mark.asyncio
async def test_evento_por_dedup_y_lista_por_varios_object_ref(
    tenant_ctx: tuple[str, asyncpg.Connection],
) -> None:
    slug, conn = tenant_ctx
    repo = PreservacionRepository(conn, slug)
    exp = f"EXP-{uuid.uuid4().hex[:8]}"
    file_id = str(uuid.uuid4())

    assert await repo.find_evento_por_dedup(object_ref=exp, tipo="FIJACION", dedup_key="k1") is None
    await repo.insert_evento(
        {"object_ref": exp, "tipo": "FIJACION", "resultado": "ok",
         "detalle": {"origen": "recepcion", "dedup_key": "k1"}},
        agente="uuid-receptor",
    )
    ya = await repo.find_evento_por_dedup(object_ref=exp, tipo="FIJACION", dedup_key="k1")
    assert ya is not None
    # otra clave, otro tipo u otro objeto: no es el mismo evento
    assert await repo.find_evento_por_dedup(object_ref=exp, tipo="FIJACION", dedup_key="k2") is None
    assert await repo.find_evento_por_dedup(object_ref=exp, tipo="RENOVACION", dedup_key="k1") is None

    await repo.insert_evento(
        {"object_ref": file_id, "tipo": "VALIDACION_PDFA", "resultado": "ok", "detalle": {}},
        agente=None,
    )
    await repo.insert_evento(
        {"object_ref": "OTRO", "tipo": "FIJACION", "resultado": "ok", "detalle": {}}, agente=None
    )
    refs = {r["object_ref"] for r in await repo.list_eventos([exp, file_id])}
    assert refs == {exp, file_id}  # los de OTRO objeto no entran
    assert {r["object_ref"] for r in await repo.list_eventos(exp)} == {exp}  # un str sigue valiendo
