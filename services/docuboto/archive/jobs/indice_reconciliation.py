# OrpycaMCP — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
# Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
# Contacto: aurigadl@gmail.com
#
# Software libre: este archivo se distribuye bajo la Licencia Pública General
# Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
# conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
# SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.

"""Job de reconciliación del sellado del índice electrónico (residual Ac.
AGN 001/2024 art. 4.3.2.4) — converge los índices que quedaron
'pendiente_firma' tras `ArchiveService.close_expediente`
(`IndexService.firmar_indice_close` agotó su control compensatorio síncrono,
o el sello institucional estaba ausente en ese instante) pidiendo el sello a
firma en proceso (`signature_api.sign_as_system`, atribuido a
`SYSTEM_RECONCILER_ID`) con backoff exponencial por índice.

Mismo patrón que las retenciones por entidad del barrido:
per-tenant (`list_active_tenants` desde `public.tenants`), aislamiento de
fallos por-tenant/por-índice (WARNING, no aborta el resto), `run_once()` +
entry-point standalone `python -m app.jobs.indice_reconciliation`.

Concurrencia entre réplicas/instancias del servicio: `pg_try_advisory_lock`
por tenant — si otra instancia ya sostiene el lock para este tenant, ESTA
barrida lo SALTA (no espera, no reintenta dentro del mismo `run_once`) en vez
de arriesgar sellar el MISMO índice en paralelo desde dos procesos. La
idempotencia REAL la garantiza `IndexRepository.mark_signed` (`WHERE estado
<> 'firmado'`) — el advisory lock es solo para no malgastar cupo HTTP en
trabajo redundante, no la única defensa (ver
`tests/integration/test_indice_reconciliation_atomicity.py`).
"""

from __future__ import annotations

import asyncio
import logging
import uuid
from datetime import UTC, datetime, timedelta

import asyncpg
from orpycamcp_common import audit
from orpycamcp_common.database import acquire_tenant, close_pool, create_pool, get_pool

import signature.api as signature_api
from archive.core.constants import SYSTEM_RECONCILER_ID
from archive.core.disposition import CT_DISPOSITION_CODES
from archive.repositories.archive_repository import ArchiveRepository
from archive.repositories.index_repository import IndexRepository
from archive.repositories.transferencia_repository import TransferenciaRepository
from archive.services.archive_service import ArchiveService
from archive.services.backoff import next_backoff_seconds
from archive.services.index_service import IndexService
from archive.services.index_xsd import MOTIVO_XSD_INVALIDO, validar_indice_xml
from archive.services.transferencia_service import TransferenciaService
from archive.services.valoracion_service import ValoracionService
from docuboto.config import archive as settings
from notification import api as notification_api

logger = logging.getLogger(__name__)

_SERVICE = "archive-service"


async def list_active_tenants(pool: asyncpg.Pool) -> list[str]:
    """Slugs de las entidades registradas (ADR-047 §3: sin estados de ciclo de vida)."""
    async with pool.acquire() as conn:
        rows = await conn.fetch(
            "SELECT slug FROM public.tenants "
        )
    return [row["slug"] for row in rows]


async def list_tenants_conservacion(pool: asyncpg.Pool) -> list[str]:
    """Entidades para las fases de CONSERVACIÓN (WORM, renovación, fixity).

    Sin estados (ADR-047 §3) es la misma lista que `list_active_tenants`; se
    conserva el nombre porque nombra a quién sirve.
    """
    async with pool.acquire() as conn:
        rows = await conn.fetch(
            "SELECT slug FROM public.tenants "
        )
    return [row["slug"] for row in rows]


def _next_backoff_seconds(intentos_tras_este_fallo: int) -> int:
    """`min(cap, base * 2**intentos)` — mismo patrón de backoff exponencial
    documentado en el contrato (E06/ADR-021 Fase 4 usa la misma fórmula para
    el DLQ). Delgado sobre `app.services.backoff.next_backoff_seconds`
    (extraído para que `IndexService.sellar_expediente` también la use,
    ver ese módulo) con los settings de ESTE job."""
    return next_backoff_seconds(
        intentos_tras_este_fallo,
        base=settings.indice_reconciliation_backoff_base_seconds,
        cap=settings.indice_reconciliation_backoff_cap_seconds,
    )


async def _reconciliar_indice(
    conn: asyncpg.Connection, slug: str, row: asyncpg.Record
) -> str:
    """Intenta sellar UN índice 'pendiente_firma'. Devuelve 'sellado',
    'fallido' (backoff programado) o 'agotado' (`reconcile_agotado=TRUE`,
    permanece 'pendiente_firma' hasta intervención manual — NUNCA se inventa
    conformidad)."""
    repo = IndexRepository(conn)
    # AREA-07-01: el XSD se valida ANTES de pedir el sello también aquí, porque este
    # job firma por su cuenta (`sign_as_system`) sin pasar por `IndexService`.
    # Un índice que no valida no se sella: sigue el camino de fallo (backoff y, al
    # agotarse, aviso) con el motivo `xsd_invalido`.
    error_xsd = validar_indice_xml(row["xml"])
    if error_xsd is not None:
        logger.warning(
            "Índice %s (tenant=%s) no valida contra su XSD: %s", row["id"], slug, error_xsd
        )
        outcome = None
    else:
        outcome = await signature_api.sign_as_system(
            tenant_slug=slug,
            payload_xml=row["xml"],
            objeto_id=str(row["expediente_id"]),
            indice_id=str(row["id"]),
            version=row["version"],
        )

    if outcome is not None and outcome.signed is not None:
        async with conn.transaction():
            affected = await repo.mark_signed(
                row["id"], outcome.signed.firma_id, outcome.signed.firmado_file_id
            )
            # `affected == 0`: otra conexión (otra instancia del job, o un
            # reintento manual concurrente vía POST /indice/firmar) ya firmó
            # esta MISMA fila entre el momento en que se listó como
            # pendiente y este UPDATE — el `WHERE estado <> 'firmado'` de
            # `mark_signed` no casó ninguna fila. NO se escribe un asiento
            # `archive.indice_firmado` fantasma sobre un efecto que ESTA
            # llamada no produjo (idempotencia real, no solo del UPDATE en
            # sí — también de la traza de auditoría que lo acompaña).
            if affected:
                await audit.append(
                    conn,
                    tenant_slug=slug,
                    service=_SERVICE,
                    action="archive.indice_firmado",
                    object_type="expediente_indice",
                    object_ref=row["expediente_code"],
                    actor=str(SYSTEM_RECONCILER_ID),
                    canal="system",
                    payload={
                        "expediente_id": str(row["expediente_id"]),
                        "firma_id": str(outcome.signed.firma_id),
                        "origen": "reconciliation",
                    },
                )
        return "sellado"

    intentos_tras_este = int(row["reconcile_intentos"]) + 1
    agotado = intentos_tras_este >= settings.indice_reconciliation_max_intentos
    # C2: mismo motivo textual que `IndexService.firmar_indice_close` usa
    # para la misma condición (sello institucional ausente) — antes este job
    # escribía el código de error de TRANSPORTE de signature-service
    # (`signing_seal_unavailable`, ver `signature_api._fallo_sellado`)
    # en vez del motivo de DOMINIO, dejando `reconcile_ultimo_error` y el
    # asiento `archive.indice_reconcile_agotado` inconsistentes con
    # `archive.indice_firma_pendiente` para la MISMA causa raíz.
    if outcome is None:
        motivo = MOTIVO_XSD_INVALIDO
    else:
        motivo = "sello_ausente" if outcome.seal_absent else "sellado_xades_no_obtenido"
    proximo_at = (
        None
        if agotado
        else datetime.now(tz=UTC) + timedelta(seconds=_next_backoff_seconds(intentos_tras_este))
    )

    if agotado:
        # S2: `bump_intento` (marca `reconcile_agotado=TRUE`) y su asiento
        # DEDICADO se comprometen juntos (mismo patrón H5 que
        # `IndexService._mark_pendiente_audited`) — antes eran dos commits
        # autocommit separados: un proceso muerto entre ambos dejaba
        # `reconcile_agotado=TRUE` (índice invisible para el job, exige
        # intervención manual) SIN el asiento que explica por qué, rompiendo
        # la trazabilidad probatoria de ese instante.
        async with conn.transaction():
            await repo.bump_intento(
                row["id"], proximo_at=proximo_at, ultimo_error=motivo, agotado=agotado
            )
            # Asiento DEDICADO (distinto de 'archive.indice_firma_pendiente', que
            # ya se emitió al degradar en el cierre): marca el instante en que el
            # job DEJA de reintentar automáticamente — visibilidad operacional
            # explícita de que este índice ahora exige intervención manual
            # (POST /indice/firmar), no solo silencio en los logs del job.
            await audit.append(
                conn,
                tenant_slug=slug,
                service=_SERVICE,
                action="archive.indice_reconcile_agotado",
                object_type="expediente_indice",
                object_ref=row["expediente_code"],
                actor=str(SYSTEM_RECONCILER_ID),
                canal="system",
                payload={
                    "expediente_id": str(row["expediente_id"]),
                    "reconcile_intentos": intentos_tras_este,
                    "motivo": motivo,
                },
            )
        # AREA-07-03: el asiento de arriba deja constancia, pero nadie lo lee solo.
        # El aviso va DESPUÉS del commit (el correo no se puede deshacer) y es
        # best-effort: que no salga no revierte el estado `agotado`.
        await _avisar_indice_agotado(conn, slug, row)
        return "agotado"

    await repo.bump_intento(row["id"], proximo_at=proximo_at, ultimo_error=motivo, agotado=agotado)
    return "fallido"


