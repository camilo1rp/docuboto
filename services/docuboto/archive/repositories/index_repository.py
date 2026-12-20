# OrpycaMCP — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
# Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
# Contacto: aurigadl@gmail.com
#
# Software libre: este archivo se distribuye bajo la Licencia Pública General
# Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
# conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
# SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.

"""
Repositorio del índice electrónico (E15, versionado append-only).

La conexión llega con search_path al tenant. `insert_version` escribe la versión
del índice y su snapshot de items atómicamente. La versión vigente es MAX(version).
"""

from __future__ import annotations

import uuid
from datetime import datetime

import asyncpg

from archive.core.constants import SYSTEM_RECONCILER_ID
from archive.services.index_builder import XSD_VERSION, IndiceItemData

_INDICE_COLS = (
    "id, expediente_id, version, xml, xml_sha256, content_hash, algoritmo, "
    "xsd_version, num_documentos, estado, firma_id, firmado_file_id, "
    "generado_por, generado_ts"
)

# Estado de la petición del sello del cierre (ADR-050) — ORTOGONAL a
# `estado`/`reconcile_*` de arriba (esas son del SELLADO XAdES-B del índice).
# Solo `get_by_id`/`list_seal_request_pending` las necesitan.
_SEAL_COLS = (
    "seal_requested_at, seal_id, seal_request_intentos, "
    "seal_request_proximo_at, seal_request_ultimo_error, seal_request_agotado"
)


