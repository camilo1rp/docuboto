# OrpycaMCP — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
# Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
# Contacto: aurigadl@gmail.com
#
# Software libre: este archivo se distribuye bajo la Licencia Pública General
# Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
# conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
# SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.

"""El dead-letter del bus de eventos, en un solo módulo (ADR-049 §4, ADR-052).

``evento_dead_letter`` es una sola tabla física por entidad (PK
``(origin_group, event_id)``) que escriben los cuatro grupos consumidores:
workflow, signature, notification y knowledge. Aquí está todo lo que la toca:

- :class:`DeadLetterRepository`: insertar, listar, abrir, bloquear, cerrar y purgar.
- :func:`persistir`: el ``on_dead_letter`` de todos los consumidores. Fila + asiento
  en una transacción; un error transitorio se propaga para que el bus NO confirme
  la entrega (R-4).
- :func:`purgar_terminales`: la retención de lo ya resuelto o descartado, una
  política para todos los grupos. La llama el barrido.
- :func:`contar_pendientes`: el número agregado para métricas y ``/health``.

**Visibilidad por clearance, resuelta EN el ``WHERE`` (AREA-10-08).** Cada fila
guarda el sobre de un evento sobre un radicado, y quien lista, abre, reprocesa o
descarta no debe ver lo que su clearance no alcanza (RF-SEG-08, no-read-up). El gate
se hace con un ``LEFT JOIN LATERAL`` contra ``radicados`` VIVO dentro de la propia
consulta, de modo que paginación y recuento cuentan exactamente lo que el llamante
puede ver, sin tope de candidatas ni filtro en Python.

Regla de nivel (fail-closed, idéntica a la que había copiada en cuatro servicios):
``max(nivel_vivo, nivel_embebido)``; sin radicado vivo, sin identificadores o con un
nivel embebido que no es un entero limpio, el nivel es ``CLASIFICADA`` (3). Respecto a
la versión en Python solo difiere de forma restrictiva: ``tracking_number`` no se cruza
contra ``id::text``; un embebido ``2.0``/``true`` cuenta como duda (3); un sobre doblemente
codificado o que es una lista cuenta como duda (3).

Hasta ADR-052 esto eran dos módulos: el gate aquí y el repositorio en
``docuboto/core/dead_letter.py``, que solo lo envolvía.
"""

from __future__ import annotations

import json
import logging
import re
from collections.abc import Sequence
from datetime import datetime
from typing import Any

import asyncpg
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse

from orpycamcp_common import audit
from orpycamcp_common.database import acquire_tenant, get_pool
from orpycamcp_common.tenant import slug_valido, tenant_schema

logger = logging.getLogger(__name__)

CLASIFICADA = 3

_UUID_RE = "^[0-9a-f]{8}-([0-9a-f]{4}-){3}[0-9a-f]{12}$"


def _from(schema: str) -> str:
    """FROM con ``radicados`` CALIFICADA con el schema del tenant.

    Sin calificar, el nombre se resolvería por el ``search_path`` (``"tenant_x"``):
    si el tenant no tuviera ``radicados``, caería a otra del ``public`` y el gate leería
    niveles de un lugar equivocado. Calificada, la ausencia es ``UndefinedTable`` (503).
    ``schema`` sale de ``tenant_schema`` (slug validado); se entrecomilla.
    """
    return f"""
FROM evento_dead_letter d
CROSS JOIN LATERAL (SELECT d.payload->'payload' AS p) j
CROSS JOIN LATERAL (
    SELECT COALESCE(j.p->>'nivel_nuevo', j.p->>'nivel_seguridad') AS v
) emb
LEFT JOIN LATERAL (
    SELECT COALESCE(
        (SELECT r.nivel_seguridad FROM "{schema}".radicados r
          WHERE r.tracking_number = j.p->>'tracking_number'),
        (SELECT r.nivel_seguridad FROM "{schema}".radicados r
          WHERE r.id = CASE WHEN j.p->>'id' ~* '{_UUID_RE}'
                            THEN (j.p->>'id')::uuid END)
    ) AS nivel
) rv ON true
"""


class RadicadosAusenteError(RuntimeError):
    """La tabla ``radicados`` no existe en el schema del tenant.

    No se traduce a «lista vacía»: un gate que no puede evaluarse no debe parecer un
    gate que no encontró nada. El router lo responde con 503.
    """