_ASUNTO_INDICE_AGOTADO = "Índice electrónico sin sellar: requiere intervención"


def _cuerpo_indice_agotado() -> str:
    """Sin números de radicado, asuntos ni códigos de expediente: el correo sale de
    la institución (mismo criterio que el aviso de disposición vencida)."""
    return (
        "Un índice electrónico de expediente agotó los reintentos automáticos de "
        "sellado y sigue sin firmar. Un expediente con el índice sin firmar no puede "
        "transferirse.\n\n"
        "Puede revisarlo en Administración → Preservación, sección «Índices pendientes "
        "de firma», y reintentar el sellado desde allí una vez resuelta la causa."
    )


async def _avisar_indice_agotado(
    conn: asyncpg.Connection, slug: str, row: asyncpg.Record
) -> int:
    """Avisa a quien puede repararlo (los mismos permisos que `POST /indice/firmar` y
    el clearance del expediente). Devuelve cuántos avisos salieron; NUNCA lanza."""
    enviados = 0
    try:
        destinatarios = await ArchiveRepository(conn, slug).list_destinatarios_indice_agotado(
            row["expediente_id"]
        )
        for d in destinatarios:
            try:
                await notification_api.send(
                    recipient_email=d["email"],
                    subject=_ASUNTO_INDICE_AGOTADO,
                    body=_cuerpo_indice_agotado(),
                    tenant_slug=slug,
                )
                enviados += 1
            except notification_api.NotificationDeliveryError as exc:
                logger.warning(
                    "Aviso de índice agotado: no se pudo avisar en tenant=%s: %s", slug, exc
                )
    except Exception:  # noqa: BLE001 — best-effort: el aviso no revierte el estado.
        logger.warning(
            "Aviso de índice agotado: fallo resolviendo destinatarios tenant=%s", slug,
            exc_info=True,
        )
    return enviados


async def run_once() -> dict[str, int]:
    """Una barrida completa: por cada tenant activo, hasta
    `indice_reconciliation_batch_size` índices 'pendiente_firma' elegibles.
    Fallos por-tenant o por-índice quedan aislados (WARNING, no abortan el
    resto de la barrida)."""
    pool = get_pool()
    slugs = await list_active_tenants(pool)
    summary = {"pendientes_vistos": 0, "sellados": 0, "fallidos": 0, "agotados": 0}

    for slug in slugs:
        try:
            async with acquire_tenant(slug) as conn:
                # S3: forma de DOS claves (`pg_try_advisory_lock(k1, k2)`) —
                # `k1` es un namespace FIJO propio de este job (evita
                # colisionar con CUALQUIER OTRO usuario de advisory locks del
                # servicio, p. ej. `ArchiveRepository.link_radicado`, que usa
                # `hashtext(expediente_id)` de 32-bit en su propio espacio de
                # UN solo argumento); `k2` es `hashtext(slug)`. Con la forma
                # de UN argumento, dos slugs cuyo hashtext de 32-bit colisiona
                # comparten lock sin necesidad — con dos claves, esa colisión
                # solo puede ocurrir ENTRE slugs de este mismo job (mismo k1),
                # nunca contra otro subsistema. La colisión slug-vs-slug en
                # `k2` (32-bit) sigue siendo posible en teoría: en ese caso
                # esta barrida simplemente SALTA un tenant que no debía saltar
                # (mismo efecto que "otra instancia ya lo sostiene"), corregido
                # en la siguiente barrida — SIN impacto de correctitud, porque
                # la idempotencia real la garantiza `mark_signed WHERE estado
                # <> 'firmado'` (ver docstring del módulo), no este lock.
                got_lock = await conn.fetchval(
                    "SELECT pg_try_advisory_lock(hashtext('orpycamcp:archive:indice_reconcile'), "
                    "hashtext($1))",
                    slug,
                )
                if not got_lock:
                    logger.debug(
                        "Reconciliación del índice: tenant=%s ya está siendo procesado "
                        "por otra instancia, se omite esta barrida",
                        slug,
                    )
                    continue
                try:
                    rows = await IndexRepository(conn).list_pending_signature(
                        settings.indice_reconciliation_batch_size
                    )
                    for row in rows:
                        summary["pendientes_vistos"] += 1
                        try:
                            resultado = await _reconciliar_indice(conn, slug, row)
                        except Exception:
                            logger.warning(
                                "Fallo reconciliando indice_id=%s (expediente_id=%s) "
                                "tenant=%s — se omite este índice en esta barrida",
                                row["id"],
                                row["expediente_id"],
                                slug,
                                exc_info=True,
                            )
                            summary["fallidos"] += 1
                            continue
                        if resultado == "sellado":
                            summary["sellados"] += 1
                        elif resultado == "agotado":
                            summary["agotados"] += 1
                        else:
                            summary["fallidos"] += 1
                finally:
                    await conn.execute(
                        "SELECT pg_advisory_unlock(hashtext('orpycamcp:archive:indice_reconcile'), "
                        "hashtext($1))",
                        slug,
                    )
        except Exception:
            logger.warning(
                "Fallo en la barrida de reconciliación del índice para tenant=%s "
                "— se omite este tenant en esta barrida",
                slug,
                exc_info=True,
            )

    logger.info(
        "Reconciliación del sellado del índice completada: "
        "pendientes_vistos=%d sellados=%d fallidos=%d agotados=%d tenants=%d",
        summary["pendientes_vistos"],
        summary["sellados"],
        summary["fallidos"],
        summary["agotados"],
        len(slugs),
    )
    return summary


