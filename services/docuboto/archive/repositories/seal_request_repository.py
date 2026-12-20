# OrpycaMCP — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
# Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
# Contacto: aurigadl@gmail.com
#
# Software libre: este archivo se distribuye bajo la Licencia Pública General
# Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
# conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
# SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.

"""Las peticiones de sello que archive aún no logró registrar (ADR-050 PR 2b-3).

Cada acto firmado pide su sello después de su commit y una barrida repite lo que
no se pudo pedir, con backoff y un tope de intentos; al llegar al tope la petición
queda ``agotada`` y ninguna barrida la vuelve a tomar. Hay cinco filas de
seguimiento, una por tipo de hecho:

==========================  ===========================  ==========================
Hecho (``event``)           Tabla                        ``request_id``
==========================  ===========================  ==========================
``expediente_closed``       ``expediente_indice``        id del índice firmado
``transfer_received``       ``transferencia_acta_firma`` id de la transferencia
``transfer_signature``      ``transferencia_seal_request`` ``owner_id`` del sello
``transfer_exception``      ``transferencia_seal_request`` ``owner_id`` del sello
``elimination_act_signed``  ``eliminacion_acta_firma``   id del lote
``elimination_executed``    ``eliminacion_lotes``        id del lote
==========================  ===========================  ==========================

``request_id`` es la clave de la fila de seguimiento, no del expediente: el
reintento de una petición cuyo expediente supera el nivel de quien mira no exige
conocer el expediente.
"""

from __future__ import annotations

import uuid

import asyncpg

#: Los hechos cuya petición archive sigue, en el orden de la tabla de arriba.
EVENTS = (
    "expediente_closed",
    "transfer_received",
    "transfer_signature",
    "transfer_exception",
    "elimination_act_signed",
    "elimination_executed",
)

#: El dueño del sello de los actos de la transferencia, por hecho.
TRANSFER_ACT_OWNER_TYPE = {"transfer_signature": "transferencia", "transfer_exception": "acto"}

# Una fila por petición sin registrar, con el mismo predicado que la barrida que
# la repite pero SIN el filtro de agotado ni el de backoff: la pantalla enseña
# también lo que espera su turno.
_BACKLOG = """
    SELECT 'expediente_closed' AS event, ei.id::text AS request_id,
           ei.expediente_id::text AS owner_id, ei.expediente_id::text AS expediente_id,
           e.code AS expediente_code, e.nivel_seguridad, NULL::uuid AS transferencia_id,
           NULL::text AS lote_codigo,
           ei.seal_request_intentos AS attempts, ei.seal_request_ultimo_error AS last_error,
           ei.seal_request_proximo_at AS next_attempt_at, ei.seal_request_agotado AS exhausted
      FROM expediente_indice ei
      JOIN expedientes e ON e.id = ei.expediente_id
     WHERE ei.estado = 'firmado' AND ei.seal_requested_at IS NULL
    UNION ALL
    SELECT 'transfer_received', f.transferencia_id::text, f.transferencia_id::text,
           t.expediente_id::text, e.code, e.nivel_seguridad, f.transferencia_id, NULL,
           f.seal_request_intentos, f.seal_request_ultimo_error,
           f.seal_request_proximo_at, f.seal_request_agotado
      FROM transferencia_acta_firma f
      JOIN transferencias t ON t.id = f.transferencia_id
      JOIN expedientes e ON e.id = t.expediente_id
     WHERE f.estado = 'firmado' AND f.seal_requested_at IS NULL
    UNION ALL
    SELECT r.event, r.owner_id, r.owner_id,
           t.expediente_id::text, e.code, e.nivel_seguridad, r.transferencia_id, NULL,
           r.seal_request_intentos, r.seal_request_ultimo_error,
           r.seal_request_proximo_at, r.seal_request_agotado
      FROM transferencia_seal_request r
      JOIN transferencias t ON t.id = r.transferencia_id
      JOIN expedientes e ON e.id = t.expediente_id
     WHERE r.seal_requested_at IS NULL
    UNION ALL
    SELECT 'elimination_act_signed', a.lote_id::text, a.lote_id::text,
           NULL, NULL, NULL, NULL, l.codigo,
           a.seal_request_intentos, a.seal_request_ultimo_error,
           a.seal_request_proximo_at, a.seal_request_agotado
      FROM eliminacion_acta_firma a
      JOIN eliminacion_lotes l ON l.id = a.lote_id
     WHERE a.estado = 'firmado' AND a.seal_requested_at IS NULL
    UNION ALL
    SELECT 'elimination_executed', l.id::text, l.id::text,
           NULL, NULL, NULL, NULL, l.codigo,
           l.tombstones_seal_request_intentos, l.tombstones_seal_request_ultimo_error,
           l.tombstones_seal_request_proximo_at, l.tombstones_seal_request_agotado
      FROM eliminacion_lotes l
     WHERE l.estado = 'ejecutado' AND l.tombstones_seal_requested_at IS NULL
"""

