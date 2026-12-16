# OrpycaMCP — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
# Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
# Contacto: aurigadl@gmail.com
#
# Software libre: este archivo se distribuye bajo la Licencia Pública General
# Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
# conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
# SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.

"""Barrido de fondo de document-service (AREA-09-14 / AREA-09-15).

Una pasada por TODOS los tenants activos que, por cada uno:

1. reintenta la purga de los binarios huérfanos de importaciones fallidas que storage
   no pudo borrar en el momento (`import_binario_huerfano`), y borra del disco los
   blobs que ninguna fila de `files` nombra (`storage_api.purge_unreferenced_blobs`,
   ADR-050);
2. reanuda los lotes de radicados `pending`/`processing` que nadie está procesando
   (el servicio se reinició a media carga): el advisory lock por lote evita el doble
   procesamiento entre réplicas, y cada ítem es idempotente (sin doble numeración);
3. retira los lotes completados sin errores más antiguos que la retención;
4. purga los eventos del bus ya confirmados y más viejos que su retención
   (`events.purgar`, ADR-049) y los dead-letters ya resueltos o descartados
   (`dead_letter.purgar_terminales`, ADR-049 §4);
5. aplica los callbacks postales que quedaron en cola con la entidad suspendida
   (antes de ADR-047; desde entonces no se encola ninguno).

Un fallo en un tenant (o en una fase) se registra y no frena a los demás; la
siguiente pasada lo reintenta. Corre al arrancar (tras un breve retraso) y cada
`barrido_intervalo_segundos`.
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
from typing import Any

import asyncpg
from fastapi import HTTPException
from orpycamcp_common import audit, events
from orpycamcp_common.database import acquire_tenant, get_pool
from orpycamcp_common.request_log import canal_de_fondo
from pydantic import ValidationError

from docuboto.config import document as settings
from docuboto.core import dead_letter
from document.repositories.postal_repository import PostalRepository
from document.schemas.postal import PostalCallbackPayload
from document.services.batch_service import BatchService
from document.services.import_huerfanos_service import ImportHuerfanosService
from document.services.postal_service import PostalService
from storage import api as storage_api
from tenant import api as tenant_api

logger = logging.getLogger(__name__)

# Una réplica a la vez por tenant en la fase de purga (su cola no es por-fila lockeada).
_ESPACIO_LOCK_PURGA = 0x50555247  # "PURG"
# Idem para el drenaje de callbacks postales diferidos: el orden de aplicación importa
# (máquina de estados), así que dos réplicas no pueden drenar a la vez.
_ESPACIO_LOCK_POSTAL = 0x50435342  # "PCSB"
#: Filas que se atienden por tenant y por pasada.
_LOTE_DIFERIDOS = 100


async def tenants_activos(pool: asyncpg.Pool) -> list[str]:
    async with pool.acquire() as conn:
        rows = await conn.fetch(
            "SELECT slug FROM public.tenants "
        )
    return [r["slug"] for r in rows]


async def _descartar_diferido(
    conn: asyncpg.Connection,
    repo: PostalRepository,
    slug: str,
    fila: asyncpg.Record,
    *,
    resultado: str,
    extra: dict[str, Any],
) -> None:
    """Cierra una fila diferida como `descartado` y lo asienta; quien llama abre la tx."""
    await repo.cerrar_diferido(fila["id"], estado="descartado", resultado=resultado)
    await audit.append(
        conn,
        tenant_slug=slug,
        service="document-service",
        action="document.envio_callback_diferido_descartado",
        object_type="postal_shipment",
        object_ref=fila["guia"],
        actor=f"postal:{fila['operador']}",
        payload={
            "event_id": fila["event_id"],
            "diferido_id": str(fila["id"]),
            "motivo": resultado,
            **extra,
        },
        canal="system",
    )


async def drenar_callbacks_diferidos(conn: asyncpg.Connection, slug: str) -> int:
    """Aplica, EN ORDEN DE RECEPCIÓN, los callbacks postales que llegaron con la entidad
    suspendida (B10, ADR-035 §7). Devuelve cuántos quedaron cerrados (procesados o descartados).

    Solo se llama para tenants activos: reactivar la entidad es lo que dispara el drenaje.
    No se vuelve a verificar el HMAC: el secreto pudo rotar durante la suspensión y la
    verificación ya quedó asentada al recibir; en su lugar se coteja `sha256(cuerpo)` con la
    huella guardada al recibir (una fila reescrita después no se aplica). Cada fila va en su
    propia transacción (aplicación + cierre + asientos, todo o nada). Un 4xx determinista (la
    guía ya no existe) o una huella que no casa descarta la fila con asiento; un error
    transitorio la deja pendiente y corta el lote para no saltarse el orden, pero solo hasta
    `postal_diferido_max_intentos`: pasado el tope se descarta con asiento y WARNING y el
    drenaje SIGUE con la siguiente (una fila envenenada no bloquea la cola del tenant).

    Riesgo aceptado: si tras reactivar entra un callback en vivo antes que uno diferido más
    viejo, la máquina de estados impide retroceder y el viejo queda `recorded_no_change`.
    """
    if not await conn.fetchval(
        "SELECT pg_try_advisory_lock($1::int, hashtext(current_schema()))", _ESPACIO_LOCK_POSTAL
    ):
        return 0
    cerrados = 0
    try:
        repo = PostalRepository(conn)
        svc = PostalService(conn, tenant_slug=slug)
        for _ in range(_LOTE_DIFERIDOS):
            fila = None
            try:
                async with conn.transaction():
                    fila = await repo.siguiente_diferido()
                    if fila is None:
                        break
                    fila_id = fila["id"]
                    actor = f"postal:{fila['operador']}"
                    cuerpo = bytes(fila["cuerpo"])
                    if hashlib.sha256(cuerpo).hexdigest() != fila["cuerpo_sha256"]:
                        # Defensa en profundidad: lo que se aplicaría ya no es lo que se autenticó.
                        logger.warning(
                            "barrido: diferido %s tenant=%s con huella que no casa; descartado",
                            fila_id,
                            slug,
                        )
                        await _descartar_diferido(
                            conn, repo, slug, fila, resultado="huella_no_coincide", extra={}
                        )
                    else:
                        try:
                            payload = PostalCallbackPayload.model_validate_json(cuerpo)
                            res = await svc.aplicar_autenticado(
                                payload,
                                actor=actor,
                                ocurrido_at=fila["recibido_at"],
                                diferido_id=fila_id,
                            )
                            await repo.cerrar_diferido(fila_id, estado="procesado", resultado=res.status)
                        except (HTTPException, ValidationError) as exc:
                            # Determinista: reintentarlo no lo arregla. Queda descartado y asentado.
                            codigo = exc.status_code if isinstance(exc, HTTPException) else 422
                            resultado = "envio_no_encontrado" if codigo == 404 else "no_aplicable"
                            await _descartar_diferido(
                                conn, repo, slug, fila, resultado=resultado, extra={"http": codigo}
                            )
                cerrados += 1
            except asyncpg.UndefinedTableError:
                raise
            except Exception as exc:
                logger.exception("barrido: drenaje de callback postal falló en tenant=%s", slug)
                if fila is None:
                    break
                try:
                    intentos = await repo.fallo_diferido(fila["id"], f"{type(exc).__name__}: {exc}")
                    if intentos >= settings.postal_diferido_max_intentos:
                        logger.warning(
                            "barrido: diferido %s tenant=%s descartado tras %d intentos",
                            fila["id"],
                            slug,
                            intentos,
                        )
                        async with conn.transaction():
                            await _descartar_diferido(
                                conn,
                                repo,
                                slug,
                                fila,
                                resultado="error_persistente",
                                extra={"intentos": intentos, "ultimo_error": type(exc).__name__},
                            )
                        cerrados += 1
                        continue  # no bloquea las filas siguientes
                except Exception:
                    logger.exception("barrido: no se pudo anotar el fallo del diferido %s", fila["id"])
                break
    finally:
        await conn.fetchval(
            "SELECT pg_advisory_unlock($1::int, hashtext(current_schema()))", _ESPACIO_LOCK_POSTAL
        )
    return cerrados


async def barrer_tenant(slug: str) -> dict[str, int]:
    """Las cinco fases sobre un tenant. Cada una aislada de las otras."""
    resumen = {
        "huerfanos": 0,
        "blobs_huerfanos": 0,
        "lotes_reanudados": 0,
        "lotes_retirados": 0,
        "eventos_purgados": 0,
        "dead_letters_purgados": 0,
        "callbacks_diferidos": 0,
    }
    async with acquire_tenant(slug) as conn:
        # 1. purga de huérfanos, exclusiva por tenant entre réplicas
        if await conn.fetchval("SELECT pg_try_advisory_lock($1::int, hashtext(current_schema()))", _ESPACIO_LOCK_PURGA):
            try:
                resultado = await ImportHuerfanosService(conn, slug).purgar()
                resumen["huerfanos"] = sum(resultado.values())
            except asyncpg.UndefinedTableError:
                raise
            except Exception:
                logger.exception("barrido: purga de huérfanos falló en tenant=%s", slug)
            try:
                resumen["blobs_huerfanos"] = await storage_api.purge_unreferenced_blobs(
                    tenant_slug=slug
                )
            except Exception:
                logger.exception("barrido: recolección de blobs falló en tenant=%s", slug)
            finally:
                await conn.fetchval(
                    "SELECT pg_advisory_unlock($1::int, hashtext(current_schema()))", _ESPACIO_LOCK_PURGA
                )
        # `tenant_api` calcula el plazo por defecto al reanudar un lote.
        batch = BatchService(conn, slug, tenant_api)
        # 2. lotes interrumpidos
        try:
            resumen["lotes_reanudados"] = await batch.reanudar_interrumpidos(
                settings.batch_reanudar_despues_segundos
            )
        except asyncpg.UndefinedTableError:
            raise
        except Exception:
            logger.exception("barrido: reanudación de lotes falló en tenant=%s", slug)
        # 3. retención
        try:
            resumen["lotes_retirados"] = await batch.purgar_lotes_antiguos(settings.batch_retencion_dias)
        except asyncpg.UndefinedTableError:
            raise
        except Exception:
            logger.exception("barrido: retención de lotes falló en tenant=%s", slug)
        # 4. caducidad de los eventos del bus (ADR-049): lo confirmado por todos y más
        #    viejo que la retención. Es también la ventana de los datos personales que
        #    viajan en el sobre, la misma para todas las entidades.
        try:
            resumen["eventos_purgados"] = await events.purgar(
                conn, dias=settings.eventos_retencion_dias
            )
        except asyncpg.UndefinedTableError:
            raise
        except Exception:
            logger.exception("barrido: purga de eventos falló en tenant=%s", slug)
        try:
            resumen["dead_letters_purgados"] = await dead_letter.purgar_terminales(
                conn, slug, dias=settings.deadletter_retencion_dias
            )
        except asyncpg.UndefinedTableError:
            raise
        except Exception:
            logger.exception("barrido: purga de dead-letters falló en tenant=%s", slug)
        # 5. callbacks postales recibidos con la entidad suspendida (B10, ADR-035 §7).
        #    Este barrido solo recorre tenants ACTIVOS: reactivarla dispara el drenaje.
        try:
            resumen["callbacks_diferidos"] = await drenar_callbacks_diferidos(conn, slug)
        except asyncpg.UndefinedTableError:
            raise
        except Exception:
            logger.exception("barrido: drenaje de callbacks diferidos falló en tenant=%s", slug)
    return resumen


async def barrer_una_vez() -> dict[str, dict[str, int]]:
    """Una pasada por todos los tenants activos. Devuelve el resumen por slug."""
    resumen: dict[str, dict[str, int]] = {}
    for slug in await tenants_activos(get_pool()):
        try:
            resumen[slug] = await barrer_tenant(slug)
        except asyncpg.UndefinedTableError:
            # Tenant sin las migraciones de este servicio: nada que barrer.
            logger.debug("barrido: tenant=%s sin tablas de document-service", slug)
        except Exception:
            logger.exception("barrido: tenant=%s omitido por un fallo", slug)
    return resumen


async def bucle_de_barrido() -> None:
    """Tarea de fondo del `lifespan`: espera un poco y barre cada intervalo."""
    canal_de_fondo()  # proceso de fondo: sus asientos son del canal 'system' (AREA-03-07)
    await asyncio.sleep(settings.barrido_retraso_inicial_segundos)
    while True:
        try:
            await barrer_una_vez()
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("barrido: pasada fallida")
        await asyncio.sleep(settings.barrido_intervalo_segundos)