# ---------------------------------------------------------------------------
# Segunda fase — sellado del ACTA DE TRANSFERENCIA (H-H, E06/F4)
# ---------------------------------------------------------------------------
#
# Gemela de la fase del índice de arriba, para `transferencia_acta_firma`
# (migración 026) en vez de `expediente_indice`. Se mantiene como función
# INDEPENDIENTE (`run_once_actas`, no fusionada dentro de `run_once`) por dos
# motivos: (1) cadencia PROPIA y MENOR (ver
# `settings.acta_reconciliation_interval_seconds`, `archive/main.py` la agenda en
# un loop de fondo aparte) — el sellado del acta es aditivo (el acta ya es
# íntegra y su SHA está anclado en `audit_log` desde
# `TransferenciaService.recibir`), menos urgente que el índice; (2) preserva
# INTACTA la superficie de `run_once()` que ya cubren
# `tests/test_indice_reconciliation.py` (conteos exactos del summary,
# aislamiento por-tenant/por-índice) — fusionarlas habría obligado a
# namespacar las claves del summary o arriesgado alterar ese contrato ya
# probado. Advisory lock en un namespace DISTINTO
# (`orpycamcp:archive:acta_reconcile`) para no colisionar con la barrida del
# índice si ambos loops coincidieran en el mismo instante.


async def _reconciliar_acta(conn: asyncpg.Connection, slug: str, row: asyncpg.Record) -> str:
    """Intenta sellar UN acta 'pendiente_firma' (gemela de
    `_reconciliar_indice`). Devuelve 'sellado', 'fallido' (backoff
    programado) o 'agotado' (`reconcile_agotado=TRUE`, permanece
    'pendiente_firma' hasta reintento manual — NUNCA se inventa
    conformidad)."""
    repo = TransferenciaRepository(conn, slug)
    outcome = await signature_api.sign_as_system(
        tenant_slug=slug,
        payload_xml=row["acta_fuid_xml"],
        objeto_id=str(row["transferencia_id"]),
        indice_id=None,
        version=row["indice_version"] or 0,
        objeto_tipo="acta_transferencia",
    )

    if outcome.signed is not None:
        async with conn.transaction():
            affected = await repo.mark_acta_firmada(
                row["transferencia_id"],
                firma_id=outcome.signed.firma_id,
                xml_file_id=outcome.signed.firmado_file_id,
                xades_level=outcome.signed.xades_level,
                acreditado=outcome.signed.acreditado,
            )
            # Idempotencia real (gemela de `_reconciliar_indice`): `affected
            # == 0` -> otra conexión (otra instancia del job, o un reintento
            # manual concurrente vía POST /transferencias/{id}/acta/firmar)
            # ya firmó esta MISMA fila entre el listado y este UPDATE — NO se
            # escribe un asiento `archive.acta_firmada` fantasma.
            if affected:
                await audit.append(
                    conn,
                    tenant_slug=slug,
                    service=_SERVICE,
                    action="archive.acta_firmada",
                    object_type="transferencia_acta",
                    object_ref=str(row["transferencia_id"]),
                    actor=str(SYSTEM_RECONCILER_ID),
                    canal="system",
                    payload={
                        "transferencia_id": str(row["transferencia_id"]),
                        "firma_id": str(outcome.signed.firma_id),
                        "origen": "reconciliation",
                    },
                )
        return "sellado"

    intentos_tras_este = int(row["reconcile_intentos"]) + 1
    agotado = intentos_tras_este >= settings.indice_reconciliation_max_intentos
    motivo = "sello_ausente" if outcome.seal_absent else "sellado_xades_no_obtenido"
    proximo_at = (
        None
        if agotado
        else datetime.now(tz=UTC) + timedelta(seconds=_next_backoff_seconds(intentos_tras_este))
    )

    if agotado:
        async with conn.transaction():
            await repo.bump_acta_firma_intento(
                row["transferencia_id"], proximo_at=proximo_at, last_error=motivo, agotado=agotado
            )
            await audit.append(
                conn,
                tenant_slug=slug,
                service=_SERVICE,
                action="archive.acta_reconcile_agotado",
                object_type="transferencia_acta",
                object_ref=str(row["transferencia_id"]),
                actor=str(SYSTEM_RECONCILER_ID),
                canal="system",
                payload={
                    "transferencia_id": str(row["transferencia_id"]),
                    "reconcile_intentos": intentos_tras_este,
                    "motivo": motivo,
                },
            )
        return "agotado"

    await repo.bump_acta_firma_intento(
        row["transferencia_id"], proximo_at=proximo_at, last_error=motivo, agotado=agotado
    )
    return "fallido"


async def run_once_actas() -> dict[str, int]:
    """Una barrida completa de sellado de ACTAS 'pendiente_firma' (H-H,
    E06/F4) — gemela de `run_once()` (índice). Fallos por-tenant o por-acta
    quedan aislados (WARNING, no abortan el resto de la barrida)."""
    pool = get_pool()
    slugs = await list_active_tenants(pool)
    summary = {"pendientes_vistos": 0, "sellados": 0, "fallidos": 0, "agotados": 0}

    for slug in slugs:
        try:
            async with acquire_tenant(slug) as conn:
                got_lock = await conn.fetchval(
                    "SELECT pg_try_advisory_lock(hashtext('orpycamcp:archive:acta_reconcile'), "
                    "hashtext($1))",
                    slug,
                )
                if not got_lock:
                    logger.debug(
                        "Reconciliación del acta: tenant=%s ya está siendo procesado "
                        "por otra instancia, se omite esta barrida",
                        slug,
                    )
                    continue
                try:
                    rows = await TransferenciaRepository(conn, slug).list_acta_firmas_pendientes(
                        settings.indice_reconciliation_batch_size
                    )
                    for row in rows:
                        summary["pendientes_vistos"] += 1
                        try:
                            resultado = await _reconciliar_acta(conn, slug, row)
                        except Exception:
                            logger.warning(
                                "Fallo reconciliando acta de transferencia_id=%s tenant=%s "
                                "— se omite esta acta en esta barrida",
                                row["transferencia_id"],
                                slug,
                                exc_info=True,
                            )
                            summary["fallidos"] += 1
                            continue
                        if resultado == "sellado":
                            summary["sellados"] += 1
                        elif resultado == "agotado":
                            summary["agotados"] += 1
                        else:
                            summary["fallidos"] += 1
                finally:
                    await conn.execute(
                        "SELECT pg_advisory_unlock(hashtext('orpycamcp:archive:acta_reconcile'), "
                        "hashtext($1))",
                        slug,
                    )
        except Exception:
            logger.warning(
                "Fallo en la barrida de reconciliación del acta para tenant=%s "
                "— se omite este tenant en esta barrida",
                slug,
                exc_info=True,
            )

    logger.info(
        "Reconciliación del sellado del acta completada: "
        "pendientes_vistos=%d sellados=%d fallidos=%d agotados=%d tenants=%d",
        summary["pendientes_vistos"],
        summary["sellados"],
        summary["fallidos"],
        summary["agotados"],
        len(slugs),
    )
    return summary