# Devolver una petición al principio del backoff. La subconsulta lee los valores
# PREVIOS (para el asiento) y bloquea la fila; solo se toca una petición aún sin
# registrar. `{tabla}`, `{prefijo}`, `{clave}`, `{donde}`, `{fuera}` y `{extra}` son literales de este
# módulo, nunca del request.
_RESET = """
    UPDATE {tabla} t
       SET {prefijo}seal_request_intentos = 0,
           {prefijo}seal_request_agotado = FALSE,
           {prefijo}seal_request_proximo_at = NULL
      FROM (SELECT {clave} AS k, {prefijo}seal_request_intentos AS prev_attempts,
                   {prefijo}seal_request_agotado AS prev_exhausted,
                   {prefijo}seal_request_ultimo_error AS prev_error
              FROM {tabla}
             WHERE {donde} AND {prefijo}seal_requested_at IS NULL
             FOR UPDATE) p
     WHERE t.{clave} = p.k{fuera}
    RETURNING p.prev_attempts, p.prev_exhausted, p.prev_error{extra}
"""

_RESETS: dict[str, dict[str, str]] = {
    "expediente_closed": {
        "tabla": "expediente_indice",
        "prefijo": "",
        "clave": "id",
        "donde": "id = $1::uuid AND estado = 'firmado'",
        "extra": ", t.id AS indice_id, t.expediente_id",
        "fuera": "",
    },
    "transfer_received": {
        "tabla": "transferencia_acta_firma",
        "prefijo": "",
        "clave": "transferencia_id",
        "donde": "transferencia_id = $1::uuid AND estado = 'firmado'",
        "extra": "",
        "fuera": "",
    },
    "elimination_act_signed": {
        "tabla": "eliminacion_acta_firma",
        "prefijo": "",
        "clave": "lote_id",
        "donde": "lote_id = $1::uuid AND estado = 'firmado'",
        "extra": "",
        "fuera": "",
    },
    "elimination_executed": {
        "tabla": "eliminacion_lotes",
        "prefijo": "tombstones_",
        "clave": "id",
        "donde": "id = $1::uuid AND estado = 'ejecutado'",
        "extra": "",
        "fuera": "",
    },
}


class SealRequestRepository:
    """La conexión llega con el ``search_path`` de la entidad (``get_vetted_conn``)."""

    def __init__(self, conn: asyncpg.Connection) -> None:
        self._conn = conn

    async def list_backlog(
        self, *, only_exhausted: bool, limit: int, offset: int
    ) -> tuple[list[asyncpg.Record], int]:
        """Las peticiones sin registrar: primero las agotadas, luego las que más han
        fallado. Devuelve ``(filas, total)`` con el total del MISMO filtro."""
        filtro = "WHERE b.exhausted" if only_exhausted else ""
        filas = await self._conn.fetch(
            f"SELECT b.* FROM ({_BACKLOG}) b {filtro} "
            "ORDER BY b.exhausted DESC, b.attempts DESC, b.next_attempt_at ASC NULLS FIRST, "
            "b.event, b.request_id LIMIT $1 OFFSET $2",
            limit,
            offset,
        )
        total = await self._conn.fetchval(f"SELECT count(*) FROM ({_BACKLOG}) b {filtro}")
        return list(filas), int(total or 0)

    async def backlog_counts(self) -> asyncpg.Record:
        return await self._conn.fetchrow(
            f"SELECT count(*) AS waiting, count(*) FILTER (WHERE b.exhausted) AS exhausted "
            f"FROM ({_BACKLOG}) b"
        )

    async def reset(self, event: str, request_id: str) -> asyncpg.Record | None:
        """Devuelve la petición al principio del backoff (intentos a cero, no agotada,
        turno ya). ``None`` si no hay una petición sin registrar con esa clave."""
        if event in TRANSFER_ACT_OWNER_TYPE:
            return await self._conn.fetchrow(
                _RESET.format(
                    tabla="transferencia_seal_request",
                    prefijo="",
                    clave="owner_id",
                    donde="event = $2 AND owner_type = $3 AND owner_id = $1",
                    extra="",
                    fuera=" AND t.event = $2 AND t.owner_type = $3",
                ),
                request_id,
                event,
                TRANSFER_ACT_OWNER_TYPE[event],
            )
        try:
            uuid.UUID(request_id)
        except ValueError:
            return None
        return await self._conn.fetchrow(_RESET.format(**_RESETS[event]), request_id)

    async def expediente_codes(
        self, expediente_ids: list[str], clearance: int
    ) -> dict[str, str | None]:
        """El código de cada expediente, o ``None`` si supera el nivel de quien mira.
        Un id que no es de ningún expediente no aparece."""
        if not expediente_ids:
            return {}
        filas = await self._conn.fetch(
            "SELECT id::text AS id, CASE WHEN nivel_seguridad > $2 THEN NULL ELSE code END AS code "
            "FROM expedientes WHERE id::text = ANY($1::text[])",
            expediente_ids,
            clearance,
        )
        return {f["id"]: f["code"] for f in filas}
