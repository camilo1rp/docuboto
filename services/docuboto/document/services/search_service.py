# OrpycaMCP — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
# Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
# Contacto: aurigadl@gmail.com
#
# Software libre: este archivo se distribuye bajo la Licencia Pública General
# Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
# conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
# SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.

"""Búsqueda de radicados (E09, ADR-014: PostgreSQL FTS).

La consulta vive aquí y no en el router porque la usan dos llamantes: la ruta
`GET /api/v1/search` y `document.api.search` (la pasarela de inteligencia,
que busca COMO el usuario). Una sola consulta = una sola barrera de clearance.
"""

from __future__ import annotations

import json
import uuid
from datetime import date

import asyncpg
from orpycamcp_common.rbac import resolve_caller_clearance

from document.schemas.search import SearchHit
from document.services.document_service import audit_search_access
from tenant.api import load_deadlines, running_due_date

_SELECT = (
    "id, tracking_number, doc_type, subject, sender_name, sender_entity, doc_class, "
    "dest_dept, ubicacion_dept_code, ubicacion_dept, status, registered_at, due_date"
)


async def search_radicados(
    conn: asyncpg.Connection,
    *,
    tenant_slug: str,
    caller_id: uuid.UUID | None,
    canal: str,
    q: str | None = None,
    doc_type: str | None = None,
    status: str | None = None,
    date_from: date | None = None,
    date_to: date | None = None,
    dest_dept_code: int | None = None,
    ubicacion_dept_code: int | None = None,
    meta: dict[str, str] | None = None,
    page: int = 1,
    size: int = 20,
) -> tuple[int, list[SearchHit]]:
    """Total y página de hits, con la traza agregada de la consulta."""
    conds: list[str] = []
    params: list[object] = []
    idx = 1
    q_idx: int | None = None

    # Control de acceso por clasificación (RF-SEG-08 / RF-BUS-04): el llamante solo
    # ve radicados cuyo nivel de seguridad no supere su clearance (no read-up). El
    # aislamiento entre tenants ya lo da el search_path; esto restringe DENTRO del
    # tenant. Fail-closed a PUBLICA si no hay identidad. Siempre se aplica.
    clearance = await resolve_caller_clearance(conn, caller_id)
    params.append(clearance)
    conds.append(f"nivel_seguridad <= ${idx}")
    idx += 1

    if q:
        params.append(q)
        q_idx = idx
        idx += 1
        # La configuración de texto va CUALIFICADA y es LA MISMA que construye el
        # `search_vector` (tenant/210_radicados.sql). Consulta e índice
        # tienen que hablar el mismo idioma: con `'spanish'` a secas, buscar
        # «certificacion» devolvía CERO radicados mientras «certificación»
        # devolvía tres, y la pantalla decía «Sin resultados» — indistinguible
        # de «no existe». Ver ADR-014.
        conds.append(
            f"(search_vector @@ websearch_to_tsquery('public.spanish_unaccent'::regconfig, ${q_idx}) "
            f"OR tracking_number ILIKE '%' || ${q_idx} || '%' "
            f"OR sender_name ILIKE '%' || ${q_idx} || '%')"
        )
    if doc_type:
        params.append(doc_type)
        conds.append(f"doc_type = ${idx}")
        idx += 1
    if status:
        params.append(status)
        conds.append(f"status = ${idx}")
        idx += 1
    if date_from:
        params.append(date_from)
        conds.append(f"registered_at >= ${idx}")
        idx += 1
    if date_to:
        params.append(date_to)
        conds.append(f"registered_at <= ${idx}")
        idx += 1
    if dest_dept_code is not None:
        params.append(dest_dept_code)
        conds.append(f"dest_dept_code = ${idx}")
        idx += 1
    if ubicacion_dept_code is not None:
        params.append(ubicacion_dept_code)
        conds.append(f"ubicacion_dept_code = ${idx}")
        idx += 1
    if meta:
        params.append(json.dumps(meta))
        conds.append(f"metadata @> ${idx}::jsonb")
        idx += 1

    where = " AND ".join(conds) if conds else "TRUE"
    rank_expr = (
        f"ts_rank(search_vector, websearch_to_tsquery('public.spanish_unaccent'::regconfig, ${q_idx}))" if q_idx else "0"
    )
    order_by = "rank DESC, registered_at DESC" if q_idx else "registered_at DESC"

    total: int = await conn.fetchval(f"SELECT COUNT(*) FROM radicados WHERE {where}", *params) or 0

    offset = (page - 1) * size
    limit_idx, offset_idx = idx, idx + 1
    rows = await conn.fetch(
        f"SELECT {_SELECT}, {rank_expr} AS rank FROM radicados "
        f"WHERE {where} ORDER BY {order_by} "
        f"LIMIT ${limit_idx} OFFSET ${offset_idx}",
        *params,
        size,
        offset,
    )

    fechas = [running_due_date(r["due_date"], r["status"]) for r in rows]
    plazos = await load_deadlines(conn, fechas)
    hits = [
        SearchHit(
            id=r["id"],
            tracking_number=r["tracking_number"],
            doc_type=r["doc_type"],
            subject=r["subject"],
            sender_name=r["sender_name"],
            sender_entity=r["sender_entity"],
            doc_class=r["doc_class"],
            dest_dept=r["dest_dept"],
            ubicacion_dept_code=r["ubicacion_dept_code"],
            ubicacion_dept=r["ubicacion_dept"],
            status=r["status"],
            registered_at=r["registered_at"],
            deadline=plazos[f],
            rank=float(r["rank"]),
        )
        for r, f in zip(rows, fechas, strict=True)
    ]
    # Traza AGREGADA de búsqueda (RF-BUS-10/E09; Ley 1712/2014, Decreto
    # 1081/2015): UNA sola entrada por consulta exitosa, nunca por hit. `q`
    # crudo NUNCA se registra (podría ser PII) — solo su presencia/longitud;
    # de `meta.*` solo las CLAVES consultadas. Ver `audit_search_access` en
    # `app.services.document_service` (gate + best-effort centralizados ahí;
    # este router no pasa por `DocumentService` porque ejecuta SQL crudo
    # directo, a diferencia de `list_documents`).
    await audit_search_access(
        conn,
        tenant_slug=tenant_slug,
        filtros={
            "q_presente": q is not None,
            "q_len": len(q) if q else None,
            "doc_type": doc_type,
            "status": status,
            "date_from": date_from.isoformat() if date_from else None,
            "date_to": date_to.isoformat() if date_to else None,
            "dest_dept_code": dest_dept_code,
            "ubicacion_dept_code": ubicacion_dept_code,
            "metadata_filter_keys": sorted(meta) if meta else None,
        },
        total=total,
        page=page,
        size=size,
        user_id=caller_id,
        canal=canal,
    )
    return total, hits