# ---------------------------------------------------------------------------
# Tercera fase — petición del sello del cierre (ADR-050 §1)
# ---------------------------------------------------------------------------
#
# Converge los índices que quedaron 'firmado' sin que el sello del cierre se haya
# pedido (el disparo síncrono del cierre es best-effort: TRD sin retención
# resoluble, document no responde…). Independiente de `run_once()` (fase del
# SELLADO XAdES): `seal_request_*` es un eje de backoff aparte. Reutiliza
# `IndexService.sellar_expediente` (el MISMO método del cierre, con
# `origen="reconciliation"`); el sellado en la nube lo completa storage.


async def _reconciliar_seal_request(conn: asyncpg.Connection, slug: str, row: asyncpg.Record) -> str:
    """Pide el sello del cierre de UN índice 'firmado' que aún no lo tiene (ADR-050).
    Devuelve 'pedido', 'pendiente' (backoff programado) o 'agotado'."""
    return await IndexService(conn, slug).sellar_expediente(
        row["expediente_id"], row["id"], actor_id=None, origen="reconciliation"
    )


async def run_once_seal_request() -> dict[str, int]:
    """Una barrida: por cada tenant, hasta `indice_reconciliation_batch_size` índices
    'firmado' cuyo sello del cierre aún no se pidió (el disparo del cierre es
    best-effort). Fallos por tenant o por índice quedan aislados."""
    pool = get_pool()
    slugs = await list_tenants_conservacion(pool)
    summary = {"pendientes_vistos": 0, "pedidos": 0, "fallidos": 0, "agotados": 0}

    for slug in slugs:
        try:
            async with acquire_tenant(slug) as conn:
                # Namespace de advisory lock PROPIO (`seal_request`, distinto
                # de `indice_reconcile`/`acta_reconcile`) — esta fase puede
                # correr en el mismo ciclo que `run_once()` sin competir por
                # el mismo lock.
                got_lock = await conn.fetchval(
                    "SELECT pg_try_advisory_lock(hashtext('orpycamcp:archive:seal_request'), "
                    "hashtext($1))",
                    slug,
                )
                if not got_lock:
                    logger.debug(
                        "Petición de sellos: tenant=%s ya está siendo procesado "
                        "por otra instancia, se omite esta barrida",
                        slug,
                    )
                    continue
                try:
                    rows = await IndexRepository(conn).list_seal_request_pending(
                        settings.indice_reconciliation_batch_size
                    )
                    for row in rows:
                        summary["pendientes_vistos"] += 1
                        try:
                            resultado = await _reconciliar_seal_request(conn, slug, row)
                        except Exception:
                            logger.warning(
                                "Fallo pidiendo el sello indice_id=%s (expediente_id=%s) "
                                "tenant=%s — se omite este índice en esta barrida",
                                row["id"],
                                row["expediente_id"],
                                slug,
                                exc_info=True,
                            )
                            summary["fallidos"] += 1
                            continue
                        if resultado == "pedido":
                            summary["pedidos"] += 1
                        elif resultado == "agotado":
                            summary["agotados"] += 1
                        elif resultado != "omitido":
                            summary["fallidos"] += 1
                finally:
                    await conn.execute(
                        "SELECT pg_advisory_unlock(hashtext('orpycamcp:archive:seal_request'), "
                        "hashtext($1))",
                        slug,
                    )
        except Exception:
            logger.warning(
                "Fallo en la barrida de petición de sellos para tenant=%s "
                "— se omite este tenant en esta barrida",
                slug,
                exc_info=True,
            )

    logger.info(
        "Petición de sellos del cierre completada: "
        "pendientes_vistos=%d pedidos=%d fallidos=%d agotados=%d tenants=%d",
        summary["pendientes_vistos"],
        summary["pedidos"],
        summary["fallidos"],
        summary["agotados"],
        len(slugs),
    )
    return summary


# ---------------------------------------------------------------------------
# Cuarta fase — cableado WORM/Object-Lock del ACTA (E10 Inc.2 wiring)
# ---------------------------------------------------------------------------
#
# Converge las actas que quedaron 'firmado' (H-H, E06/F4) sin que su copia
# WORM en storage-service se haya confirmado todavía (el disparo síncrono tras
# el sellado, dentro de `TransferenciaService._sellar_acta_post_commit`, es
# best-effort y puede fallar por lo mismo que cualquier llamada HTTP:
# storage-service inalcanzable, PRESERVATION_ENABLED=false en ese instante,
# TRD sin retención resoluble). Gemela EXACTA de la tercera fase
# (`run_once_worm`, índice) para `transferencia_acta_firma` (migración 030)
# en vez de `expediente_indice` — fast-follow declarado en el diseño de
# Inc.1 ("Acta = generalizar"). Se agenda en el MISMO ciclo/cadencia que
# `run_once_actas` (`archive/main.py::_acta_reconciliation_loop`,
# `settings.acta_reconciliation_interval_seconds`) — mismo criterio que ató
# `run_once_worm` al ciclo del índice: tan estrechamente acoplada a "el acta
# ya quedó 'firmado'" que no amerita kill-switch/intervalo propio.
#
# Reutiliza `TransferenciaService.proteger_worm_acta` (el MISMO método que
# usa el disparo síncrono post-commit, con `origen="reconciliation"`) para no
# duplicar la derivación de retención TRD ni la marca atómica+asiento —
# `_reconciliar_worm_acta` es un adaptador delgado, mismo rol que
# `_reconciliar_worm` arriba.


async def _reconciliar_worm_acta(conn: asyncpg.Connection, slug: str, row: asyncpg.Record) -> str:
    """Intenta proteger bajo WORM UNA acta 'firmado' pendiente. Devuelve
    'protegido', 'fallido'/'pendiente' (backoff programado) o 'agotado'
    (`worm_reconcile_agotado=TRUE`, permanece sin proteger hasta
    intervención manual — NUNCA se inventa conformidad)."""
    service = TransferenciaService(conn, slug)
    return await service.proteger_worm_acta(
        row["transferencia_id"], actor_id=None, origen="reconciliation"
    )