def _gate(clearance_ph: str) -> str:
    return (
        "COALESCE(CASE WHEN rv.nivel IS NULL THEN NULL "
        "WHEN emb.v IS NULL THEN rv.nivel "
        "WHEN emb.v ~ '^-?[0-9]{1,9}$' THEN GREATEST(rv.nivel, emb.v::int) "
        f"END, {CLASIFICADA}) <= {clearance_ph}"
    )


def visible_deadletter_sql(
    select: str,
    *,
    schema: str,
    where: str,
    clearance_ph: str,
    tail: str = "",
) -> str:
    """Construye ``SELECT <select> FROM evento_dead_letter d … WHERE <where> AND <gate>``.

    ``where`` son las condiciones del llamante (siempre sobre el alias ``d``) y el gate
    de clearance se le añade SIEMPRE: no hay forma de pedir la tabla sin él. ``tail`` es
    ``ORDER BY``/``LIMIT``/``FOR UPDATE OF d``. Los valores van por placeholders; aquí
    solo se interpola SQL fijo del código, nunca entrada de usuario.
    """
    return f"SELECT {select} {_from(schema)} WHERE ({where}) AND {_gate(clearance_ph)} {tail}".strip()


async def contar_pendientes(
    conn: asyncpg.Connection, schemas: Sequence[str], grupos: Sequence[str]
) -> tuple[int, datetime | None]:
    """``(n, más_antiguo)`` de las filas ``pending`` de los *grupos* sumadas sobre *schemas*.

    Es para MÉTRICAS (C18, ADR-041): un entero agregado y un instante, sin contenido
    de ningún evento. Por eso NO aplica clearance y NO reutiliza
    :func:`visible_deadletter_sql`, que gatea por la persona que consulta: aquí no hay
    persona, y un número agregado no revela el nivel de ningún radicado. Que nadie lo
    «arregle» metiéndole el gate: dejaría la métrica en 0 para siempre.

    UNA consulta ``UNION ALL`` con la tabla calificada por schema (el ``search_path``
    no interviene); usa ``ix_edl_pending`` (índice parcial). Sin schemas no consulta.
    Si la tabla falta en alguno, la excepción sube: el llamador lo trata como «no
    verificado», nunca como una suma parcial.
    """
    if not schemas:
        return 0, None
    ramas = " UNION ALL ".join(
        f'SELECT count(*) AS n, min(dead_lettered_at) AS m FROM "{_schema_valido(s)}".evento_dead_letter '
        "WHERE status = 'pending' AND origin_group = ANY($1::text[])"
        for s in schemas
    )
    fila = await conn.fetchrow(
        f"SELECT COALESCE(sum(n), 0)::bigint AS n, min(m) AS m FROM ({ramas}) u", list(grupos)
    )
    assert fila is not None
    return int(fila["n"]), fila["m"]


def _schema_valido(schema: str) -> str:
    """Un nombre de schema que no sale de ``tenant_schema`` no se interpola jamás."""
    if not re.fullmatch(r"tenant_[a-z0-9_]+", schema):
        raise ValueError(f"schema de tenant inválido: {schema!r}")
    return schema


def instalar_manejador_radicados_ausente(app: Starlette) -> None:
    """Registra el 503 de :class:`RadicadosAusenteError` en la aplicación.

    Un único manejador por servicio evita envolver cada ruta (y cada transacción de
    replay/descarte) en su propio ``try``: la excepción sale, la transacción revierte
    y el cliente recibe un error explícito en lugar de una lista vacía.
    """

    async def _manejador(request: Request, exc: Exception) -> JSONResponse:
        return JSONResponse(
            status_code=503,
            content={
                "error": "service_unavailable",
                "detail": "No se pudo evaluar el nivel de seguridad de los eventos",
                "status": 503,
            },
        )

    app.add_exception_handler(RadicadosAusenteError, _manejador)


class ReplayFallido(Exception):
    """El reproceso de un dead-letter no se completó; el mensaje es apto para el usuario.

    Lo lanza el ``replay`` de un dominio cuando sabe decir qué falló sin exponer
    detalles internos (p. ej. «2 de 3 envíos fallaron»). La consola lo devuelve
    como 502 con ese texto; cualquier otra excepción da un 502 genérico. En los dos
    casos la transacción se revierte y el dead-letter sigue pendiente.
    """


# Columnas del resumen del listado (nunca ``payload`` ni ``failure``).
_SUMMARY_COLS = (
    "d.event_id, d.event_type, d.origin_stream, d.origin_group, d.status, "
    "d.dead_lettered_at, d.resolved_at"
)