class IndexRepository:
    def __init__(self, conn: asyncpg.Connection) -> None:
        self._conn = conn

    async def get_current(self, expediente_id: uuid.UUID) -> asyncpg.Record | None:
        return await self._conn.fetchrow(
            f"SELECT {_INDICE_COLS} FROM expediente_indice "
            "WHERE expediente_id = $1 ORDER BY version DESC LIMIT 1",
            expediente_id,
        )

    async def get_version(self, expediente_id: uuid.UUID, version: int) -> asyncpg.Record | None:
        return await self._conn.fetchrow(
            f"SELECT {_INDICE_COLS} FROM expediente_indice "
            "WHERE expediente_id = $1 AND version = $2",
            expediente_id,
            version,
        )

    async def list_versions(
        self, expediente_id: uuid.UUID, *, offset: int, limit: int
    ) -> tuple[list[asyncpg.Record], int]:
        total = await self._conn.fetchval(
            "SELECT COUNT(*) FROM expediente_indice WHERE expediente_id = $1",
            expediente_id,
        )
        rows = await self._conn.fetch(
            f"SELECT {_INDICE_COLS} FROM expediente_indice WHERE expediente_id = $1 "
            "ORDER BY version DESC LIMIT $2 OFFSET $3",
            expediente_id,
            limit,
            offset,
        )
        return list(rows), total or 0

    async def mark_signed(
        self,
        indice_id: uuid.UUID,
        firma_id: uuid.UUID,
        firmado_file_id: uuid.UUID | None = None,
    ) -> int:
        """Marca la versión del índice como firmada e inmutable (E06 Inc.1).

        Defensa en profundidad: el `WHERE` excluye explícitamente filas ya
        `'firmado'` — un índice sellado es inmutable y no debe re-escribirse
        (aunque `IndexService.firmar_indice`/`firmar_indice_close` ya evitan
        llamar aquí dos veces sobre el mismo índice, esta cláusula lo
        garantiza también a nivel BD).

        Resetea el backoff de reconciliación (residual Ac. AGN 001/2024 art.
        4.3.2.4, migración 025): un índice recién firmado ya no tiene NADA
        pendiente que reconciliar — sin este reset, un índice que hubiera
        acumulado intentos antes de firmarse (p. ej. sellado manual mientras
        el job ya lo había reintentado un par de veces) dejaría basura
        (`reconcile_intentos`/`reconcile_ultimo_error` obsoletos) visible en
        `GET /expedientes/indices/pendientes-firma` si alguna vez volviera a
        degradarse en una versión FUTURA del índice (nueva fila, pero un
        operador leyendo el histórico podría confundirse).

        Devuelve el número de filas afectadas (0 o 1, parseado del status
        tag `"UPDATE n"` de asyncpg) — el job de reconciliación
        (`app/jobs/indice_reconciliation.py::_reconciliar_indice`) lo usa
        para distinguir "yo firmé esta fila" (1) de "perdí la carrera, otra
        conexión ya la había firmado" (0, el `WHERE estado <> 'firmado'` no
        casó ninguna fila) — en el segundo caso NO se escribe un asiento de
        auditoría fantasma sobre un efecto que esta llamada no produjo. Los
        demás llamadores (`IndexService.firmar_indice`/`firmar_indice_close`)
        ignoran el valor de retorno sin efecto — no rompe su comportamiento.
        """
        tag = await self._conn.execute(
            "UPDATE expediente_indice SET estado='firmado', firma_id=$2, "
            "firmado_file_id=$3, reconcile_intentos=0, reconcile_agotado=FALSE, "
            "reconcile_proximo_at=NULL, reconcile_ultimo_error=NULL "
            "WHERE id=$1 AND estado <> 'firmado'",
            indice_id,
            firma_id,
            firmado_file_id,
        )
        try:
            return int(tag.split()[-1])
        except (AttributeError, ValueError, IndexError):
            # asyncpg SIEMPRE devuelve una etiqueta de estado real
            # ("UPDATE 0"/"UPDATE 1") — este fallback SOLO protege contra
            # mocks de test cuyo `conn.execute` no configura un valor de
            # retorno realista (default `None` en `tests/conftest.py::
            # _make_mock_conn`, usado por decenas de tests que nunca antes
            # necesitaron que `mark_signed` devolviera nada). Fail-safe: 0
            # filas afectadas — el job de reconciliación simplemente no
            # auditará un efecto que no puede confirmar, nunca una excepción
            # sin capturar por un detalle de mock ajeno a lo que ese test
            # quería ejercitar.
            return 0

    async def mark_pendiente(self, indice_id: uuid.UUID, *, motivo: str) -> None:
        """Marca la versión como 'pendiente_firma' (E06 Inc.1, RT-16).

        Decisión del usuario: si el sellado XAdES-B falla, el índice queda en
        este estado (en vez de 'vigente' silencioso, que ocultaba el fallo) y
        el cierre del expediente NO se bloquea. Reintentable e idempotente vía
        `POST /expedientes/{id}/indice/firmar`.

        Defensa en profundidad: el `WHERE` excluye explícitamente filas ya
        `'firmado'` — un índice sellado es inmutable y NUNCA debe degradarse
        a `'pendiente_firma'` (protege la misma invariante que la migración
        015 / `regenerate`, aunque los llamadores actuales solo invocan esto
        sobre índices no firmados).

        `motivo` (residual Ac. AGN 001/2024 art. 4.3.2.4, migración 025) se
        persiste en `reconcile_ultimo_error` y `reconcile_proximo_at` se fija
        a `now()` — TODA degradación queda de inmediato elegible para
        `IndexRepository.list_pending_signature` (el job de reconciliación no
        tiene que esperar un primer `bump_intento` para recogerla) y visible
        con su motivo en `GET /expedientes/indices/pendientes-firma` incluso
        antes de que el job la toque.

        Re-arma el backoff (`reconcile_agotado=FALSE, reconcile_intentos=0`,
        E06/Ac. AGN 001/2024 art. 4.3.2.4, hallazgo C1): esta función SOLO la
        invoca `IndexService` (nunca el job — el job degrada vía
        `bump_intento`, que sí incrementa/agota), es decir, cada llamada aquí
        es una degradación humana-adyacente (cierre nuevo del expediente, o
        reintento manual `POST /indice/firmar`). Si un índice había quedado
        `reconcile_agotado=TRUE` (excluido del job) y un archivista corrige la
        causa raíz y reintenta manualmente, ese reintento debe volver a hacer
        al índice elegible para la convergencia automática aunque el propio
        intento manual también falle — sin este reset, un retry manual fallido
        dejaba el índice agotado E inalcanzable tanto para el job como
        (aparentemente) para el operador, hasta un segundo retry manual con
        ÉXITO.
        """
        await self._conn.execute(
            "UPDATE expediente_indice SET estado='pendiente_firma', "
            "reconcile_ultimo_error=$2, reconcile_proximo_at=now(), "
            "reconcile_agotado=FALSE, reconcile_intentos=0 "
            "WHERE id=$1 AND estado <> 'firmado'",
            indice_id,
            motivo,
        )

    async def list_pending_signature(self, limit: int) -> list[asyncpg.Record]:
        """Índices 'pendiente_firma' elegibles para el job de reconciliación
        (residual Ac. AGN 001/2024 art. 4.3.2.4, `app/jobs/indice_reconciliation.py`).

        Solo la versión VIGENTE (`DISTINCT ON (expediente_id) ... ORDER BY
        version DESC`, el índice es append-only) de expedientes `closed`/
        `transferred` — un índice `pendiente_firma` de un expediente todavía
        `open` no puede ocurrir en la práctica (el sellado solo se intenta al
        cierre), pero el filtro por `status` es defensa en profundidad, no
        una suposición. Excluye `reconcile_agotado=TRUE` (requiere
        intervención manual, el job ya no debe malgastar cupo HTTP en ellos)
        y respeta el backoff (`reconcile_proximo_at IS NULL OR <= now()`).

        Orden `reconcile_proximo_at NULLS FIRST`: los recién degradados
        (elegibles de inmediato, ver `mark_pendiente`) se procesan antes que
        los que ya vienen arrastrando backoff — sin este orden, un índice con
        `reconcile_proximo_at` muy en el pasado (tras varios ciclos de
        `bump_intento`) podría acaparar el batch indefinidamente frente a uno
        recién llegado si ambos entraran por PK/insert order.
        """
        return list(
            await self._conn.fetch(
                """
                SELECT vigente.id, vigente.expediente_id, vigente.version, vigente.xml,
                       vigente.reconcile_intentos, vigente.reconcile_agotado,
                       vigente.reconcile_ultimo_error, e.code AS expediente_code
                FROM (
                    SELECT DISTINCT ON (expediente_id) *
                    FROM expediente_indice
                    ORDER BY expediente_id, version DESC
                ) vigente
                JOIN expedientes e ON e.id = vigente.expediente_id
                WHERE vigente.estado = 'pendiente_firma'
                  AND e.status IN ('closed', 'transferred')
                  AND vigente.reconcile_agotado = FALSE
                  AND (vigente.reconcile_proximo_at IS NULL OR vigente.reconcile_proximo_at <= now())
                ORDER BY vigente.reconcile_proximo_at ASC NULLS FIRST
                LIMIT $1
                """,
                limit,
            )
        )

    async def bump_intento(
        self,
        indice_id: uuid.UUID,
        *,
        proximo_at: datetime | None,
        ultimo_error: str,
        agotado: bool,
    ) -> None:
        """Registra un intento de sellado FALLIDO del job de reconciliación
        (residual Ac. AGN 001/2024 art. 4.3.2.4): incrementa
        `reconcile_intentos` atómicamente en el propio UPDATE (sin lectura
        previa — evita una carrera lectura-modificación-escritura si dos
        instancias del job procesaran el mismo índice, aunque el advisory
        lock por-tenant del job ya debería impedirlo en la práctica) y fija
        `reconcile_proximo_at`/`reconcile_ultimo_error`/`reconcile_agotado`
        con los valores que decidió el llamador.

        `proximo_at=None` es válido para la fila `agotado=True` (ya no hay
        "próximo intento" que programar — permanece `pendiente_firma`
        indefinidamente hasta intervención manual).
        """
        await self._conn.execute(
            "UPDATE expediente_indice SET reconcile_intentos = reconcile_intentos + 1, "
            "reconcile_proximo_at = $2, reconcile_ultimo_error = $3, reconcile_agotado = $4 "
            "WHERE id = $1",
            indice_id,
            proximo_at,
            ultimo_error,
            agotado,
        )

    async def expediente_code(self, expediente_id: uuid.UUID) -> str | None:
        """El código del expediente — la referencia con la que se archiva un
        asiento de auditoría sobre él.

        Existe porque `object_ref` de los asientos del índice se escribía de
        TRES formas distintas para el mismo tipo de objeto: el código, el
        identificador del expediente y el identificador del índice. Ver
        `IndexService._ref_de_expediente`.
        """
        return await self._conn.fetchval(
            "SELECT code FROM expedientes WHERE id = $1", expediente_id
        )

    async def expediente_code_de_indice(self, indice_id: uuid.UUID) -> str | None:
        """Igual, cuando lo único que hay a mano es el identificador del índice."""
        return await self._conn.fetchval(
            """SELECT e.code
                 FROM expediente_indice i
                 JOIN expedientes e ON e.id = i.expediente_id
                WHERE i.id = $1""",
            indice_id,
        )

    async def count_sellado_diferido(self, *, max_clearance: int) -> int | None:
        """Cuántos índices los selló el JOB y no el acto del cierre.

        La cola de pendientes solo dice qué falta AHORA, y el job de
        reconciliación —al firmar— resetea `reconcile_intentos` a cero a
        propósito, para no dejar basura en esa cola. La consecuencia, que no
        estaba escrita: **una vez reparado, no queda ni rastro de que hubo que
        reparar**. Durante dos días el sellado síncrono falló en TODOS los
        cierres (identidad de persona sin firmar hacia signature-service, 401)
        y el job lo arregló minutos después cada vez: la pantalla decía «sin
        pendientes» con toda la razón, y nadie podía ver que el compensador
        estaba trabajando a destajo. Un control que repara en silencio es
        indistinguible de un sistema que no falla.

        Este recuento es el instrumento que faltaba. Se deriva de QUIÉN firmó
        —el sello del reconciliador lleva `SYSTEM_RECONCILER_ID`— y no de un
        contador que haya que mantener: un contador nuevo se olvidaría de
        incrementarse igual que el otro se olvidó de no borrarse.

        No-read-up (RF-SEG-08): mismo `nivel_seguridad <= $1` que
        `list_pending_signature_page`, porque el número dice cuántos
        expedientes hay y eso ya es información sobre expedientes.
        """
        # `firma` la crea SIGNATURE-SERVICE. En el esquema de una entidad real
        # está —todas las migraciones aterrizan en el mismo schema— pero un
        # despliegue parcial no la tiene, y este recuento es un indicador
        # operativo: que su ausencia tumbara la cola de pendientes sería cambiar
        # un número que falta por una pantalla que no carga. Se comprueba la
        # COLUMNA y no la tabla, por lo mismo que en
        # `TransferenciaRepository.get_acta`: la tabla puede existir con otra
        # forma. `None` (y no 0) cuando no se puede saber — la pantalla los
        # distingue.
        hay_catalogo_de_firmas = await self._conn.fetchval(
            """SELECT EXISTS (
                   SELECT 1 FROM information_schema.columns
                    WHERE table_schema = current_schema()
                      AND table_name = 'firma'
                      AND column_name = 'firmante_id')"""
        )
        if not hay_catalogo_de_firmas:
            return None
        return (
            await self._conn.fetchval(
                """
                SELECT COUNT(*)
                  FROM expediente_indice i
                  JOIN expedientes e ON e.id = i.expediente_id
                  JOIN firma f ON f.id = i.firma_id
                 WHERE i.estado = 'firmado'
                   AND e.nivel_seguridad <= $1
                   AND f.firmante_id = $2
                """,
                max_clearance,
                SYSTEM_RECONCILER_ID,
            )
            or 0
        )

    async def list_pending_signature_page(
        self, *, max_clearance: int, offset: int, limit: int
    ) -> tuple[list[asyncpg.Record], int]:
        """Listado operacional PAGINADO de índices 'pendiente_firma' para el
        archivista (residual Ac. AGN 001/2024 art. 4.3.2.4,
        `GET /expedientes/indices/pendientes-firma`) — visibilidad
        complementaria a `audit_log` (ningún índice sin firmar queda
        silenciado).

        No-read-up (RF-SEG-08): filtra por `e.nivel_seguridad <= $max_clearance`,
        mismo criterio que `ArchiveRepository.list_expedientes`. A diferencia
        de `list_pending_signature` (consumida por el job, sin gate de
        clearance — el sistema puede/debe sellar cualquier índice pendiente
        sin importar su nivel), este método SÍ redacta por clearance del
        llamante porque expone metadatos de expedientes clasificados
        (`expediente_code`) a un usuario humano.
        """
        where = (
            "vigente.estado = 'pendiente_firma' "
            "AND e.status IN ('closed', 'transferred') "
            "AND e.nivel_seguridad <= $1"
        )
        total = await self._conn.fetchval(
            f"""
            SELECT COUNT(*)
            FROM (
                SELECT DISTINCT ON (expediente_id) expediente_id, estado
                FROM expediente_indice
                ORDER BY expediente_id, version DESC
            ) vigente
            JOIN expedientes e ON e.id = vigente.expediente_id
            WHERE {where}
            """,
            max_clearance,
        )
        rows = await self._conn.fetch(
            f"""
            SELECT vigente.id AS indice_id, vigente.expediente_id, vigente.version,
                   vigente.reconcile_intentos, vigente.reconcile_agotado,
                   vigente.reconcile_ultimo_error, e.code AS expediente_code
            FROM (
                SELECT DISTINCT ON (expediente_id) *
                FROM expediente_indice
                ORDER BY expediente_id, version DESC
            ) vigente
            JOIN expedientes e ON e.id = vigente.expediente_id
            WHERE {where}
            ORDER BY vigente.expediente_id
            LIMIT $2 OFFSET $3
            """,
            max_clearance,
            limit,
            offset,
        )
        return list(rows), total or 0

    # -- ADR-050: petición del sello del cierre ------------------------------

    async def get_by_id(self, indice_id: uuid.UUID) -> asyncpg.Record | None:
        """Fila del índice por `id`, con las columnas de la petición del sello
        (`_SEAL_COLS`) incluidas — usada por `IndexService.sellar_expediente`
        (disparo del cierre Y 3ra fase de reconciliación) para leer
        `firmado_file_id`/`estado`/`seal_requested_at` de la MISMA versión que se
        acaba de firmar (`estado='firmado'` es terminal, ver `regenerate`)."""
        return await self._conn.fetchrow(
            f"SELECT {_INDICE_COLS}, {_SEAL_COLS} FROM expediente_indice WHERE id = $1",
            indice_id,
        )

    async def mark_seal_requested(self, indice_id: uuid.UUID, seal_id: uuid.UUID) -> int:
        """Anota que el sello del cierre quedó pedido (ADR-050). Una sola vez: el
        `WHERE` excluye las filas ya marcadas. Devuelve las filas afectadas (0 o 1):
        con 0, otra llamada concurrente ganó y no se escribe un asiento fantasma."""
        tag = await self._conn.execute(
            "UPDATE expediente_indice SET seal_requested_at = now(), seal_id = $2 "
            "WHERE id = $1 AND seal_requested_at IS NULL",
            indice_id,
            seal_id,
        )
        try:
            return int(tag.split()[-1])
        except (AttributeError, ValueError, IndexError):
            return 0

    async def bump_seal_request_intento(
        self,
        indice_id: uuid.UUID,
        *,
        proximo_at: datetime | None,
        ultimo_error: str,
        agotado: bool,
    ) -> None:
        """Registra un intento FALLIDO de pedir el sello (sin TRD, document no responde…)."""
        await self._conn.execute(
            "UPDATE expediente_indice SET "
            "seal_request_intentos = seal_request_intentos + 1, "
            "seal_request_proximo_at = $2, seal_request_ultimo_error = $3, "
            "seal_request_agotado = $4 WHERE id = $1",
            indice_id,
            proximo_at,
            ultimo_error,
            agotado,
        )

    async def list_seal_request_pending(self, limit: int) -> list[asyncpg.Record]:
        """Índices 'firmado' cuyo sello del cierre aún no se pidió, no agotados y con
        el backoff cumplido (`run_once_seal_request`). `estado='firmado'` es terminal
        por expediente: a lo sumo una fila por `expediente_id`."""
        return list(
            await self._conn.fetch(
                """
                SELECT ei.id, ei.expediente_id, ei.firmado_file_id,
                       ei.seal_request_intentos, ei.seal_request_agotado,
                       ei.seal_request_ultimo_error, e.code AS expediente_code
                FROM expediente_indice ei
                JOIN expedientes e ON e.id = ei.expediente_id
                WHERE ei.estado = 'firmado'
                  AND ei.seal_requested_at IS NULL
                  AND ei.seal_request_agotado = FALSE
                  AND (ei.seal_request_proximo_at IS NULL OR ei.seal_request_proximo_at <= now())
                ORDER BY ei.seal_request_proximo_at ASC NULLS FIRST
                LIMIT $1
                """,
                limit,
            )
        )

    async def ct_expedientes(self, expediente_ids: list[str], ct_codes: list[str]) -> set[str]:
        """De esos expedientes, los de serie de conservación total (renovación del sello)."""
        filas = await self._conn.fetch(
            "SELECT e.id::text AS id FROM expedientes e JOIN trd_series s ON s.id = e.trd_serie_id "
            "WHERE e.id::text = ANY($1::text[]) AND s.disposition = ANY($2::text[])",
            expediente_ids,
            ct_codes,
        )
        return {f["id"] for f in filas}

    async def get_items(self, indice_id: uuid.UUID) -> list[asyncpg.Record]:
        return list(
            await self._conn.fetch(
                "SELECT document_id, orden, titulo, tipologia, fecha_declaracion, "
                "fecha_archivado, valor_huella, funcion_resumen, formato, tamano_bytes, "
                "folios, folio_from, folio_to, orden_documental, nivel_seguridad_snapshot, estado, "
                "dependencia_productora_codigo, dependencia_productora_nombre "
                "FROM expediente_indice_item WHERE indice_id = $1 ORDER BY orden ASC",
                indice_id,
            )
        )

    async def insert_version(
        self,
        *,
        expediente_id: uuid.UUID,
        version: int,
        xml: str,
        xml_sha256: str,
        content_hash: str,
        num_documentos: int,
        generado_por: str,
        items: list[IndiceItemData],
    ) -> asyncpg.Record:
        async with self._conn.transaction():
            indice = await self._conn.fetchrow(
                f"""
                INSERT INTO expediente_indice
                    (expediente_id, version, xml, xml_sha256, content_hash,
                     num_documentos, generado_por, xsd_version)
                VALUES ($1, $2, $3, $4, $5, $6, $7, $8)
                RETURNING {_INDICE_COLS}
                """,
                expediente_id,
                version,
                xml,
                xml_sha256,
                content_hash,
                num_documentos,
                generado_por,
                XSD_VERSION,  # explícito: NO confiar en el DEFAULT 'v1' de la tabla
            )
            assert indice is not None
            for it in items:
                await self._conn.execute(
                    """
                    INSERT INTO expediente_indice_item
                        (indice_id, document_id, orden, titulo, tipologia,
                         fecha_archivado, valor_huella, funcion_resumen,
                         formato, tamano_bytes, folios, folio_from, folio_to,
                         orden_documental, nivel_seguridad_snapshot, estado,
                         dependencia_productora_codigo, dependencia_productora_nombre)
                    VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12, $13, $14, $15, $16, $17, $18)
                    """,
                    indice["id"],
                    uuid.UUID(it.document_id),
                    it.orden,
                    it.titulo,
                    it.tipologia,
                    it.fecha_archivado,
                    it.valor_huella,
                    it.funcion_resumen,
                    it.formato,
                    it.tamano_bytes,
                    it.folios,
                    it.folio_from,
                    it.folio_to,
                    # v3 (E15 finalización RT-15): snapshot inmutable del
                    # orden_documental ESTABLE, el nivel de seguridad heredado
                    # del expediente y el estado del vínculo EN el momento de
                    # esta versión — permiten reconstruir el hueco trazable de
                    # versiones históricas sin depender del estado actual de
                    # `expediente_radicados`.
                    it.orden,
                    it.nivel_seguridad,
                    it.estado,
                    # v4 (E15 perfil v4, R1): snapshot de la dependencia
                    # productora — NULL si no se declaró al vincular.
                    it.dependencia_productora_codigo,
                    it.dependencia_productora_nombre,
                )
        return indice