async def run_once_actas_worm() -> dict[str, int]:
    """Una barrida completa: por cada tenant activo, hasta
    `indice_reconciliation_batch_size` actas 'firmado' sin proteger bajo
    WORM. Fallos por-tenant o por-acta quedan aislados (WARNING, no abortan
    el resto de la barrida) — mismo patrón que `run_once_worm`."""
    pool = get_pool()
    slugs = await list_tenants_conservacion(pool)
    summary = {"pendientes_vistos": 0, "protegidos": 0, "fallidos": 0, "agotados": 0}

    for slug in slugs:
        try:
            async with acquire_tenant(slug) as conn:
                # Namespace de advisory lock PROPIO (`acta_worm_reconcile`,
                # distinto de `indice_reconcile`/`acta_reconcile`/
                # `worm_reconcile`) — esta fase puede correr en el mismo ciclo
                # que `run_once_actas()` sin competir por el mismo lock.
                got_lock = await conn.fetchval(
                    "SELECT pg_try_advisory_lock(hashtext('orpycamcp:archive:acta_worm_reconcile'), "
                    "hashtext($1))",
                    slug,
                )
                if not got_lock:
                    logger.debug(
                        "Reconciliación WORM del acta: tenant=%s ya está siendo procesado "
                        "por otra instancia, se omite esta barrida",
                        slug,
                    )
                    continue
                try:
                    rows = await TransferenciaRepository(conn, slug).list_worm_pending_actas(
                        settings.indice_reconciliation_batch_size
                    )
                    for row in rows:
                        summary["pendientes_vistos"] += 1
                        try:
                            resultado = await _reconciliar_worm_acta(conn, slug, row)
                        except Exception:
                            logger.warning(
                                "Fallo reconciliando WORM acta de transferencia_id=%s "
                                "tenant=%s — se omite esta acta en esta barrida",
                                row["transferencia_id"],
                                slug,
                                exc_info=True,
                            )
                            summary["fallidos"] += 1
                            continue
                        if resultado == "protegido":
                            summary["protegidos"] += 1
                        elif resultado == "agotado":
                            summary["agotados"] += 1
                        else:
                            summary["fallidos"] += 1
                finally:
                    await conn.execute(
                        "SELECT pg_advisory_unlock(hashtext('orpycamcp:archive:acta_worm_reconcile'), "
                        "hashtext($1))",
                        slug,
                    )
        except Exception:
            logger.warning(
                "Fallo en la barrida de reconciliación WORM del acta para tenant=%s "
                "— se omite este tenant en esta barrida",
                slug,
                exc_info=True,
            )

    logger.info(
        "Reconciliación WORM del acta completada: "
        "pendientes_vistos=%d protegidos=%d fallidos=%d agotados=%d tenants=%d",
        summary["pendientes_vistos"],
        summary["protegidos"],
        summary["fallidos"],
        summary["agotados"],
        len(slugs),
    )
    return summary


# ---------------------------------------------------------------------------
# Backfill del origen de los vínculos legados (AREA-07-01)
# ---------------------------------------------------------------------------


async def run_once_origen_legado() -> dict[str, int]:
    """Una barrida: por cada tenant activo, completa productora/formato/tamaño de hasta
    `indice_reconciliation_batch_size` vínculos legados de expedientes ABIERTOS. Idempotente
    (`origen_completado_at`): cada vínculo se intenta una vez."""
    pool = get_pool()
    slugs = await list_active_tenants(pool)
    total = {"vistos": 0, "completados": 0, "sin_cambios": 0}
    for slug in slugs:
        try:
            async with acquire_tenant(slug) as conn:
                got_lock = await conn.fetchval(
                    "SELECT pg_try_advisory_lock(hashtext('orpycamcp:archive:origen_legado'), "
                    "hashtext($1))",
                    slug,
                )
                if not got_lock:
                    continue
                try:
                    resumen = await ArchiveService(conn, slug).completar_origen_legado(
                        settings.indice_reconciliation_batch_size
                    )
                    for k, v in resumen.items():
                        total[k] += v
                finally:
                    await conn.execute(
                        "SELECT pg_advisory_unlock(hashtext('orpycamcp:archive:origen_legado'), "
                        "hashtext($1))",
                        slug,
                    )
        except Exception:
            logger.warning(
                "Fallo en el backfill del origen de vínculos para tenant=%s "
                "— se omite este tenant en esta barrida",
                slug,
                exc_info=True,
            )
    return total


# ---------------------------------------------------------------------------
# WORM de las firmas PERSONALES del acta (AREA-07-10)
# ---------------------------------------------------------------------------
#
# Gemela de `run_once_actas_worm` para `transferencia_acta_firma_personal_worm` (migración
# 057): lo que `firmar_personal` no pudo proteger post-commit (storage caído, retención TRD sin
# resolver) se repite con backoff. Reutiliza `proteger_worm_firma_personal`.


async def run_once_firmas_personales_worm() -> dict[str, int]:
    pool = get_pool()
    slugs = await list_tenants_conservacion(pool)
    summary = {"pendientes_vistos": 0, "protegidos": 0, "fallidos": 0, "agotados": 0}

    for slug in slugs:
        try:
            async with acquire_tenant(slug) as conn:
                got_lock = await conn.fetchval(
                    "SELECT pg_try_advisory_lock(hashtext('orpycamcp:archive:firma_personal_worm'), "
                    "hashtext($1))",
                    slug,
                )
                if not got_lock:
                    continue
                try:
                    rows = await TransferenciaRepository(conn, slug).list_firma_personal_worm_pending(
                        settings.indice_reconciliation_batch_size
                    )
                    service = TransferenciaService(conn, slug)
                    for row in rows:
                        summary["pendientes_vistos"] += 1
                        resultado = await service.proteger_worm_firma_personal(
                            row["firma_personal_id"], actor_id=None, origen="reconciliation"
                        )
                        if resultado == "protegido":
                            summary["protegidos"] += 1
                        elif resultado == "agotado":
                            summary["agotados"] += 1
                        else:
                            summary["fallidos"] += 1
                finally:
                    await conn.execute(
                        "SELECT pg_advisory_unlock(hashtext('orpycamcp:archive:firma_personal_worm'), "
                        "hashtext($1))",
                        slug,
                    )
            # Constancias de «firma inobtenible» (migración 061): sello y firma personal del
            # declarante, mismo ciclo y mismo tipo de reintento. Lock con namespace propio.
            async with acquire_tenant(slug) as conn:
                got_lock_exc = await conn.fetchval(
                    "SELECT pg_try_advisory_lock(hashtext('orpycamcp:archive:firma_excepcion_worm'), "
                    "hashtext($1))",
                    slug,
                )
                if not got_lock_exc:
                    continue
                try:
                    repo = TransferenciaRepository(conn, slug)
                    service = TransferenciaService(conn, slug)
                    rows = await repo.list_firma_excepcion_worm_pending(
                        settings.indice_reconciliation_batch_size
                    )
                    for row in rows:
                        summary["pendientes_vistos"] += 1
                        resultado = await service.proteger_worm_firma_excepcion(
                            row["excepcion_id"],
                            row["artefacto"],
                            actor_id=None,
                            origen="reconciliation",
                        )
                        if resultado == "protegido":
                            summary["protegidos"] += 1
                        elif resultado == "agotado":
                            summary["agotados"] += 1
                        else:
                            summary["fallidos"] += 1
                    # Revocaciones de la constancia (migración 062): mismo ciclo y mismo lock.
                    # De esta barrida depende que una constancia se pueda RE-DECLARAR: el
                    # trigger exige la revocación sellada y protegida.
                    rows_rev = await repo.list_firma_excepcion_worm_pending(
                        settings.indice_reconciliation_batch_size, acto="revocacion"
                    )
                    for row in rows_rev:
                        summary["pendientes_vistos"] += 1
                        resultado = await service.proteger_worm_revocacion(
                            row["revocacion_id"],
                            row["artefacto"],
                            actor_id=None,
                            origen="reconciliation",
                        )
                        if resultado == "protegido":
                            summary["protegidos"] += 1
                        elif resultado == "agotado":
                            summary["agotados"] += 1
                        else:
                            summary["fallidos"] += 1
                    # Sobres de revelación huérfanos (064): el sobre se subió pero la fila nunca lo
                    # referenció y la purga inmediata falló.
                    barrido = await service.purgar_sobres_huerfanos(
                        limite=settings.indice_reconciliation_batch_size
                    )
                    if barrido["purgados"]:
                        summary["sobres_huerfanos_purgados"] = (
                            summary.get("sobres_huerfanos_purgados", 0) + barrido["purgados"]
                        )
                finally:
                    await conn.execute(
                        "SELECT pg_advisory_unlock(hashtext('orpycamcp:archive:firma_excepcion_worm'), "
                        "hashtext($1))",
                        slug,
                    )
        except Exception:
            logger.warning(
                "Fallo en la barrida WORM de las firmas personales para tenant=%s "
                "— se omite este tenant en esta barrida",
                slug,
                exc_info=True,
            )
    return summary