class DeadLetterRepository:
    def __init__(self, conn: asyncpg.Connection) -> None:
        self._conn = conn

    async def insert_if_new(
        self,
        *,
        event_id: str,
        event_type: str | None,
        correlation_id: str | None,
        tenant_slug: str,
        payload_json: str,
        failure_json: str,
        origin_stream: str | None,
        origin_group: str | None,
    ) -> asyncpg.Record | None:
        """Insert a dead-letter row; return the row if inserted, None on conflict.

        ON CONFLICT (origin_group, event_id) DO NOTHING makes the insert idempotent
        PER GROUP: if this group already persisted the same event_id (e.g. the
        insert committed but the delivery's confirmation did not) the second call is
        a no-op and returns None. A DIFFERENT group parking the same event is NOT a conflict: the table is
        shared by four consumers and each must leave its own row and audit entry
        (AREA-10-07).
        Callers must skip the audit.append when None is returned.
        """
        return await self._conn.fetchrow(
            """
            INSERT INTO evento_dead_letter
                (event_id, event_type, correlation_id, tenant_slug,
                 payload, failure, origin_stream, origin_group, dead_lettered_at)
            VALUES ($1, $2, $3, $4, $5::jsonb, $6::jsonb, $7, $8, now())
            ON CONFLICT (origin_group, event_id) DO NOTHING
            RETURNING event_id
            """,
            event_id,
            event_type,
            correlation_id,
            tenant_slug,
            payload_json,
            failure_json,
            origin_stream,
            origin_group,
        )

    # ------------------------------------------------------------------
    # Inspección y replay (ADR-021 Fase 5, PERM_DLQ_ADMIN)
    # ------------------------------------------------------------------
    #
    # `evento_dead_letter` es una tabla COMPARTIDA por los cuatro grupos dentro del
    # schema de la entidad; las filas se distinguen por `origin_group`. TODA
    # consulta lleva `origin_group = $N` además del tenant: sin él, la consola de
    # un grupo vería, reprocesaría o purgaría los dead-letters de otro con el
    # handler equivocado.

    async def list_visible(
        self,
        caller_slug: str,
        origin_group: str,
        caller_clearance: int,
        *,
        status: str = "pending",
        origin_stream: str | None = None,
        offset: int = 0,
        limit: int = 20,
    ) -> tuple[list[asyncpg.Record], int]:
        """Página + total de dead-letters que el llamante PUEDE ver (AREA-10-08).

        El no-read-up (RF-SEG-08) vive en el ``WHERE`` de la consulta
        (:func:`visible_deadletter_sql`): el nivel se evalúa contra el radicado VIVO
        antes de paginar y de contar, así que ``total`` es exactamente lo visible.
        Predicados de tenant y ``origin_group`` explícitos (tabla compartida, ver nota
        de clase). Las columnas devueltas NO incluyen ``payload`` ni ``failure``.

        Ambas consultas salen del mismo constructor y corren en una transacción de solo
        lectura ``REPEATABLE READ`` para que total y página describan la misma foto. Un
        ``offset`` pasado de fin devuelve ``([], total)``, no ``([], 0)``.
        """
        where = "d.tenant_slug = $1 AND d.status = $2 AND d.origin_group = $3"
        params: list[object] = [caller_slug, status, origin_group]
        if origin_stream is not None:
            params.append(origin_stream)
            where += f" AND d.origin_stream = ${len(params)}"
        params.append(caller_clearance)
        clearance_ph = f"${len(params)}"

        schema = tenant_schema(caller_slug)
        page_sql = visible_deadletter_sql(
            _SUMMARY_COLS,
            schema=schema,
            where=where,
            clearance_ph=clearance_ph,
            tail=(
                "ORDER BY d.dead_lettered_at DESC, d.event_id DESC "
                f"LIMIT ${len(params) + 1} OFFSET ${len(params) + 2}"
            ),
        )
        count_sql = visible_deadletter_sql(
            "count(*)", schema=schema, where=where, clearance_ph=clearance_ph
        )
        try:
            async with self._conn.transaction(isolation="repeatable_read", readonly=True):
                rows = await self._conn.fetch(page_sql, *params, limit, offset)
                total = await self._conn.fetchval(count_sql, *params)
        except asyncpg.UndefinedTableError as exc:
            if "radicados" in str(exc):
                raise RadicadosAusenteError(str(exc)) from exc
            raise
        return list(rows), int(total or 0)

    async def get_by_event_id(
        self, event_id: str, caller_slug: str, origin_group: str, caller_clearance: int
    ) -> asyncpg.Record | None:
        """Lectura (sin lock) de una fila VISIBLE; ``None`` si no existe o no se alcanza."""
        return await self._get_visible(event_id, caller_slug, origin_group, caller_clearance)

    async def get_for_update(
        self, event_id: str, caller_slug: str, origin_group: str, caller_clearance: int
    ) -> asyncpg.Record | None:
        """``FOR UPDATE OF d`` de una fila VISIBLE (replay/descarte atómicos, H7).

        Debe llamarse dentro de una transacción abierta. El mismo predicado de
        clearance que el listado: lo que no se ve no se puede bloquear, reprocesar ni
        descartar, y el llamante recibe ``None`` igual que para un ``event_id`` ajeno.
        """
        return await self._get_visible(
            event_id, caller_slug, origin_group, caller_clearance, for_update=True
        )

    async def _get_visible(
        self,
        event_id: str,
        tenant_slug: str,
        origin_group: str,
        clearance: int,
        *,
        for_update: bool = False,
    ) -> asyncpg.Record | None:
        """Una fila por ``event_id`` si existe Y es visible; ``None`` en ambos casos.

        Devolver el mismo ``None`` para «no existe» y «existe pero no alcanzas el nivel»
        es lo que permite al router responder un 404 indistinguible.
        ``for_update`` bloquea solo la fila de la DLQ (``FOR UPDATE OF d``), no ``radicados``.
        """
        sql = visible_deadletter_sql(
            "d.*",
            schema=tenant_schema(tenant_slug),
            where="d.event_id = $1 AND d.tenant_slug = $2 AND d.origin_group = $3",
            clearance_ph="$4",
            tail="FOR UPDATE OF d" if for_update else "",
        )
        try:
            return await self._conn.fetchrow(sql, event_id, tenant_slug, origin_group, clearance)
        except asyncpg.UndefinedTableError as exc:
            if "radicados" in str(exc):
                raise RadicadosAusenteError(str(exc)) from exc
            raise

    async def transition_status(
        self, event_id: str, caller_slug: str, new_status: str, origin_group: str
    ) -> int:
        """Transición pending → new_status (resolved/discarded). Idempotencia por
        concurrencia: el WHERE exige ``status = 'pending'`` de modo que un segundo
        admin que llegue tarde obtiene 0 filas (el caller lo traduce a 409).
        ``origin_group`` evita transicionar una fila que pertenece a otro grupo
        de la tabla compartida.

        Devuelve el número de filas afectadas (0 = ya cerrado por otro admin, o
        la fila pertenece a otro origin_group y por tanto no es visible aquí).
        """
        tag: str = await self._conn.execute(
            "UPDATE evento_dead_letter "
            "SET status = $3, resolved_at = now() "
            "WHERE event_id = $1 AND tenant_slug = $2 AND origin_group = $4 "
            "AND status = 'pending'",
            event_id,
            caller_slug,
            new_status,
            origin_group,
        )
        return int(tag.split()[-1])

    async def purge_terminal(
        self, days: int, tenant_slug: str, origin_group: str | None = None
    ) -> int:
        """Delete rows with terminal status ('resolved' or 'discarded') older than `days` days.

        Only terminal rows (resolved/discarded) are eligible for deletion: 'pending' rows
        represent unresolved failures that must wait for a human decision, so they are
        NEVER purged regardless of age.

        Invariant relied upon here: a row can only be terminal (resolved/discarded) if
        `transition_status` has already set `resolved_at`, which it always does in the
        same UPDATE that sets `status` — so `status IN ('resolved','discarded')` implies
        `resolved_at IS NOT NULL`. A row that somehow violated this (NULL `resolved_at`
        on a terminal row) would simply never satisfy `resolved_at < now() - interval`
        (NULL comparisons are never true in SQL) — fail-closed, not fail-open.

        `tenant_slug` scopes the purge to one tenant. `origin_group` is optional: the
        single retention pass (`purgar_terminales`) purges every group with one policy.

        The `days` guard (fail-closed): if a caller passes 0 or a negative value the
        predicate `resolved_at < now() - make_interval(days => 0)` becomes
        `resolved_at < now()` — which would delete ALL terminal rows regardless of age.
        A misconfigured TTL must not silently widen the purge window, so we raise
        rather than execute.

        The interval is passed as a parameterised placeholder ($3) so the value never
        reaches the query as SQL text — no risk of injection even though `make_interval`
        accepts a plain integer argument.
        """
        if days < 1:
            raise ValueError(f"purge_terminal requires days >= 1, got {days!r}")
        tag: str = await self._conn.execute(
            "DELETE FROM evento_dead_letter "
            "WHERE status IN ('resolved', 'discarded') "
            "AND tenant_slug = $1 AND ($2::text IS NULL OR origin_group = $2) "
            "AND resolved_at < now() - make_interval(days => $3)",
            tenant_slug,
            origin_group,
            days,
        )
        return int(tag.split()[-1])