# ---------------------------------------------------------------------------
# Evento PREMIS del fixity-check de la recepción (AREA-07-05)
# ---------------------------------------------------------------------------
#
# `recibir()` registra el evento en storage-service post-commit y best-effort; esta fase lo
# repite con backoff cuando falló (storage caído en ese instante). Mismo ciclo/cadencia que el
# WORM del acta. Reutiliza `TransferenciaService.registrar_fixity_premis`, el MISMO método del
# disparo síncrono, así que no duplica la lógica de reintento ni la idempotencia (`dedup_key`).


async def run_once_fixity_premis() -> dict[str, int]:
    """Una barrida: por cada tenant activo, hasta `indice_reconciliation_batch_size`
    recepciones con el evento PREMIS del fixity-check sin confirmar."""
    pool = get_pool()
    slugs = await list_tenants_conservacion(pool)
    summary = {"pendientes_vistos": 0, "registrados": 0, "fallidos": 0, "agotados": 0}

    for slug in slugs:
        try:
            async with acquire_tenant(slug) as conn:
                got_lock = await conn.fetchval(
                    "SELECT pg_try_advisory_lock(hashtext('orpycamcp:archive:fixity_premis'), "
                    "hashtext($1))",
                    slug,
                )
                if not got_lock:
                    continue
                try:
                    rows = await TransferenciaRepository(conn, slug).list_fixity_premis_pending(
                        settings.indice_reconciliation_batch_size
                    )
                    service = TransferenciaService(conn, slug)
                    for row in rows:
                        summary["pendientes_vistos"] += 1
                        resultado = await service.registrar_fixity_premis(
                            row["transferencia_id"], origen="reconciliation"
                        )
                        if resultado == "registrado":
                            summary["registrados"] += 1
                        elif resultado == "agotado":
                            summary["agotados"] += 1
                        else:
                            summary["fallidos"] += 1
                finally:
                    await conn.execute(
                        "SELECT pg_advisory_unlock(hashtext('orpycamcp:archive:fixity_premis'), "
                        "hashtext($1))",
                        slug,
                    )
        except Exception:
            logger.warning(
                "Fallo en la barrida del evento PREMIS de fixity para tenant=%s "
                "— se omite este tenant en esta barrida",
                slug,
                exc_info=True,
            )
    return summary


# ---------------------------------------------------------------------------
# WORM del ACTA DE ELIMINACIÓN (AREA-06-02)
# ---------------------------------------------------------------------------
#
# Gemela de `run_once_actas_worm` para el acta del lote de eliminación
# (RF-TRD-07, fase 4). Existía el índice parcial
# `ix_eliminacion_acta_firma_worm_pendiente` (migración 050) y NINGÚN consumidor:
# el cableado era de un solo intento y un fallo del almacén dejaba el acta sin
# candado para siempre. Ahora `ejecutar_lote_eliminacion` exige el candado antes
# de destruir, así que esta barrida es lo que desbloquea la ejecución sin
# intervención manual. Mismo ciclo/cadencia que `run_once_actas_worm`.


async def _reconciliar_worm_acta_eliminacion(
    conn: asyncpg.Connection, slug: str, row: asyncpg.Record
) -> str:
    """Intenta proteger bajo WORM UN acta de eliminación 'firmado' pendiente.
    Delgado a propósito: reutiliza el MISMO método del disparo síncrono, con la
    atribución de sistema (`SYSTEM_RECONCILER_ID`)."""
    service = ArchiveService(conn, slug)
    return await service._proteger_worm_acta_eliminacion(
        row["lote_id"], actor=SYSTEM_RECONCILER_ID
    )


async def run_once_actas_eliminacion_worm() -> dict[str, int]:
    """Una barrida completa: por cada tenant activo, hasta
    `indice_reconciliation_batch_size` actas de eliminación 'firmado' sin
    proteger bajo WORM. Fallos por-tenant o por-acta quedan aislados."""
    pool = get_pool()
    slugs = await list_tenants_conservacion(pool)
    summary = {"pendientes_vistos": 0, "protegidos": 0, "fallidos": 0, "agotados": 0}

    for slug in slugs:
        try:
            async with acquire_tenant(slug) as conn:
                got_lock = await conn.fetchval(
                    "SELECT pg_try_advisory_lock("
                    "hashtext('orpycamcp:archive:acta_eliminacion_worm_reconcile'), "
                    "hashtext($1))",
                    slug,
                )
                if not got_lock:
                    logger.debug(
                        "Reconciliación WORM del acta de eliminación: tenant=%s ya está "
                        "siendo procesado por otra instancia, se omite esta barrida",
                        slug,
                    )
                    continue
                try:
                    rows = await ArchiveRepository(
                        conn, slug
                    ).list_worm_pending_actas_eliminacion(
                        settings.indice_reconciliation_batch_size
                    )
                    for row in rows:
                        summary["pendientes_vistos"] += 1
                        try:
                            resultado = await _reconciliar_worm_acta_eliminacion(
                                conn, slug, row
                            )
                        except Exception:
                            logger.warning(
                                "Fallo reconciliando WORM del acta de eliminación "
                                "lote_id=%s tenant=%s — se omite en esta barrida",
                                row["lote_id"],
                                slug,
                                exc_info=True,
                            )
                            summary["fallidos"] += 1
                            continue
                        if resultado == "protegido":
                            summary["protegidos"] += 1
                        elif resultado == "agotado":
                            summary["agotados"] += 1
                        else:
                            summary["fallidos"] += 1
                finally:
                    await conn.execute(
                        "SELECT pg_advisory_unlock("
                        "hashtext('orpycamcp:archive:acta_eliminacion_worm_reconcile'), "
                        "hashtext($1))",
                        slug,
                    )
        except Exception:
            logger.warning(
                "Fallo en la barrida de reconciliación WORM del acta de eliminación "
                "para tenant=%s — se omite este tenant en esta barrida",
                slug,
                exc_info=True,
            )

    logger.info(
        "Reconciliación WORM del acta de eliminación completada: "
        "pendientes_vistos=%d protegidos=%d fallidos=%d agotados=%d tenants=%d",
        summary["pendientes_vistos"],
        summary["protegidos"],
        summary["fallidos"],
        summary["agotados"],
        len(slugs),
    )
    return summary


# ---------------------------------------------------------------------------
# Quinta fase — renovación de retención WORM para series de disposición
# Conservación Total (E10 debt)
# ---------------------------------------------------------------------------
#
# Objetos bajo Object-Lock COMPLIANCE (Increment A/Inc.1/Inc.2 wiring) llevan
# `retain_until = fecha_inicio + retención TOTAL de la TRD`. Para series de
# disposición Conservación Total (CT) el documento debe conservarse PARA
# SIEMPRE, pero el lock COMPLIANCE VENCE en esa fecha -- esta fase EXTIENDE
# `retain_until` (ventana rodante `now() + total_TRD`, NUNCA una fecha
# lejana/9999) antes de que expire, para el acta de transferencia y las firmas
# personales del acta (espejo local en `transferencia_acta_firma` y sus tablas
# hermanas). El sello del cierre del expediente se renueva aparte
# (`run_once_seal_renovacion`). Piggyback en el MISMO ciclo/cadencia que la 3ra
# fase (`_indice_reconciliation_loop` en `archive/main.py`) y reutiliza
# `indice_reconciliation_max_intentos`/`backoff_base_seconds`/`cap_seconds`/
# `batch_size`.
#
# Fail-closed por construcción (`CT_DISPOSITION_CODES`, ver
# `archive/core/disposition.py`): el filtro CT vive EN LA CONSULTA SQL de
# `list_worm_renovacion_pending` -- una serie E/S/M jamás entra al resultado,
# sin importar cuán próxima esté a vencer (expiran y se disponen
# legítimamente, renovarlas sería incorrecto).


async def _reconciliar_worm_renovacion_acta(
    conn: asyncpg.Connection, slug: str, row: asyncpg.Record
) -> str:
    """Intenta renovar la retención WORM de UNA acta CT próxima a vencer."""
    service = TransferenciaService(conn, slug)
    return await service.renovar_worm_acta(
        row["transferencia_id"],
        row["expediente_id"],
        intentos_previos=int(row["worm_renovacion_intentos"]),
    )


async def _reconciliar_worm_renovacion_firma_personal(
    conn: asyncpg.Connection, slug: str, row: asyncpg.Record
) -> str:
    """Renueva la retención WORM del XML de UNA firma personal del acta (E10 debt,
    AREA-07-10) -- gemela de `_reconciliar_worm_renovacion_acta`."""
    service = TransferenciaService(conn, slug)
    return await service.renovar_worm_firma_personal(
        row["firma_personal_id"],
        row["transferencia_id"],
        row["expediente_id"],
        row["rol"],
        intentos_previos=int(row["worm_renovacion_intentos"]),
    )


async def run_once_worm_renovacion() -> dict[str, int]:
    """Una barrida completa: por cada tenant activo, renueva hasta
    `indice_reconciliation_batch_size` actas y firmas personales de series CT
    próximas a vencer (`worm_renovacion_ventana_dias`). Fallos por-tenant o
    por-artefacto quedan aislados (WARNING, no abortan el resto de la barrida).

    Un advisory lock POR TENANT y artefacto (`worm_renovacion_acta`/
    `worm_renovacion_firma_personal`): son artefactos independientes, no deben
    serializarse entre sí; cada uno SÍ se serializa contra otra instancia de ESTA
    MISMA fase vía su propio lock."""
    pool = get_pool()
    slugs = await list_tenants_conservacion(pool)
    summary = {"pendientes_vistos": 0, "renovados": 0, "fallidos": 0, "agotados": 0}
    ct_codes = list(CT_DISPOSITION_CODES)

    for slug in slugs:
        try:
            async with acquire_tenant(slug) as conn:
                got_lock_acta = await conn.fetchval(
                    "SELECT pg_try_advisory_lock("
                    "hashtext('orpycamcp:archive:worm_renovacion_acta'), hashtext($1))",
                    slug,
                )
                if got_lock_acta:
                    try:
                        rows = await TransferenciaRepository(
                            conn, slug
                        ).list_worm_renovacion_pending(
                            ventana_dias=settings.worm_renovacion_ventana_dias,
                            ct_codes=ct_codes,
                            limit=settings.indice_reconciliation_batch_size,
                        )
                        for row in rows:
                            summary["pendientes_vistos"] += 1
                            try:
                                resultado = await _reconciliar_worm_renovacion_acta(
                                    conn, slug, row
                                )
                            except Exception:
                                logger.warning(
                                    "Fallo renovando retención WORM transferencia_id=%s "
                                    "(expediente_id=%s) tenant=%s — se omite en esta barrida",
                                    row["transferencia_id"],
                                    row["expediente_id"],
                                    slug,
                                    exc_info=True,
                                )
                                summary["fallidos"] += 1
                                continue
                            if resultado == "renovado":
                                summary["renovados"] += 1
                            elif resultado == "agotado":
                                summary["agotados"] += 1
                            else:
                                summary["fallidos"] += 1
                    finally:
                        await conn.execute(
                            "SELECT pg_advisory_unlock("
                            "hashtext('orpycamcp:archive:worm_renovacion_acta'), "
                            "hashtext($1))",
                            slug,
                        )
                else:
                    logger.debug(
                        "Renovación WORM del acta: tenant=%s ya está siendo procesado "
                        "por otra instancia, se omite esta barrida",
                        slug,
                    )

                # Firmas PERSONALES del acta (E10 debt, AREA-07-10): lock con namespace propio,
                # independiente del del sello institucional (artefactos distintos).
                got_lock_firma_personal = await conn.fetchval(
                    "SELECT pg_try_advisory_lock("
                    "hashtext('orpycamcp:archive:worm_renovacion_firma_personal'), "
                    "hashtext($1))",
                    slug,
                )
                if got_lock_firma_personal:
                    try:
                        rows = await TransferenciaRepository(
                            conn, slug
                        ).list_firma_personal_renovacion_pending(
                            ventana_dias=settings.worm_renovacion_ventana_dias,
                            ct_codes=ct_codes,
                            limit=settings.indice_reconciliation_batch_size,
                        )
                        for row in rows:
                            summary["pendientes_vistos"] += 1
                            try:
                                resultado = await _reconciliar_worm_renovacion_firma_personal(
                                    conn, slug, row
                                )
                            except Exception:
                                logger.warning(
                                    "Fallo renovando retención WORM firma_personal_id=%s "
                                    "(expediente_id=%s) tenant=%s — se omite en esta barrida",
                                    row["firma_personal_id"],
                                    row["expediente_id"],
                                    slug,
                                    exc_info=True,
                                )
                                summary["fallidos"] += 1
                                continue
                            if resultado == "renovado":
                                summary["renovados"] += 1
                            elif resultado == "agotado":
                                summary["agotados"] += 1
                            else:
                                summary["fallidos"] += 1
                    finally:
                        await conn.execute(
                            "SELECT pg_advisory_unlock("
                            "hashtext('orpycamcp:archive:worm_renovacion_firma_personal'), "
                            "hashtext($1))",
                            slug,
                        )
                else:
                    logger.debug(
                        "Renovación WORM de firmas personales: tenant=%s ya está siendo "
                        "procesado por otra instancia, se omite esta barrida",
                        slug,
                    )
                # Constancias de «firma inobtenible» (migración 061): lock propio; sello y
                # firma personal del declarante, un `tipo` de storage por rol y artefacto.
                got_lock_exc = await conn.fetchval(
                    "SELECT pg_try_advisory_lock("
                    "hashtext('orpycamcp:archive:worm_renovacion_firma_excepcion'), "
                    "hashtext($1))",
                    slug,
                )
                if got_lock_exc:
                    try:
                        repo_exc = TransferenciaRepository(conn, slug)
                        # Constancia y revocación comparten ciclo: se barren las dos listas con
                        # el mismo código, cambiando solo la clave de la fila y el método.
                        for acto, clave, renovar in (
                            ("excepcion", "excepcion_id", "renovar_worm_firma_excepcion"),
                            ("revocacion", "revocacion_id", "renovar_worm_revocacion"),
                        ):
                            rows = await repo_exc.list_firma_excepcion_renovacion_pending(
                                ventana_dias=settings.worm_renovacion_ventana_dias,
                                ct_codes=ct_codes,
                                limit=settings.indice_reconciliation_batch_size,
                                acto=acto,
                            )
                            for row in rows:
                                summary["pendientes_vistos"] += 1
                                try:
                                    resultado = await getattr(
                                        TransferenciaService(conn, slug), renovar
                                    )(
                                        row[clave],
                                        row["artefacto"],
                                        row["transferencia_id"],
                                        row["expediente_id"],
                                        row["rol"],
                                        intentos_previos=int(row["worm_renovacion_intentos"]),
                                        firmado_file_id=row["firmado_file_id"],
                                    )
                                except Exception:
                                    logger.warning(
                                        "Fallo renovando retención WORM %s=%s artefacto=%s "
                                        "(expediente_id=%s) tenant=%s — se omite en esta barrida",
                                        clave,
                                        row[clave],
                                        row["artefacto"],
                                        row["expediente_id"],
                                        slug,
                                        exc_info=True,
                                    )
                                    summary["fallidos"] += 1
                                    continue
                                if resultado == "renovado":
                                    summary["renovados"] += 1
                                elif resultado == "agotado":
                                    summary["agotados"] += 1
                                else:
                                    summary["fallidos"] += 1
                    finally:
                        await conn.execute(
                            "SELECT pg_advisory_unlock("
                            "hashtext('orpycamcp:archive:worm_renovacion_firma_excepcion'), "
                            "hashtext($1))",
                            slug,
                        )
        except Exception:
            logger.warning(
                "Fallo en la barrida de renovación de retención WORM para tenant=%s "
                "— se omite este tenant en esta barrida",
                slug,
                exc_info=True,
            )

    logger.info(
        "Renovación de retención WORM (series CT) completada: "
        "pendientes_vistos=%d renovados=%d fallidos=%d agotados=%d tenants=%d",
        summary["pendientes_vistos"],
        summary["renovados"],
        summary["fallidos"],
        summary["agotados"],
        len(slugs),
    )
    return summary