async def persistir(
    envelope: dict[str, Any], failure_meta: dict[str, Any], *, group: str, service: str
) -> None:
    """Aparca un evento: fila en ``evento_dead_letter`` + asiento, en una transacción.

    Se pasa al bus como ``on_dead_letter`` con ``functools.partial`` (``group`` y
    ``service`` del consumidor). Idempotente por grupo: si la fila ya existía no se
    repite el asiento.

    Un sobre sin entidad válida no tiene schema donde escribirse: se asienta bajo
    SYSTEM_TENANT en ``public.audit_log`` y se vuelve con normalidad, para que el
    bus confirme y no reintente para siempre algo que nunca podrá guardarse.

    Los errores transitorios NO se capturan: el bus deja la entrega pendiente y el
    próximo barrido lo reintenta (R-4: no hay dead-letter sin rastro durable).
    """
    tenant_slug = str(envelope.get("tenant_slug") or "")
    event_id = str(envelope.get("event_id") or "")
    if not slug_valido(tenant_slug):
        logger.error(
            "Dead-letter sin entidad válida (event_id=%s, group=%s): se asienta bajo "
            "SYSTEM_TENANT y se consume",
            event_id,
            group,
        )
        async with get_pool().acquire() as conn:
            await audit.append(
                conn,
                tenant_slug=None,  # → SYSTEM_TENANT (__system__)
                service=service,
                action="evento.dead_letter",
                object_type="evento",
                object_ref=event_id,
                actor="system",
                canal="system",
                payload={
                    "failure": failure_meta,
                    "envelope": envelope,
                    "note": "evento sin tenant_slug válido; registrado bajo SYSTEM_TENANT",
                },
            )
        return

    evt_payload: dict[str, Any] = envelope.get("payload") or {}
    registro = {
        "event_id": event_id,
        "event_type": envelope.get("event_type"),
        "correlation_id": envelope.get("correlation_id"),
        "tenant_slug": tenant_slug,
        "occurred_at": envelope.get("occurred_at"),
        "actor": envelope.get("actor"),  # el actor original se conserva (R-9)
        "payload": evt_payload,
    }
    asiento = {
        "failure": failure_meta,
        "envelope": registro,
        "business": {
            "tracking_number": evt_payload.get("tracking_number"),
            "doc_id": evt_payload.get("id"),
        },
    }
    async with acquire_tenant(tenant_slug) as conn:
        async with conn.transaction():
            fila = await DeadLetterRepository(conn).insert_if_new(
                event_id=event_id,
                event_type=envelope.get("event_type"),
                correlation_id=envelope.get("correlation_id"),
                tenant_slug=tenant_slug,
                payload_json=json.dumps(registro, default=str),
                failure_json=json.dumps(failure_meta, default=str),
                origin_stream=failure_meta.get("dead_letter_origin_stream"),
                origin_group=failure_meta.get("dead_letter_group") or group,
            )
            if fila is None:
                logger.debug(
                    "Dead-letter ya persistido (idempotente): event_id=%s group=%s",
                    event_id,
                    group,
                )
                return
            await audit.append(
                conn,
                tenant_slug=tenant_slug,
                service=service,
                action="evento.dead_letter",
                object_type="evento",
                object_ref=event_id,
                actor="system",  # R-9: acto del consumidor, no de una persona
                canal="system",
                payload=asiento,
            )
    logger.info(
        "Dead-letter persistido: event_id=%s tenant=%s group=%s type=%s",
        event_id,
        tenant_slug,
        group,
        envelope.get("event_type"),
    )


async def purgar_terminales(conn: asyncpg.Connection, tenant_slug: str, *, dias: int) -> int:
    """Retira lo resuelto o descartado de más de ``dias`` días, de todos los grupos.

    Lo pendiente no se toca nunca: espera una decisión humana. Cada resolución o
    descarte ya dejó su asiento en ``audit_log``, así que borrar la fila retira
    metadatos operativos, no la traza legal.
    """
    return await DeadLetterRepository(conn).purge_terminal(dias, tenant_slug)