# ---------------------------------------------------------------------------
# Renovación del sello del cierre para series CT (ADR-050)
# ---------------------------------------------------------------------------
#
# storage lista los sellos que vencen dentro de la ventana; archive, dueño de la
# TRD, decide cuáles son de conservación total y los renueva (ventana rodante
# `now() + total_TRD`).


async def run_once_seal_renovacion() -> dict[str, int]:
    """Renueva los sellos del cierre de expedientes de conservación total que vencen
    dentro de `worm_renovacion_ventana_dias` (ventana rodante desde hoy, ADR-050).
    Sin backoff propio: un fallo se reintenta en la pasada siguiente, y la ventana
    es de semanas."""
    pool = get_pool()
    slugs = await list_tenants_conservacion(pool)
    summary = {"vistos": 0, "renovados": 0, "fallidos": 0}
    ct_codes = list(CT_DISPOSITION_CODES)
    from storage import api as storage_api

    for slug in slugs:
        try:
            sellos = await storage_api.list_seals_expiring(
                tenant_slug=slug,
                owner_type="expediente",
                within_days=settings.worm_renovacion_ventana_dias,
                limit=settings.indice_reconciliation_batch_size,
            )
            if not sellos:
                continue
            async with acquire_tenant(slug) as conn:
                ct = await IndexRepository(conn).ct_expedientes(
                    [s["owner_id"] for s in sellos], ct_codes
                )
                for sello in sellos:
                    if sello["owner_id"] not in ct:
                        continue  # E/S/M vencen y se disponen: no se renuevan
                    summary["vistos"] += 1
                    try:
                        if await IndexService(conn, slug).renovar_sello(
                            sello["id"], uuid.UUID(sello["owner_id"])
                        ):
                            summary["renovados"] += 1
                    except Exception:
                        logger.warning(
                            "No se pudo renovar el sello %s (expediente %s) tenant=%s",
                            sello["id"],
                            sello["owner_id"],
                            slug,
                            exc_info=True,
                        )
                        summary["fallidos"] += 1
        except Exception:
            logger.warning("Fallo renovando sellos de tenant=%s", slug, exc_info=True)
    return summary


async def run_once_valoracion_holds() -> dict[str, int]:
    """Fase 12 (C-5 / C7, ADR-043): aplica la valoración de la TVD a los expedientes de fondo
    acumulado cuyo hold `valoracion_pendiente` ya tiene valoración registrada y aún no se aplicó.

    Orden conservador por expediente (ver `ValoracionService.aplicar_expediente`): CT fija la
    retención y DESPUÉS levanta el hold; E/S/M solo levanta. Espera (sin consumir intentos) mientras
    quede un artefacto de contenido por proteger. Con backoff y `agotada` al agotar los intentos.
    Recorre entidades `active` y `suspended`: levantar un hold es CONSERVACIÓN (ADR-035 §8), no
    operación."""
    pool = get_pool()
    slugs = await list_tenants_conservacion(pool)
    summary = {"vistos": 0, "aplicadas": 0, "esperando": 0, "pendientes": 0, "agotadas": 0}
    for slug in slugs:
        try:
            async with acquire_tenant(slug) as conn:
                got_lock = await conn.fetchval(
                    "SELECT pg_try_advisory_lock(hashtext('orpycamcp:archive:valoracion_holds'), "
                    "hashtext($1))",
                    slug,
                )
                if not got_lock:
                    continue
                try:
                    parcial = await ValoracionService(conn, slug).barrer(
                        settings.valoracion_hold_batch_size
                    )
                    for k, v in parcial.items():
                        summary[k] += v
                finally:
                    await conn.execute(
                        "SELECT pg_advisory_unlock(hashtext('orpycamcp:archive:valoracion_holds'), "
                        "hashtext($1))",
                        slug,
                    )
        except Exception:
            logger.warning(
                "Fallo en la barrida de valoración de holds para tenant=%s", slug, exc_info=True
            )
    logger.info(
        "Valoración de holds completada: vistos=%d aplicadas=%d esperando=%d pendientes=%d "
        "agotadas=%d tenants=%d",
        summary["vistos"],
        summary["aplicadas"],
        summary["esperando"],
        summary["pendientes"],
        summary["agotadas"],
        len(slugs),
    )
    return summary


# ---------------------------------------------------------------------------
# Standalone entry point
# ---------------------------------------------------------------------------


async def _main() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )
    await create_pool(
        settings.database_url_asyncpg,
        min_size=settings.db_pool_min_size,
        max_size=settings.db_pool_max_size,
        command_timeout=settings.db_command_timeout,
    )
    try:
        await run_once()
        await run_once_actas()
        await run_once_seal_request()
        await run_once_actas_worm()
        await run_once_actas_eliminacion_worm()
        await run_once_worm_renovacion()
        await run_once_seal_renovacion()
        await run_once_valoracion_holds()
        await run_once_origen_legado()
        await run_once_firmas_personales_worm()
        await run_once_fixity_premis()
    finally:
        await close_pool()


if __name__ == "__main__":
    asyncio.run(_main())
