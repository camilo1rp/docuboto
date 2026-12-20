# OrpycaMCP — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
# Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
# Contacto: aurigadl@gmail.com
#
# Software libre: este archivo se distribuye bajo la Licencia Pública General
# Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
# conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
# SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.

from __future__ import annotations

import json
import uuid
from datetime import UTC, date, datetime
from typing import Any

import asyncpg
from orpycamcp_common.database import tenant_schema
from orpycamcp_common.rbac import resolve_caller_clearance

from archive.models.archive import Expediente, ExpedienteRadicado, TrdSerie
from docuboto.core.local_time import local_today, local_zone


def _noop_cte(n: int) -> str:
    """CTE `noop(desde, hasta)`: intervalos en que la entidad NO fue operativa.

    Se reconstruyen de los asientos `tenant.updated` de `public.audit_log` (los
    deja tenant-service con `payload.antes/despues.status`): cada cambio de
    `status` abre un tramo que dura hasta el cambio siguiente, y es no operativo
    si el estado resultante no es `active`. Antes del primer asiento se supone
    operativa (una entidad nace activa). `$n` es el slug del tenant
    (`object_ref` del asiento)."""
    return f"""ev AS (
        SELECT ts, payload->'despues'->>'status' AS st,
               lead(ts) OVER (ORDER BY ts, id) AS fin
          FROM public.audit_log
         WHERE action = 'tenant.updated' AND object_type = 'tenant'
           AND object_ref = ${n}
           AND payload->'antes'->>'status' IS DISTINCT FROM payload->'despues'->>'status'
    ), noop AS (
        SELECT ts AS desde, COALESCE(fin, now()) AS hasta FROM ev WHERE st <> 'active'
    )"""


class ArchiveRepository:
    def __init__(self, conn: asyncpg.Connection, tenant_slug: str) -> None:
        self._conn = conn
        self._tenant_slug = tenant_slug

    async def _set_search_path(self) -> None:
        schema = tenant_schema(self._tenant_slug)  # valida + normaliza (fail-closed)
        await self._conn.execute(f'SET search_path TO "{schema}"')

    # ------------------------------------------------------------------
    # Expediente sequences
    # ------------------------------------------------------------------

    async def next_expediente_code(self, year: int) -> str:
        await self._set_search_path()
        # Un ÚNICO INSERT ... ON CONFLICT ... RETURNING (antes: upsert sin
        # RETURNING + SELECT aparte). El read-after-write en dos statements
        # separados dejaba una ventana entre el UPDATE del upsert y el SELECT
        # donde dos creadores concurrentes podían leer el MISMO `last_seq` ->
        # código duplicado `EXP-AAAA-NNNN`. Colapsado a un solo statement
        # (espejo de `BatchArchiveService.process_batch_expedientes`), el
        # row-lock del propio `ON CONFLICT` serializa a los concurrentes; con
        # esto envuelto en la transacción de `create_expediente` el
        # consecutivo queda monótono sin duplicados.
        seq: int = await self._conn.fetchval(
            """
            INSERT INTO expediente_sequences (year, last_seq)
            VALUES ($1, 1)
            ON CONFLICT (year) DO UPDATE SET last_seq = expediente_sequences.last_seq + 1
            RETURNING last_seq
            """,
            year,
        )
        return f"EXP-{year}-{seq:04d}"

    # ------------------------------------------------------------------
    # Expediente CRUD
    # ------------------------------------------------------------------

    async def create_expediente(
        self,
        *,
        code: str,
        name: str,
        description: str | None,
        trd_serie_id: uuid.UUID | None,
        opened_by: uuid.UUID | None,
        metadata: dict,
        metadata_template_id: uuid.UUID | None,
        nivel_seguridad: int = 1,
        origen: str = "corriente",
        fecha_extrema_inicial: date | None = None,
        fecha_extrema_final: date | None = None,
    ) -> Expediente:
        await self._set_search_path()
        row = await self._conn.fetchrow(
            """
            INSERT INTO expedientes
                (code, name, description, trd_serie_id, opened_by,
                 metadata, metadata_template_id, nivel_seguridad,
                 origen, fecha_extrema_inicial, fecha_extrema_final)
            VALUES ($1, $2, $3, $4, $5, $6::jsonb, $7, $8, $9, $10, $11)
            RETURNING *
            """,
            code,
            name,
            description,
            trd_serie_id,
            opened_by,
            json.dumps(metadata),
            metadata_template_id,
            nivel_seguridad,
            origen,
            fecha_extrema_inicial,
            fecha_extrema_final,
        )
        return _row_to_expediente(row)

    async def list_expedientes(
        self,
        *,
        status: str | None,
        offset: int,
        limit: int,
        max_clearance: int,
    ) -> tuple[list[Expediente], int]:
        await self._set_search_path()

        # Control de acceso por clasificación (RF-SEG-08 / RF-BUS-04), no-read-up:
        # solo expedientes cuyo nivel no supere el clearance del llamante. PRIMERA
        # condición — calcado de `search_expedientes` (líneas ~710-712) — para que
        # el filtro entre en `where`, compartido por el COUNT(*) (X-Total-Count) y
        # la query de página. Sin esto, cualquier portador de USUA_PERM_EXPEDIENTE
        # enumeraba expedientes RESERVADA/CLASIFICADA en el listado general.
        conditions = ["nivel_seguridad <= $1"]
        params: list[object] = [max_clearance]
        idx = 2

        if status is not None:
            conditions.append(f"status = ${idx}")
            params.append(status)
            idx += 1

        where = " AND ".join(conditions)

        total: int = await self._conn.fetchval(
            f"SELECT COUNT(*) FROM expedientes WHERE {where}", *params
        )

        rows = await self._conn.fetch(
            f"""
            SELECT * FROM expedientes
             WHERE {where}
             ORDER BY opened_at DESC
             LIMIT ${idx} OFFSET ${idx + 1}
            """,
            *params,
            limit,
            offset,
        )
        return [_row_to_expediente(r) for r in rows], total

    async def caller_clearance(self, user_id: uuid.UUID | None) -> int:
        """Clearance del llamante, con el search_path ya fijado al tenant para que el
        resolutor vea las tablas RBAC (RF-SEG-08 / RF-BUS-04)."""
        await self._set_search_path()
        return await resolve_caller_clearance(self._conn, user_id)

    async def list_roles_autorizados(self, nivel_seguridad: int) -> list[asyncpg.Record]:
        """Snapshot VIVO (E15 perfil v4, R4-b) de qué grupos pueden LEER un
        expediente de este `nivel_seguridad` AHORA MISMO — misma condición que
        `require_permission("USUA_PERM_EXPEDIENTE")` + no-read-up: el grupo
        necesita `crud>=1` sobre USUA_PERM_EXPEDIENTE y un `role_clearance.max_level`
        que alcance el nivel del expediente. Deliberadamente NO se firma ni se
        incrusta en el índice — es la matriz RBAC viva, que cambia con el
        tiempo (corrección del arquitecto sobre el residual "control de acceso
        por roles", v3 → v4)."""
        await self._set_search_path()
        return list(
            await self._conn.fetch(
                """
                SELECT g.name AS grupo, rc.max_level AS clearance_max, gp.crud AS crud
                FROM auth_group_permissions gp
                JOIN auth_permissions p ON p.id = gp.permission_id
                JOIN auth_groups g ON g.id = gp.group_id
                JOIN role_clearance rc ON rc.group_id = gp.group_id
                WHERE p.nombre = 'USUA_PERM_EXPEDIENTE'
                  AND gp.crud >= 1
                  AND rc.max_level >= $1
                ORDER BY g.name ASC
                """,
                nivel_seguridad,
            )
        )

    async def insert_expediente_evento(
        self,
        expediente_id: uuid.UUID,
        *,
        numero_expediente: str | None,
        accion: str,
        actor: uuid.UUID | None = None,
        comentario: str | None = None,
        detalles: dict | None = None,
    ) -> None:
        """Inserta un evento en la hoja de ruta append-only del expediente (E02 §9)."""
        await self._set_search_path()
        await self._conn.execute(
            """
            INSERT INTO expediente_eventos
                (expediente_id, numero_expediente, accion, actor, comentario, detalles)
            VALUES ($1, $2, $3, $4, $5, $6::jsonb)
            """,
            expediente_id,
            numero_expediente,
            accion,
            actor,
            comentario,
            json.dumps(detalles or {}),
        )

    async def list_expediente_eventos(
        self, expediente_id: uuid.UUID, max_clearance: int = 3
    ) -> list[asyncpg.Record]:
        # Hoja de ruta visible solo si el expediente lo es para el clearance (no read-up,
        # RF-SEG-08); COALESCE a PUBLICA(1) si faltara la fila. max_clearance=3 = sin tope.
        await self._set_search_path()
        return list(
            await self._conn.fetch(
                """
                SELECT e.id, e.expediente_id, e.numero_expediente, e.accion,
                       e.actor, e.comentario, e.detalles, e.ts,
                       -- El nombre se resuelve al LEER: `actor` guarda el id
                       -- interno, que es lo correcto —un `username` cambia de
                       -- dueño y un asiento no se toca nunca—, pero una hoja de
                       -- ruta que dice quién abrió el expediente con un UUID no
                       -- lo dice. `LEFT JOIN`: hay eventos sin actor (los que
                       -- escribe el propio sistema) y no pueden desaparecer.
                       u.username AS actor_nombre
                FROM expediente_eventos e
                LEFT JOIN auth_users u ON u.id = e.actor
                WHERE e.expediente_id = $1
                  AND COALESCE(
                        (SELECT nivel_seguridad FROM expedientes WHERE id = $1), 1
                      ) <= $2
                ORDER BY e.ts ASC, e.id ASC
                """,
                expediente_id,
                max_clearance,
            )
        )

    async def get_expediente_by_id(
        self, expediente_id: uuid.UUID, *, max_clearance: int
    ) -> Expediente | None:
        # `max_clearance` es OBLIGATORIO y solo por keyword — a propósito, sin
        # default (RF-SEG-08 / RF-BUS-04): un default "sin restricción" aquí es
        # justo el bug que se está corrigiendo (leak de RESERVADA/CLASIFICADA).
        # El GET de usuario pasa el clearance real del llamante → un expediente
        # por encima devuelve None (el servicio lo traduce a 404, sin revelar su
        # existencia). Los llamantes internos que necesitan "sin restricción" de
        # forma deliberada pasan `core.clearance.CLEARANCE_SIN_RESTRICCION`
        # explícitamente — visible en el código, no oculto en la firma.
        await self._set_search_path()
        row = await self._conn.fetchrow(
            "SELECT * FROM expedientes WHERE id = $1 AND nivel_seguridad <= $2",
            expediente_id,
            max_clearance,
        )
        if row is None:
            return None
        expediente = _row_to_expediente(row)
        expediente.radicados = await self._get_radicados(expediente_id)
        return expediente

    async def _get_radicados(self, expediente_id: uuid.UUID) -> list[ExpedienteRadicado]:
        """Todos los vínculos del expediente: VINCULADOS y EXCLUIDOS (soft-delete).

        El índice electrónico (E15 perfil v3) necesita ver ambos para poder
        mostrar el hueco trazable de un documento excluido. Los consumidores
        que representan "documentos vigentes" (respuesta del expediente,
        foliado) filtran `estado == 'vinculado'` en `archive_service.py` —
        aquí NO se filtra para no duplicar la query.
        """
        rows = await self._conn.fetch(
            "SELECT * FROM expediente_radicados WHERE expediente_id = $1 "
            "ORDER BY orden_documental ASC NULLS LAST, added_at ASC",
            expediente_id,
        )
        return [_row_to_radicado(r) for r in rows]

    async def set_publicable(
        self,
        expediente_id: uuid.UUID,
        publicable: bool,
        max_clearance: int,
        actor: uuid.UUID | None,
    ) -> asyncpg.Record | None:
        """Marca o retira la publicación de oficio del expediente (Ley 1712 art. 12).

        Espejo de `document_repository.set_publicable`, con sus dos lecciones ya
        incorporadas:

        - El gate va en el `WHERE` del propio `UPDATE`, no en una comprobación
          previa: autorización y mutación son un solo acto, sin ventana TOCTOU.
        - `nivel_seguridad = 1` se exige **solo al publicar**. Publicar algo
          reservado guardaría una afirmación falsa que una futura desclasificación
          convertiría en difusión; retirar no lee de más ni afirma nada, y
          bloquearlo dejaba sin salida justo al expediente reservado que hubiera
          quedado publicado. En la duda, la dirección segura es poder dejar de
          difundir.

        No hay condición de estado: `closed`/`transferred` son estados normales
        del ciclo de vida, no una retirada de la circulación.
        """
        gate_nivel = " AND nivel_seguridad = 1" if publicable else ""
        return await self._conn.fetchrow(
            "UPDATE expedientes SET publicable = $2, "
            "    publicado_at  = CASE WHEN $2 THEN now() ELSE NULL END, "
            "    publicado_por = CASE WHEN $2 THEN $4::uuid ELSE NULL END "
            f"WHERE id = $1 AND nivel_seguridad <= $3{gate_nivel} "
            "RETURNING code, publicable, publicado_at",
            expediente_id,
            publicable,
            max_clearance,
            actor,
        )

    async def update_expediente(
        self,
        expediente_id: uuid.UUID,
        *,
        name: str | None,
        description: str | None,
        trd_serie_id: uuid.UUID | None,
    ) -> tuple[Expediente, dict[str, Any]] | None:
        """Actualiza metadatos (name/description/trd_serie_id) — NUNCA `status`/
        `closed_at`: esas columnas las escribe EXCLUSIVAMENTE
        `transition_expediente` (con `expected_status`, H3). Este método era
        antes el segundo escritor no auditado de `status`/`closed_at` — el arma
        que dejaba el PATCH transicionar el ciclo de vida sin las garantías de
        `close_expediente`/`transfer_expediente`; se retiró la capacidad, no solo
        el uso.

        Devuelve `(Expediente, old)`, donde `old` trae los valores PREVIOS
        (`name`/`description`/`trd_serie_id`/`status`) tomados del `FOR UPDATE`
        de la MISMA sentencia — el "before" para la auditoría del llamador debe
        salir de AQUÍ, no de una pre-lectura separada (ventana TOCTOU entre la
        pre-lectura no-read-up del servicio y este UPDATE).
        """
        await self._set_search_path()
        now = datetime.now(tz=UTC)
        row = await self._conn.fetchrow(
            """
            WITH old AS (
                SELECT id, name, description, trd_serie_id, status
                  FROM expedientes
                 WHERE id = $1
                   FOR UPDATE
            )
            UPDATE expedientes e
               SET name = COALESCE($2, e.name),
                   description = COALESCE($3, e.description),
                   trd_serie_id = COALESCE($4, e.trd_serie_id),
                   updated_at = $5
              FROM old
             WHERE e.id = old.id
            RETURNING e.*, old.name AS old_name, old.description AS old_description,
                      old.trd_serie_id AS old_trd_serie_id, old.status AS old_status
            """,
            expediente_id,
            name,
            description,
            trd_serie_id,
            now,
        )
        if row is None:
            return None
        old: dict[str, object] = {
            "name": row["old_name"],
            "description": row["old_description"],
            "trd_serie_id": row["old_trd_serie_id"],
            "status": row["old_status"],
        }
        return _row_to_expediente(row), old

    async def transition_expediente(
        self,
        expediente_id: uuid.UUID,
        *,
        status: str,
        expected_status: str,
        disposition: dict | None = None,
        pin_trd: bool = False,
        new_trd_serie_id: uuid.UUID | None = None,
        new_trd_serie_code: str | None = None,
        trd_revision_requerida: bool = False,
        trd_revision_motivo: str | None = None,
    ) -> Expediente | None:
        """Cambia el estado del ciclo de vida (cierre/transferencia) y, al cerrar,
        materializa la disposición calculada (E02/ADR-015).

        `expected_status` cierra el `WHERE` (`AND status = $N`), que pasa a ser el
        ÚNICO punto serializado por Postgres para decidir la transición (H3): antes
        la guarda de estado (`_assert_transition`/comprobación equivalente) se
        evaluaba FUERA de esta sentencia, dejando una ventana TOCTOU real — dos
        peticiones concurrentes (doble clic, reintento de cliente, dos réplicas del
        gateway) podían leer ambas el mismo `status` origen, pasar la validación, y
        AMBOS `UPDATE` casar el `WHERE` (antes solo por `id`) y commitear: dos
        eventos/asientos de auditoría para una única transición de negocio en la
        hoja de ruta append-only e `audit_log` INDELEBLE. Con la guarda dentro del
        `WHERE`, solo el primer `UPDATE` en llegar casa (`status` ya cambió para el
        segundo) — el `None` que devuelve el perdedor pasa a ser un caso
        SIGNIFICATIVO y alcanzable, no un fail-closed defensivo teórico.

        `pin_trd` (ADR-025 D3, Increment 1): al cerrar, `ArchiveService`
        re-resuelve por `trd_serie_code` la versión VIGENTE (convalidada/
        migrada) y pide congelar `trd_serie_id`/`trd_serie_code` aquí, en la
        MISMA sentencia que la transición — es la ÚLTIMA escritura de esa
        columna en la vida del expediente (el trigger
        `trg_expedientes_trd_pin_immutable` la rechaza después: pasa aquí
        porque `OLD.status` todavía es `'open'`). Cuando `pin_trd=False`
        (transferencia, o cierre sin serie asignada) esas columnas no se
        tocan."""
        await self._set_search_path()
        now = datetime.now(tz=UTC)
        assignments = ["status = $1", "updated_at = $2"]
        params: list[object] = [status, now]
        idx = 3
        if status == "closed":
            assignments.append(f"closed_at = ${idx}")
            params.append(now)
            idx += 1
        if disposition is not None:
            assignments.append(f"disposition = ${idx}::jsonb")
            params.append(json.dumps(disposition, default=str))
            idx += 1
        if pin_trd:
            assignments.append(f"trd_serie_id = ${idx}")
            params.append(new_trd_serie_id)
            idx += 1
            assignments.append(f"trd_serie_code = ${idx}")
            params.append(new_trd_serie_code)
            idx += 1
        # Las marcas de revisión NO cuelgan del pin (2026-08-28, RF-TRD-09).
        # Vivían dentro de `if pin_trd:`, que solo es cierto cuando el
        # expediente TIENE serie -- justo el caso contrario al que hay que
        # marcar. Un cierre sin serie no puede declarar que le falta el
        # calendario si la declaración solo se escribe cuando el calendario
        # existe. Se escriben al CERRAR, siempre: en un cierre normal valen
        # `false`/`NULL`, que es el estado que ya escribían.
        #
        # `status == "closed"` y no «siempre»: en una TRANSFERENCIA los
        # defaults del método (`False`/`None`) borrarían una marca pendiente
        # que nadie ha resuelto -- trasladar un expediente no responde la
        # pregunta que la marca hace.
        if status == "closed":
            assignments.append(f"trd_revision_requerida = ${idx}")
            params.append(trd_revision_requerida)
            idx += 1
            assignments.append(f"trd_revision_motivo = ${idx}")
            params.append(trd_revision_motivo)
            idx += 1
        id_idx = idx
        params.append(expediente_id)
        status_idx = idx + 1
        params.append(expected_status)
        row = await self._conn.fetchrow(
            f"UPDATE expedientes SET {', '.join(assignments)} "
            f"WHERE id = ${id_idx} AND status = ${status_idx} RETURNING *",
            *params,
        )
        return _row_to_expediente(row) if row is not None else None

    # ------------------------------------------------------------------
    # Expediente-radicado associations
    # ------------------------------------------------------------------

    async def link_radicado(
        self,
        expediente_id: uuid.UUID,
        radicado_id: uuid.UUID,
        tracking_number: str,
        content_hash: str | None = None,
        formato: str | None = None,
        tamano_bytes: int | None = None,
        folios: int | None = None,
        dependencia_productora_codigo: int | None = None,
        dependencia_productora_nombre: str | None = None,
        tipologia: str | None = None,
    ) -> ExpedienteRadicado:
        """Vincula un radicado al expediente, asignándole orden_documental ESTABLE.

        El orden se calcula MAX(orden_documental)+1 por expediente de forma
        ATÓMICA: `pg_advisory_xact_lock` serializa dos vínculos concurrentes
        al MISMO expediente (se libera al cerrar la transacción) antes de leer
        el máximo, así nunca colisionan de ordinal. Es inmutable: nunca se
        recalcula por posición ni se reutiliza tras una exclusión (E15 perfil
        v3, RT-15 art. 4.3.2.3).

        Si el radicado YA tenía un vínculo EXCLUIDO (soft-delete) con este
        expediente, re-vincularlo NO reactiva el ordinal anterior — asigna uno
        NUEVO (se trata como una nueva incorporación); el hueco del ordinal
        excluido queda trazado en las versiones ya generadas del índice. La
        fila física es la MISMA (PK compuesta expediente_id+radicado_id), de
        ahí el `ON CONFLICT ... DO UPDATE` en vez de un segundo INSERT.

        Compromiso de trazabilidad conocido (hallazgo Baja, cierre RT-15): el
        `DO UPDATE` sobrescribe `orden_documental` de esa MISMA fila física
        con el nuevo ordinal — el hueco del ordinal EXCLUIDO anterior deja de
        ser visible en el índice VIGENTE/actual (`expediente_radicados` ya no
        lo conserva); solo persiste en las versiones YA GENERADAS del índice
        (`expediente_indice_item`, snapshot inmutable) y en `expediente_eventos`
        / `audit_log`. Es una decisión aceptada del usuario, no un defecto:
        `unlink_radicado` siempre regenera una versión antes de retornar, así
        que el hueco queda congelado en al menos una versión histórica. Si se
        necesitara conservarlo también en el artefacto VIGENTE, habría que
        modelar filas históricas de exclusión — fuera del alcance de este
        incremento.
        """
        await self._set_search_path()
        async with self._conn.transaction():
            await self._conn.execute(
                "SELECT pg_advisory_xact_lock(hashtext($1::text))", str(expediente_id)
            )
            next_orden: int = await self._conn.fetchval(
                "SELECT COALESCE(MAX(orden_documental), 0) + 1 "
                "FROM expediente_radicados WHERE expediente_id = $1",
                expediente_id,
            )
            row = await self._conn.fetchrow(
                """
                INSERT INTO expediente_radicados
                    (expediente_id, radicado_id, tracking_number, content_hash,
                     formato, tamano_bytes, folios, orden_documental, estado,
                     dependencia_productora_codigo, dependencia_productora_nombre,
                     tipologia)
                VALUES ($1, $2, $3, $4, $5, $6, $7, $8, 'vinculado', $9, $10, $11)
                ON CONFLICT (expediente_id, radicado_id) DO UPDATE SET
                    tracking_number  = EXCLUDED.tracking_number,
                    content_hash     = EXCLUDED.content_hash,
                    formato          = EXCLUDED.formato,
                    tamano_bytes     = EXCLUDED.tamano_bytes,
                    folios           = EXCLUDED.folios,
                    orden_documental = EXCLUDED.orden_documental,
                    estado           = 'vinculado',
                    excluido_at      = NULL,
                    excluido_causal  = NULL,
                    added_at         = now(),
                    dependencia_productora_codigo = EXCLUDED.dependencia_productora_codigo,
                    dependencia_productora_nombre  = EXCLUDED.dependencia_productora_nombre,
                    tipologia        = EXCLUDED.tipologia,
                    folio_from       = NULL,
                    folio_to         = NULL
                 WHERE expediente_radicados.estado = 'excluido'
                RETURNING *
                """,
                expediente_id,
                radicado_id,
                tracking_number,
                content_hash,
                formato,
                tamano_bytes,
                folios,
                next_orden,
                dependencia_productora_codigo,
                dependencia_productora_nombre,
                tipologia,
            )
            if row is None:
                # El único camino normal a un conflicto es reactivar un vínculo
                # EXCLUIDO (arriba). Si de todos modos no hay fila (carrera con
                # otro request que ya lo re-vinculó, o ya estaba 'vinculado' —
                # que `radicado_link_exists` debería haber bloqueado con 409
                # antes de llegar aquí), se devuelve el estado actual sin
                # reasignar orden.
                row = await self._conn.fetchrow(
                    "SELECT * FROM expediente_radicados "
                    "WHERE expediente_id = $1 AND radicado_id = $2",
                    expediente_id,
                    radicado_id,
                )
        return _row_to_radicado(row)

    async def write_folio_ranges(
        self,
        expediente_id: uuid.UUID,
        ranges: list[tuple[uuid.UUID, int, int]],
    ) -> None:
        """Writes the foliation ranges of the vigente links and clears excluded ones."""
        await self._set_search_path()
        for radicado_id, folio_from, folio_to in ranges:
            await self._conn.execute(
                """
                UPDATE expediente_radicados
                   SET folio_from = $3, folio_to = $4
                 WHERE expediente_id = $1
                   AND radicado_id = $2
                   AND estado = 'vinculado'
                """,
                expediente_id,
                radicado_id,
                folio_from,
                folio_to,
            )
        await self._conn.execute(
            """
            UPDATE expediente_radicados
               SET folio_from = NULL, folio_to = NULL
             WHERE expediente_id = $1 AND estado = 'excluido'
            """,
            expediente_id,
        )

    async def mark_foliated(self, expediente_id: uuid.UUID) -> datetime:
        await self._set_search_path()
        stamped: datetime = await self._conn.fetchval(
            """
            UPDATE expedientes
               SET foliated_at = now(), updated_at = now()
             WHERE id = $1
         RETURNING foliated_at
            """,
            expediente_id,
        )
        return stamped

    async def radicado_link_exists(self, expediente_id: uuid.UUID, radicado_id: uuid.UUID) -> bool:
        """True solo si hay un vínculo VIGENTE ('vinculado'). Un vínculo EXCLUIDO
        (soft-delete) no bloquea re-vincular — `link_radicado` lo reactiva con un
        orden_documental NUEVO en vez de tratarlo como duplicado."""
        await self._set_search_path()
        val = await self._conn.fetchval(
            """
            SELECT COUNT(*) FROM expediente_radicados
             WHERE expediente_id = $1 AND radicado_id = $2 AND estado = 'vinculado'
            """,
            expediente_id,
            radicado_id,
        )
        return bool(val)

    async def unlink_radicado(
        self,
        expediente_id: uuid.UUID,
        radicado_id: uuid.UUID,
        causal: str | None = None,
    ) -> bool:
        """Excluye el vínculo por SOFT-DELETE (E15 perfil v3, RT-15 art. 4.3.2.3).

        Ya NO borra la fila físicamente: la marca estado='excluido' (+
        excluido_at/excluido_causal) para que el índice electrónico muestre el
        hueco trazable en el orden documental — paridad con el Orfeo legado
        (estado=2, sin DELETE físico). `orden_documental` NUNCA se renumera ni
        se reutiliza. El `WHERE estado = 'vinculado'` hace la operación
        idempotente: excluir dos veces el mismo vínculo devuelve 0 filas la
        segunda vez (el llamador lo traduce a 404, igual que con el DELETE
        físico anterior).
        """
        await self._set_search_path()
        result: str = await self._conn.execute(
            """
            UPDATE expediente_radicados
               SET estado = 'excluido', excluido_at = now(), excluido_causal = $3
             WHERE expediente_id = $1 AND radicado_id = $2 AND estado = 'vinculado'
            """,
            expediente_id,
            radicado_id,
            causal,
        )
        # asyncpg returns "UPDATE <n>" as the command tag
        updated = int(result.split()[-1])
        return updated > 0

    async def list_vinculos_origen_pendiente(self, limit: int) -> list[asyncpg.Record]:
        """Vínculos VIGENTES de expedientes ABIERTOS cuyo origen (productora/formato/tamaño)
        aún no se intentó completar (AREA-07-01, migración 058). Los expedientes cerrados NO
        entran: su índice es probatorio y un dato nuevo cambiaría lo ya firmado."""
        await self._set_search_path()
        return list(
            await self._conn.fetch(
                """
                SELECT er.expediente_id, er.radicado_id, e.code AS expediente_code
                  FROM expediente_radicados er
                  JOIN expedientes e ON e.id = er.expediente_id
                 WHERE er.origen_completado_at IS NULL
                   AND er.estado = 'vinculado'
                   AND e.status = 'open'
                 ORDER BY er.added_at
                 LIMIT $1
                """,
                limit,
            )
        )

    async def completar_origen_vinculo(
        self,
        expediente_id: uuid.UUID,
        radicado_id: uuid.UUID,
        *,
        dep_codigo: int | None,
        dep_nombre: str | None,
        formato: str | None,
        tamano_bytes: int | None,
    ) -> asyncpg.Record | None:
        """Rellena SOLO las columnas que están en NULL y marca el vínculo como intentado.

        Un UPDATE con las condiciones en el WHERE (vínculo vigente, expediente abierto, sin
        marca): una carrera con un cierre, una exclusión o una segunda barrida no pisa nada.
        Además de la fila del vínculo (`FOR UPDATE OF er0`) se toma `FOR SHARE OF e` sobre la
        del expediente: el cierre la actualiza, así que ambos se serializan y el backfill no
        confirma un cambio que el índice ya firmado del cierre no refleja.
        La pareja productora (código + nombre) se escribe entera o no se escribe (CHECK de la
        migración 019). Devuelve qué columnas se completaron de verdad (para el asiento), o
        `None` si el vínculo ya no era elegible."""
        await self._set_search_path()
        return await self._conn.fetchrow(
            """
            WITH prev AS (
                SELECT er0.expediente_id, er0.radicado_id,
                       er0.dependencia_productora_codigo AS dep0,
                       er0.formato AS formato0,
                       er0.tamano_bytes AS tamano0
                  FROM expediente_radicados er0
                  JOIN expedientes e ON e.id = er0.expediente_id
                 WHERE er0.expediente_id = $1 AND er0.radicado_id = $2
                   AND er0.estado = 'vinculado'
                   AND er0.origen_completado_at IS NULL
                   AND e.status = 'open'
                   FOR UPDATE OF er0 FOR SHARE OF e
            )
            UPDATE expediente_radicados er
               SET dependencia_productora_codigo = CASE
                       WHEN er.dependencia_productora_codigo IS NULL
                        AND er.dependencia_productora_nombre IS NULL
                        AND $3::int IS NOT NULL AND $4::text IS NOT NULL
                       THEN $3::int ELSE er.dependencia_productora_codigo END,
                   dependencia_productora_nombre = CASE
                       WHEN er.dependencia_productora_codigo IS NULL
                        AND er.dependencia_productora_nombre IS NULL
                        AND $3::int IS NOT NULL AND $4::text IS NOT NULL
                       THEN $4::text ELSE er.dependencia_productora_nombre END,
                   formato = COALESCE(er.formato, $5::text),
                   tamano_bytes = COALESCE(er.tamano_bytes, $6::bigint),
                   origen_completado_at = now()
              FROM prev
             WHERE er.expediente_id = prev.expediente_id AND er.radicado_id = prev.radicado_id
            RETURNING
                (prev.dep0 IS NULL AND er.dependencia_productora_codigo IS NOT NULL)
                    AS productora_completada,
                (prev.formato0 IS NULL AND er.formato IS NOT NULL) AS formato_completado,
                (prev.tamano0 IS NULL AND er.tamano_bytes IS NOT NULL) AS tamano_completado
            """,
            expediente_id,
            radicado_id,
            dep_codigo,
            dep_nombre,
            formato,
            tamano_bytes,
        )

    # ------------------------------------------------------------------
    # TRD series CRUD
    # ------------------------------------------------------------------

    async def create_trd_serie(
        self,
        *,
        code: str,
        name: str,
        description: str | None,
        disposition: str,
        archivo_gestion_years: int,
        archivo_central_years: int,
        parent_id: uuid.UUID | None = None,
    ) -> TrdSerie:
        await self._set_search_path()
        # C-4/C6: las dos fases son la ÚNICA fuente de la retención (el CHECK
        # `trd_series_fases_check` las exige); no hay valor por omisión.
        row = await self._conn.fetchrow(
            """
            INSERT INTO trd_series (
                code, name, description,
                disposition, parent_id, archivo_gestion_years, archivo_central_years,
                valid_from
            )
            VALUES ($1, $2, $3, $4, $5, $6, $7, $8::date)
            RETURNING *
            """,
            code,
            name,
            description,
            disposition,
            parent_id,
            archivo_gestion_years,
            archivo_central_years,
            local_today(),
        )
        return _row_to_trd_serie(row)

    async def list_trd_series(
        self,
        *,
        is_active: bool | None,
        offset: int,
        limit: int,
        estados: tuple[str, ...] | None = None,
    ) -> tuple[list[TrdSerie], int]:
        """ADR-026 (Increment 1, Capa 2): lee `v_trd_series`, NUNCA la tabla
        base -- es LA consulta de la clase "filtro olvidado" que motivó el
        diseño de la vista (antes `SELECT * FROM trd_series WHERE 1=1`, sin
        ningún filtro de tipo). El aislamiento entre TRD y TVD deja de
        depender de acordarse de un `WHERE`: es el nombre del objeto
        consultado."""
        return await self._list_instrumento_series(
            "v_trd_series", is_active=is_active, offset=offset, limit=limit, estados=estados
        )

    async def list_tvd_agrupaciones(
        self,
        *,
        is_active: bool | None,
        offset: int,
        limit: int,
    ) -> tuple[list[TrdSerie], int]:
        """Gemela de `list_trd_series` sobre `v_tvd_agrupaciones` (ADR-026)."""
        return await self._list_instrumento_series(
            "v_tvd_agrupaciones", is_active=is_active, offset=offset, limit=limit
        )

    async def _list_instrumento_series(
        self,
        view: str,
        *,
        is_active: bool | None,
        offset: int,
        limit: int,
        estados: tuple[str, ...] | None = None,
    ) -> tuple[list[TrdSerie], int]:
        # `view` NUNCA viene del cliente -- es una constante elegida en este
        # mismo módulo (`"v_trd_series"` / `"v_tvd_agrupaciones"`), así que
        # interpolarla en el nombre del objeto consultado no es una
        # inyección: es exactamente el mecanismo de la Capa 2 (ADR-026 D2).
        await self._set_search_path()

        conditions = ["1=1"]
        params: list[object] = []
        idx = 1

        if is_active is not None:
            conditions.append(f"is_active = ${idx}")
            params.append(is_active)
            idx += 1
        if estados is not None:
            conditions.append(f"estado = ANY(${idx}::text[])")
            params.append(list(estados))
            idx += 1

        where = " AND ".join(conditions)

        total: int = await self._conn.fetchval(
            f"SELECT COUNT(*) FROM {view} WHERE {where}", *params
        )

        rows = await self._conn.fetch(
            f"""
            SELECT * FROM {view}
             WHERE {where}
             ORDER BY code ASC
             LIMIT ${idx} OFFSET ${idx + 1}
            """,
            *params,
            limit,
            offset,
        )
        return [_row_to_trd_serie(r) for r in rows], total

    async def get_trd_serie_by_id(self, serie_id: uuid.UUID) -> TrdSerie | None:
        await self._set_search_path()
        row = await self._conn.fetchrow("SELECT * FROM trd_series WHERE id = $1", serie_id)
        return _row_to_trd_serie(row) if row is not None else None

    # ------------------------------------------------------------------
    # TVD agrupaciones (ADR-026, Increment 1): mismo instrumento, discriminador
    # `tipo_instrumento` -- lecturas SIEMPRE por `v_tvd_agrupaciones` (Capa 2).
    # ------------------------------------------------------------------

    async def get_tvd_agrupacion_by_id(self, agrupacion_id: uuid.UUID) -> TrdSerie | None:
        """Gemela de `get_trd_serie_by_id`, pero por la VISTA: un id de TRD
        no "se filtra", directamente no está en `v_tvd_agrupaciones` -- 404,
        no 403 (ADR-026 §"Superficie de API")."""
        await self._set_search_path()
        row = await self._conn.fetchrow(
            "SELECT * FROM v_tvd_agrupaciones WHERE id = $1", agrupacion_id
        )
        return _row_to_trd_serie(row) if row is not None else None

    async def get_tvd_agrupacion_vigente_por_code(self, code: str) -> TrdSerie | None:
        """Gemela de `get_trd_serie_vigente_by_code` sobre la vista TVD. En la
        práctica una TVD nunca alcanza `migrada` (D6 no aplica: nace en
        `borrador`) -- se conserva la misma condición por simetría/DRY con el
        circuito compartido, es inocua."""
        await self._set_search_path()
        row = await self._conn.fetchrow(
            """
            SELECT * FROM v_tvd_agrupaciones
             WHERE code = $1 AND estado IN ('convalidada', 'migrada') AND valid_to IS NULL
            """,
            code,
        )
        return _row_to_trd_serie(row) if row is not None else None

    async def get_tvd_agrupacion_ultima_por_code(self, code: str) -> TrdSerie | None:
        """Gemela de `get_trd_serie_ultima_by_code` (respaldo de
        `create_tvd_agrupacion_version` cuando `code` quedó sin vigente)."""
        await self._set_search_path()
        row = await self._conn.fetchrow(
            "SELECT * FROM v_tvd_agrupaciones WHERE code = $1 ORDER BY version DESC LIMIT 1",
            code,
        )
        return _row_to_trd_serie(row) if row is not None else None

    async def get_tvd_agrupacion_by_code_version(
        self, code: str, version: int
    ) -> TrdSerie | None:
        await self._set_search_path()
        row = await self._conn.fetchrow(
            "SELECT * FROM v_tvd_agrupaciones WHERE code = $1 AND version = $2", code, version
        )
        return _row_to_trd_serie(row) if row is not None else None

    async def list_trd_serie_versiones_by_code(self, code: str) -> list[TrdSerie]:
        """`GET /api/v1/trd/{code}/versiones` (ADR-026: gemelo declarado por
        ADR-025 y nunca implementado). Historia completa, cualquier estado,
        más reciente primero."""
        return await self._list_instrumento_versiones_by_code("v_trd_series", code)

    async def list_tvd_agrupacion_versiones_by_code(self, code: str) -> list[TrdSerie]:
        """Gemela de `list_trd_serie_versiones_by_code` sobre la vista TVD."""
        return await self._list_instrumento_versiones_by_code("v_tvd_agrupaciones", code)

    async def _list_instrumento_versiones_by_code(self, view: str, code: str) -> list[TrdSerie]:
        await self._set_search_path()
        rows = await self._conn.fetch(
            f"SELECT * FROM {view} WHERE code = $1 ORDER BY version DESC", code
        )
        return [_row_to_trd_serie(r) for r in rows]

    async def get_ocupante_tipo_por_code(self, code: str) -> str | None:
        """ADR-026 Capa 1: el espacio de `code` es único y COMPARTIDO entre
        TRD y TVD -- antes de reventar con la `UniqueViolationError` cruda de
        `trd_series_code_version_key`, el service necesita saber DE QUÉ TIPO
        es el ocupante para el `409 instrumento_code_en_uso` (cualquier
        versión de `code` sirve, todas comparten tipo por el trigger de
        inmutabilidad de `tipo_instrumento`)."""
        await self._set_search_path()
        return await self._conn.fetchval(
            "SELECT tipo_instrumento FROM trd_series WHERE code = $1 LIMIT 1", code
        )

    async def create_tvd_agrupacion(
        self,
        *,
        code: str,
        name: str,
        description: str | None,
        disposition: str,
        parent_id: uuid.UUID | None,
        fondo_nombre: str,
        fecha_extrema_inicial: date,
        fecha_extrema_final: date,
        justificacion_valoracion: str,
        archivo_central_years: int,
    ) -> TrdSerie:
        """`POST /api/v1/tvd` (ADR-026, Increment 1). `tipo_instrumento='TVD'`
        fijo -- nunca tomado del payload (fijado por el router/servicio, no
        por el cliente). `archivo_gestion_years` NUNCA se escribe: se deja
        NULL, que satisface `COALESCE(archivo_gestion_years,0)=0`
        (`trd_series_tvd_forma_check`) sin necesitar que el llamante lo
        declare -- la TVD no tiene fase de archivo de gestión, punto."""
        await self._set_search_path()
        row = await self._conn.fetchrow(
            """
            INSERT INTO trd_series (
                tipo_instrumento, code, name, description,
                disposition, parent_id, archivo_central_years,
                fondo_nombre, fecha_extrema_inicial,
                fecha_extrema_final, justificacion_valoracion, valid_from
            )
            VALUES ('TVD', $1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11::date)
            RETURNING *
            """,
            code,
            name,
            description,
            disposition,
            parent_id,
            archivo_central_years,
            fondo_nombre,
            fecha_extrema_inicial,
            fecha_extrema_final,
            justificacion_valoracion,
            local_today(),
        )
        return _row_to_trd_serie(row)

    async def create_tvd_agrupacion_version(
        self,
        *,
        code: str,
        version: int,
        supersede_a: uuid.UUID,
        created_by: uuid.UUID | None,
        name: str,
        description: str | None,
        disposition: str,
        parent_id: uuid.UUID | None,
        fondo_nombre: str,
        fecha_extrema_inicial: date,
        fecha_extrema_final: date,
        justificacion_valoracion: str,
        archivo_central_years: int,
    ) -> TrdSerie:
        """Gemela de `create_trd_serie_version` (D1: fila NUEVA, nunca
        `UPDATE` de la vigente). `archivo_gestion_years` NULL, mismo motivo
        que `create_tvd_agrupacion`."""
        await self._set_search_path()
        row = await self._conn.fetchrow(
            """
            INSERT INTO trd_series (
                tipo_instrumento, code, name, description,
                disposition, parent_id, archivo_central_years,
                version, supersede_a, created_by, fondo_nombre,
                fecha_extrema_inicial, fecha_extrema_final, justificacion_valoracion, valid_from
            )
            VALUES ('TVD', $1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12, $13, $14::date)
            RETURNING *
            """,
            code,
            name,
            description,
            disposition,
            parent_id,
            archivo_central_years,
            version,
            supersede_a,
            created_by,
            fondo_nombre,
            fecha_extrema_inicial,
            fecha_extrema_final,
            justificacion_valoracion,
            local_today(),
        )
        return _row_to_trd_serie(row)

    async def update_tvd_agrupacion(
        self,
        agrupacion_id: uuid.UUID,
        *,
        name: str | None,
        description: str | None,
        archivo_central_years: int | None,
        disposition: str | None,
        fondo_nombre: str | None,
        fecha_extrema_inicial: date | None,
        fecha_extrema_final: date | None,
        justificacion_valoracion: str | None,
        clear_description: bool = False,
    ) -> TrdSerie | None:
        """`PATCH /api/v1/tvd/{id}` (ADR-026): gemela de `update_trd_serie`,
        campos propios de TVD además de los compartidos. Igual que la TRD,
        solo llamable por el servicio sobre `borrador` -- el trigger
        append-only es el cinturón de seguridad de motor."""
        await self._set_search_path()

        assignments: list[str] = []
        params: list[object] = []
        idx = 1

        def _add(column: str, value: object) -> None:
            nonlocal idx
            assignments.append(f"{column} = ${idx}")
            params.append(value)
            idx += 1

        if name is not None:
            _add("name", name)
        if description is not None:
            _add("description", description)
        elif clear_description:
            assignments.append("description = NULL")
        if archivo_central_years is not None:
            _add("archivo_central_years", archivo_central_years)
        if disposition is not None:
            _add("disposition", disposition)
        if fondo_nombre is not None:
            _add("fondo_nombre", fondo_nombre)
        if fecha_extrema_inicial is not None:
            _add("fecha_extrema_inicial", fecha_extrema_inicial)
        if fecha_extrema_final is not None:
            _add("fecha_extrema_final", fecha_extrema_final)
        if justificacion_valoracion is not None:
            _add("justificacion_valoracion", justificacion_valoracion)

        if not assignments:
            return await self.get_tvd_agrupacion_by_id(agrupacion_id)

        set_clause = ", ".join(assignments)
        params.append(agrupacion_id)

        row = await self._conn.fetchrow(
            f"""
            UPDATE trd_series
               SET {set_clause}
             WHERE id = ${idx}
            RETURNING *
            """,
            *params,
        )
        return _row_to_trd_serie(row) if row is not None else None

    async def get_trd_serie_vigente_by_code(self, code: str) -> TrdSerie | None:
        """La versión que gobierna HOY el código de serie (ADR-025 D1/D5):
        `estado IN ('convalidada','migrada') AND valid_to IS NULL`. El índice
        parcial único `ux_trd_series_vigente` garantiza que a lo sumo una fila
        cumple esto por código -- no hay ambigüedad que resolver aquí."""
        await self._set_search_path()
        row = await self._conn.fetchrow(
            """
            SELECT * FROM trd_series
             WHERE code = $1 AND estado IN ('convalidada', 'migrada') AND valid_to IS NULL
            """,
            code,
        )
        return _row_to_trd_serie(row) if row is not None else None

    async def get_trd_serie_ultima_by_code(self, code: str) -> TrdSerie | None:
        """Última versión (por número, CUALQUIER estado) de `code` (ADR-025,
        migración 038 -- hallazgo #3): respaldo de `get_trd_serie_vigente_by_code`
        cuando un código quedó SIN vigente (todas sus versiones `derogada`).
        Sin esta consulta, `create_trd_serie_version` respondería `404`
        permanente y el código de serie quedaría sin ningún camino de vuelta
        -- ni siquiera para abrir un `borrador` nuevo que se pueda convalidar."""
        await self._set_search_path()
        row = await self._conn.fetchrow(
            "SELECT * FROM trd_series WHERE code = $1 ORDER BY version DESC LIMIT 1",
            code,
        )
        return _row_to_trd_serie(row) if row is not None else None

    async def count_expedientes_open_por_trd_serie_code(self, code: str) -> int:
        """ADR-025, migración 038 -- hallazgo #3: guarda de `derogar` (baja
        explícita SIN sucesora). Un expediente `open` NO está amarrado a una
        fila concreta (D3: `trd_serie_id` FLOTA hasta el cierre) -- lo que
        importa es el CÓDIGO, porque `close_expediente` re-resuelve por
        código en ese instante. Derogar el único código vigente mientras hay
        expedientes abiertos bajo él los dejaría sin ningún instrumento que
        pueda gobernar su cierre.

        `expedientes.trd_serie_code` (denormalización de D3) solo se escribe
        al CERRAR -- mientras `open`, la columna está NULL, así que filtrar
        por ella aquí no encontraría nada. Se resuelve el código con un JOIN
        contra `trd_series` a través de `trd_serie_id` (la fila CONCRETA que
        el expediente trae arrastrada, sea cual sea su versión) en vez de
        filtrar por `trd_serie_code`."""
        await self._set_search_path()
        return await self._conn.fetchval(
            """
            SELECT COUNT(*)
              FROM expedientes e
              JOIN trd_series s ON s.id = e.trd_serie_id
             WHERE s.code = $1 AND e.status = 'open'
            """,
            code,
        )

    async def create_trd_serie_version(
        self,
        *,
        code: str,
        version: int,
        supersede_a: uuid.UUID,
        created_by: uuid.UUID | None,
        name: str,
        description: str | None,
        disposition: str,
        parent_id: uuid.UUID | None,
        archivo_gestion_years: int,
        archivo_central_years: int,
    ) -> TrdSerie:
        """Inserta la versión N+1 como fila NUEVA (ADR-025 D1): nunca un
        `UPDATE` de la fila vigente. `estado` no se especifica -- cae al
        DEFAULT de columna `'borrador'` (037), consistente con `create_trd_serie`."""
        await self._set_search_path()
        row = await self._conn.fetchrow(
            """
            INSERT INTO trd_series (
                code, name, description,
                disposition, parent_id, archivo_gestion_years, archivo_central_years,
                version, supersede_a, created_by, valid_from
            )
            VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11::date)
            RETURNING *
            """,
            code,
            name,
            description,
            disposition,
            parent_id,
            archivo_gestion_years,
            archivo_central_years,
            version,
            supersede_a,
            created_by,
            local_today(),
        )
        return _row_to_trd_serie(row)

    async def update_trd_serie(
        self,
        serie_id: uuid.UUID,
        *,
        name: str | None,
        description: str | None,
        disposition: str | None,
        archivo_gestion_years: int | None = None,
        archivo_central_years: int | None = None,
        clear_description: bool = False,
    ) -> TrdSerie | None:
        """Edición EN SITIO. Solo llamable por el servicio sobre una fila en
        `borrador` (ADR-025 D1).
        El trigger `trg_trd_series_append_only` es el cinturón de seguridad
        de motor; este método no repite esa validación, confía en el gate del
        servicio (`ArchiveService.update_trd_serie`) para devolver un 409
        legible en vez de una excepción cruda de Postgres. `is_active` YA NO
        es aceptado aquí (ADR-025 contrato API): la baja de una versión es
        `derogar`, Increment 2 -- ver ADR-025 §"Contratos de API afectados"."""
        await self._set_search_path()

        assignments: list[str] = []
        params: list[object] = []
        idx = 1

        if name is not None:
            assignments.append(f"name = ${idx}")
            params.append(name)
            idx += 1
        if description is not None:
            assignments.append(f"description = ${idx}")
            params.append(description)
            idx += 1
        elif clear_description:
            assignments.append("description = NULL")
        if archivo_gestion_years is not None:
            assignments.append(f"archivo_gestion_years = ${idx}")
            params.append(archivo_gestion_years)
            idx += 1
        if archivo_central_years is not None:
            assignments.append(f"archivo_central_years = ${idx}")
            params.append(archivo_central_years)
            idx += 1
        if disposition is not None:
            assignments.append(f"disposition = ${idx}")
            params.append(disposition)
            idx += 1

        if not assignments:
            return await self.get_trd_serie_by_id(serie_id)

        set_clause = ", ".join(assignments)
        params.append(serie_id)

        row = await self._conn.fetchrow(
            f"""
            UPDATE trd_series
               SET {set_clause}
             WHERE id = ${idx}
            RETURNING *
            """,
            *params,
        )
        return _row_to_trd_serie(row) if row is not None else None

    async def code_tiene_subseries(self, code: str) -> bool:
        """¿Alguna versión de la serie `code` tiene subseries colgando? (C-4/C6)

        Las subseries apuntan a la FILA-versión del padre, no al código, así que la
        pregunta correcta para el tope de dos niveles es por código: una serie con
        subseries no puede pasar a ser, ella misma, subserie."""
        await self._set_search_path()
        return bool(
            await self._conn.fetchval(
                """
                SELECT EXISTS (
                    SELECT 1 FROM trd_series h JOIN trd_series p ON p.id = h.parent_id
                     WHERE p.code = $1
                )
                """,
                code,
            )
        )

    # ------------------------------------------------------------------
    # Dependencias productoras de la serie TRD (C-4/C8, ADR-040, migración 070)
    # ------------------------------------------------------------------

    async def lookup_dependencias(self, codigos: list[int]) -> list[asyncpg.Record]:
        """`codigo, nombre, activo` de las dependencias citadas. La tabla es de
        tenant-service (mismo schema, sin FK): si no existe, `UndefinedTableError`
        sube al servicio, que responde 503 -- escribir una productora sin poder
        comprobarla sería una afirmación no verificada.

        `FOR SHARE`: debe llamarse DENTRO de la transacción del acto. Bloquea las filas leídas
        hasta el commit, así que tenant-service no puede desactivar la dependencia (su `PATCH`
        la toma `FOR UPDATE`) entre esta comprobación y la escritura de la productora."""
        await self._set_search_path()
        return list(
            await self._conn.fetch(
                "SELECT codigo, nombre, activo FROM dependencias WHERE codigo = ANY($1::int[]) FOR SHARE",
                codigos,
            )
        )

    # ── TCA (ADR-055 §2) ─────────────────────────────────────────────────────
    # Contenido de la versión: el trigger `trg_trd_tca_append_only` niega escribirla
    # fuera de `borrador`; el servicio lo responde antes con 409.

    _TCA_COLS = "trd_serie_id, access_level, reserve_cause, legal_norm, reserve_term_months, updated_at"

    async def get_tca(self, serie_id: uuid.UUID) -> dict[str, Any] | None:
        await self._set_search_path()
        row = await self._conn.fetchrow(
            f"SELECT {self._TCA_COLS} FROM trd_series_tca WHERE trd_serie_id = $1", serie_id
        )
        return dict(row) if row else None

    async def get_tca_many(self, serie_ids: list[uuid.UUID]) -> dict[uuid.UUID, dict[str, Any]]:
        if not serie_ids:
            return {}
        await self._set_search_path()
        rows = await self._conn.fetch(
            f"SELECT {self._TCA_COLS} FROM trd_series_tca WHERE trd_serie_id = ANY($1::uuid[])",
            serie_ids,
        )
        return {r["trd_serie_id"]: dict(r) for r in rows}

    async def upsert_tca(
        self,
        serie_id: uuid.UUID,
        *,
        access_level: int,
        reserve_cause: str | None,
        legal_norm: str | None,
        reserve_term_months: int | None,
    ) -> dict[str, Any]:
        await self._set_search_path()
        row = await self._conn.fetchrow(
            f"""
            INSERT INTO trd_series_tca (trd_serie_id, access_level, reserve_cause, legal_norm, reserve_term_months)
            VALUES ($1, $2, $3, $4, $5)
            ON CONFLICT (trd_serie_id) DO UPDATE
               SET access_level = EXCLUDED.access_level,
                   reserve_cause = EXCLUDED.reserve_cause,
                   legal_norm = EXCLUDED.legal_norm,
                   reserve_term_months = EXCLUDED.reserve_term_months,
                   updated_at = now()
            RETURNING {self._TCA_COLS}
            """,
            serie_id,
            access_level,
            reserve_cause,
            legal_norm,
            reserve_term_months,
        )
        return dict(row)

    async def delete_tca(self, serie_id: uuid.UUID) -> bool:
        await self._set_search_path()
        status = await self._conn.execute("DELETE FROM trd_series_tca WHERE trd_serie_id = $1", serie_id)
        return status.endswith(" 1")

    async def copy_tca(self, *, from_serie_id: uuid.UUID, to_serie_id: uuid.UUID) -> None:
        """La versión nueva nace con la TCA de la que sustituye (es contenido de la versión)."""
        await self._set_search_path()
        await self._conn.execute(
            """
            INSERT INTO trd_series_tca (trd_serie_id, access_level, reserve_cause, legal_norm, reserve_term_months)
            SELECT $2, access_level, reserve_cause, legal_norm, reserve_term_months
              FROM trd_series_tca WHERE trd_serie_id = $1
            """,
            from_serie_id,
            to_serie_id,
        )

    async def set_productoras(
        self, serie_id: uuid.UUID, items: list[tuple[int, str]]
    ) -> None:
        """REEMPLAZA la lista de productoras de una versión (solo `borrador`: el trigger
        de la 070 es el cinturón de motor). `items` = `(codigo, nombre vigente)`."""
        await self._set_search_path()
        await self._conn.execute(
            "DELETE FROM trd_serie_dependencia_productora WHERE trd_serie_id = $1", serie_id
        )
        if items:
            await self._conn.executemany(
                "INSERT INTO trd_serie_dependencia_productora "
                "(trd_serie_id, dependencia_codigo, dependencia_nombre) VALUES ($1, $2, $3)",
                [(serie_id, codigo, nombre[:100]) for codigo, nombre in items],
            )

    async def get_productoras(
        self, serie_ids: list[uuid.UUID]
    ) -> dict[uuid.UUID, list[dict[str, Any]]]:
        """Productoras por versión de serie, ordenadas por código. Una versión sin
        filas no aparece en el diccionario."""
        if not serie_ids:
            return {}
        await self._set_search_path()
        rows = await self._conn.fetch(
            """
            SELECT trd_serie_id, dependencia_codigo, dependencia_nombre, ruta_convalidada
              FROM trd_serie_dependencia_productora
             WHERE trd_serie_id = ANY($1::uuid[])
             ORDER BY trd_serie_id, dependencia_codigo
            """,
            serie_ids,
        )
        out: dict[uuid.UUID, list[dict[str, Any]]] = {}
        for r in rows:
            ruta = r["ruta_convalidada"]
            if isinstance(ruta, (str, bytes)):
                ruta = json.loads(ruta)
            out.setdefault(r["trd_serie_id"], []).append(
                {
                    "dependencia_codigo": r["dependencia_codigo"],
                    "dependencia_nombre": r["dependencia_nombre"],
                    "ruta_convalidada": ruta,
                }
            )
        return out

    async def count_productoras(self, serie_id: uuid.UUID) -> int:
        await self._set_search_path()
        return int(
            await self._conn.fetchval(
                "SELECT count(*) FROM trd_serie_dependencia_productora WHERE trd_serie_id = $1",
                serie_id,
            )
            or 0
        )

    async def fill_ruta_convalidada(
        self, serie_id: uuid.UUID, rutas: dict[int, list[dict[str, Any]]]
    ) -> int:
        """Fija UNA vez la ruta del organigrama vigente al convalidar (el trigger de la
        070 impide reescribirla; el `IS NULL` hace el UPDATE idempotente)."""
        await self._set_search_path()
        n = 0
        for codigo, ruta in rutas.items():
            res = await self._conn.execute(
                "UPDATE trd_serie_dependencia_productora SET ruta_convalidada = $3::jsonb "
                "WHERE trd_serie_id = $1 AND dependencia_codigo = $2 AND ruta_convalidada IS NULL",
                serie_id,
                codigo,
                json.dumps(ruta),
            )
            n += int(res.rsplit(" ", 1)[-1]) if isinstance(res, str) else 0
        return n

    #: Tope de profundidad al subir por el organigrama. El de una entidad real son
    #: pocos niveles; esto solo acota la recursión ante un dato corrupto.
    ORGANIGRAMA_PROFUNDIDAD_MAX = 32

    async def organigrama_hacia_arriba(
        self, codigos: list[int] | None = None
    ) -> list[asyncpg.Record]:
        """Para cada dependencia (o solo las de `codigos`), su cadena hasta la raíz.

        Se SUBE desde cada nodo en vez de bajar desde las raíces: bajando, los nodos de
        un ciclo (ninguno es raíz) no se alcanzan jamás y el cuadro saldría incompleto
        sin avisar -- el mismo defecto de `/dependencias/tree`. `CYCLE` marca el nodo
        repetido; nunca se omite en silencio (el servicio responde 409)."""
        await self._set_search_path()
        return list(
            await self._conn.fetch(
                """
                WITH RECURSIVE sube AS (
                    SELECT d.id AS origen, d.id, d.parent_id, d.codigo, d.sigla,
                           d.nombre, d.activo, 1 AS prof
                      FROM dependencias d
                     WHERE $1::int[] IS NULL OR d.codigo = ANY($1::int[])
                    UNION ALL
                    SELECT s.origen, p.id, p.parent_id, p.codigo, p.sigla,
                           p.nombre, p.activo, s.prof + 1
                      FROM sube s JOIN dependencias p ON p.id = s.parent_id
                     WHERE s.prof < $2
                ) CYCLE id SET es_ciclo USING ruta
                SELECT o.codigo AS origen_codigo, s.codigo, s.sigla, s.nombre, s.activo,
                       s.prof, s.es_ciclo, (s.parent_id IS NOT NULL) AS tiene_padre
                  FROM sube s JOIN dependencias o ON o.id = s.origen
                 ORDER BY o.codigo, s.prof
                """,
                codigos,
                self.ORGANIGRAMA_PROFUNDIDAD_MAX,
            )
        )

    async def cuadro_series(
        self, *, incluir_borradores: bool
    ) -> tuple[list[asyncpg.Record], list[asyncpg.Record]]:
        """`(series, subseries)` TRD que entran al cuadro: la versión VIGENTE por código
        (mismo criterio que `get_trd_serie_vigente_by_code`) y, con `incluir_borradores`,
        también la que está en trámite. Las subseries traen `parent_code`: se agrupan
        por el CÓDIGO del padre porque `parent_id` apunta a la versión que era vigente
        cuando se crearon."""
        await self._set_search_path()
        filtro = (
            "((s.estado IN ('convalidada','migrada') AND s.valid_to IS NULL) "
            "OR ($1::bool AND s.estado IN ('borrador','aprobada')))"
        )
        series = await self._conn.fetch(
            f"""
            SELECT s.id, s.code, s.name, s.version, s.estado, s.disposition,
                   s.archivo_gestion_years, s.archivo_central_years
              FROM v_trd_series s
             WHERE s.parent_id IS NULL AND {filtro}
             ORDER BY s.code, s.version
            """,
            incluir_borradores,
        )
        subseries = await self._conn.fetch(
            f"""
            SELECT s.id, s.code, s.name, s.version, s.estado, s.disposition,
                   s.archivo_gestion_years, s.archivo_central_years, p.code AS parent_code
              FROM v_trd_series s JOIN v_trd_series p ON p.id = s.parent_id
             WHERE {filtro}
             ORDER BY s.code, s.version
            """,
            incluir_borradores,
        )
        return list(series), list(subseries)

    # ------------------------------------------------------------------
    # Circuito de convalidación (ADR-025, Increment 2): aprobar/convalidar/
    # derogar. Cada `UPDATE` cierra su `WHERE` con el estado de ORIGEN
    # esperado (mismo patrón fail-closed que `transition_expediente`, H3):
    # devuelve `None` si la fila ya no está en ese estado -- otra petición
    # concurrente ganó la carrera -- en vez de aplicar la transición sobre un
    # estado que el llamante ya no observó. El SERVICE valida la transición
    # ANTES (fail-fast, 409 legible); este `WHERE` es el cinturón de
    # seguridad de motor para la carrera, no la primera línea de defensa.
    # ------------------------------------------------------------------

    async def get_trd_serie_by_code_version(
        self, code: str, version: int
    ) -> TrdSerie | None:
        await self._set_search_path()
        row = await self._conn.fetchrow(
            "SELECT * FROM trd_series WHERE code = $1 AND version = $2", code, version
        )
        return _row_to_trd_serie(row) if row is not None else None

    async def aprobar_trd_serie(
        self,
        serie_id: uuid.UUID,
        *,
        acta_comite: str,
        fecha_aprobacion_comite: date,
    ) -> TrdSerie | None:
        """`borrador -> aprobada` (ADR-025, Increment 2). Migración 038
        (hallazgo #5): escribe el PRIMER acto del circuito (aprobación del
        Comité) -- antes solo cambiaba `estado`, y `fecha_aprobacion_comite`
        quedaba vestigial porque ningún camino de código la poblaba. El
        trigger `trg_trd_series_append_only` no restringe nada sobre una
        fila TODAVÍA en `borrador`."""
        await self._set_search_path()
        row = await self._conn.fetchrow(
            """
            UPDATE trd_series
               SET estado                  = 'aprobada',
                   acta_comite              = $2,
                   fecha_aprobacion_comite  = $3
             WHERE id = $1 AND estado = 'borrador'
            RETURNING *
            """,
            serie_id,
            acta_comite,
            fecha_aprobacion_comite,
        )
        return _row_to_trd_serie(row) if row is not None else None

    async def devolver_trd_serie_a_borrador(self, serie_id: uuid.UUID) -> TrdSerie | None:
        """`aprobada -> borrador` (ADR-025, migración 038 -- hallazgo #1 del
        dictamen: "devolver con observaciones" es un paso ORDINARIO del
        procedimiento, no un callejón sin salida que empuje a declarar una
        convalidación falsa para desatascar el instrumento). Limpia
        `acta_comite`/`fecha_aprobacion_comite`: la aprobación que se
        devuelve queda VOID -- el contenido se va a editar, así que esa
        aprobación ya no describe lo que finalmente se apruebe/convalide."""
        await self._set_search_path()
        row = await self._conn.fetchrow(
            """
            UPDATE trd_series
               SET estado                  = 'borrador',
                   acta_comite              = NULL,
                   fecha_aprobacion_comite  = NULL
             WHERE id = $1 AND estado = 'aprobada'
            RETURNING *
            """,
            serie_id,
        )
        return _row_to_trd_serie(row) if row is not None else None

    async def registrar_rusd_trd_serie(
        self,
        serie_id: uuid.UUID,
        *,
        rusd_radicado: str | None,
        fecha_publicacion: date | None,
    ) -> TrdSerie | None:
        """`POST /trd/{code}/versiones/{version}/registrar-rusd` (ADR-025,
        migración 038 -- hallazgo #4). Solo sobre `convalidada`; el `SET`
        usa `COALESCE(columna, $n)` para rellenar EXCLUSIVAMENTE de NULL a
        un valor -- si la columna ya tenía un valor, `COALESCE` la deja
        intacta (no-op silencioso) y es el SERVICE quien detecta ese caso
        ANTES de llamar aquí para devolver un 409 legible (mismo patrón que
        el resto del circuito: el trigger de la 038 es el cinturón de
        seguridad de motor, no la primera línea de defensa)."""
        await self._set_search_path()
        row = await self._conn.fetchrow(
            """
            UPDATE trd_series
               SET rusd_radicado     = COALESCE(rusd_radicado, $2),
                   fecha_publicacion = COALESCE(fecha_publicacion, $3)
             WHERE id = $1 AND estado = 'convalidada'
            RETURNING *
            """,
            serie_id,
            rusd_radicado,
            fecha_publicacion,
        )
        return _row_to_trd_serie(row) if row is not None else None

    async def convalidar_trd_serie_desde_aprobada(
        self,
        serie_id: uuid.UUID,
        *,
        acto_administrativo: str,
        fecha_convalidacion: date,
        instancia_convalidante: str,
        rusd_radicado: str | None,
        fecha_publicacion: date | None,
    ) -> TrdSerie | None:
        """`aprobada -> convalidada` (circuito normal, ADR-025 D2/Increment
        2). `valid_to` permanece NULL: esta es la versión que pasa a ser la
        VIGENTE (`ux_trd_series_vigente`) -- la derogación de la versión
        previa es una fila DISTINTA (`derogar_vigente_por_code`), y debe
        ejecutarse ANTES de este `UPDATE` en la misma transacción para que el
        índice único parcial nunca vea dos filas vigentes simultáneas."""
        await self._set_search_path()
        row = await self._conn.fetchrow(
            """
            UPDATE trd_series
               SET estado                  = 'convalidada',
                   acto_administrativo     = $2,
                   fecha_convalidacion     = $3,
                   instancia_convalidante  = $4,
                   rusd_radicado           = $5,
                   fecha_publicacion       = $6
             WHERE id = $1 AND estado = 'aprobada'
            RETURNING *
            """,
            serie_id,
            acto_administrativo,
            fecha_convalidacion,
            instancia_convalidante,
            rusd_radicado,
            fecha_publicacion,
        )
        return _row_to_trd_serie(row) if row is not None else None

    async def convalidar_trd_serie_desde_migrada(
        self,
        serie_id: uuid.UUID,
        *,
        acto_administrativo: str,
        fecha_convalidacion: date,
        instancia_convalidante: str,
        rusd_radicado: str | None,
        fecha_publicacion: date | None,
    ) -> TrdSerie | None:
        """`migrada -> convalidada` (D6, ratificación): la MISMA fila, sin
        crear versión nueva ni derogar nada -- el contenido no cambió; lo
        único que se registra es el acto administrativo que ya existía en
        papel."""
        await self._set_search_path()
        row = await self._conn.fetchrow(
            """
            UPDATE trd_series
               SET estado                  = 'convalidada',
                   acto_administrativo     = $2,
                   fecha_convalidacion     = $3,
                   instancia_convalidante  = $4,
                   rusd_radicado           = $5,
                   fecha_publicacion       = $6
             WHERE id = $1 AND estado = 'migrada'
            RETURNING *
            """,
            serie_id,
            acto_administrativo,
            fecha_convalidacion,
            instancia_convalidante,
            rusd_radicado,
            fecha_publicacion,
        )
        return _row_to_trd_serie(row) if row is not None else None

    async def derogar_vigente_por_code(
        self, code: str, *, exclude_id: uuid.UUID
    ) -> TrdSerie | None:
        """Deroga la versión VIGENTE actual de `code` (si existe) -- usado al
        convalidar la versión N+1 (`aprobada -> convalidada`), SIEMPRE antes
        de promover la nueva a vigente (ver docstring de
        `convalidar_trd_serie_desde_aprobada`). `exclude_id` evita
        auto-derogar la propia fila que se está convalidando en el caso
        límite de que ya compartiera código/estuviera marcada vigente."""
        await self._set_search_path()
        row = await self._conn.fetchrow(
            """
            UPDATE trd_series
               SET estado = 'derogada', valid_to = $3::date, is_active = false
             WHERE code = $1 AND estado IN ('convalidada', 'migrada')
               AND valid_to IS NULL AND id <> $2
            RETURNING *
            """,
            code,
            exclude_id,
            local_today(),
        )
        return _row_to_trd_serie(row) if row is not None else None

    async def derogar_trd_serie(self, serie_id: uuid.UUID) -> TrdSerie | None:
        """`convalidada`/`migrada` -> `derogada` (baja explícita del
        instrumento, ADR-025 Increment 2)."""
        await self._set_search_path()
        row = await self._conn.fetchrow(
            """
            UPDATE trd_series
               SET estado = 'derogada', valid_to = $2::date, is_active = false
             WHERE id = $1 AND estado IN ('convalidada', 'migrada')
            RETURNING *
            """,
            serie_id,
            local_today(),
        )
        return _row_to_trd_serie(row) if row is not None else None

    async def repoint_tipos_documentales(
        self, *, old_serie_id: uuid.UUID, new_serie_id: uuid.UUID
    ) -> tuple[int, int]:
        """Cierra el aviso #3 de ADR-025 §"Impacto en lo existente": al
        convalidar la versión N+1 (que deroga la N), `tipos_documentales`
        apunta a la FILA, no al código -- sin este re-apuntado quedarían
        huérfanos de la versión derogada. `UPDATE`, nunca clonación.

        Hallazgo de seguridad (Media): `UNIQUE (trd_serie_id, code)` revienta
        con `UniqueViolationError` si la versión nueva YA tiene un tipo
        documental con el mismo `code` (flujo LEGÍTIMO: alguien definió los
        tipos de la versión nueva antes de convalidarla). El `NOT EXISTS`
        excluye esas filas del `UPDATE` en vez de fallar -- se devuelve
        `(re_apuntados, omitidos_por_colision)` para que el caller lo audite;
        `UniqueViolationError` queda como red de seguridad residual (si
        aparece de todas formas, es un bug de esta condición, no un caso
        esperado) y el SERVICE la traduce a 409."""
        await self._set_search_path()
        moved = await self._conn.execute(
            """
            UPDATE tipos_documentales AS t
               SET trd_serie_id = $2
             WHERE t.trd_serie_id = $1
               AND NOT EXISTS (
                     SELECT 1 FROM tipos_documentales x
                      WHERE x.trd_serie_id = $2 AND x.code = t.code
                   )
            """,
            old_serie_id,
            new_serie_id,
        )
        skipped: int = await self._conn.fetchval(
            """
            SELECT COUNT(*) FROM tipos_documentales t
             WHERE t.trd_serie_id = $1
               AND EXISTS (
                     SELECT 1 FROM tipos_documentales x
                      WHERE x.trd_serie_id = $2 AND x.code = t.code
                   )
            """,
            old_serie_id,
            new_serie_id,
        )
        return int(moved.split()[-1]), int(skipped)

    async def repoint_expediente_metadata_templates(
        self, *, old_serie_id: uuid.UUID, new_serie_id: uuid.UUID
    ) -> tuple[int, int]:
        """Gemela de `repoint_tipos_documentales` para
        `expediente_metadata_templates` (mismo aviso #3 del ADR, mismo
        hallazgo de seguridad): `UNIQUE (trd_serie_id, version)` + el índice
        parcial de la plantilla activa pueden colisionar si la versión nueva
        ya tiene sus propias plantillas."""
        await self._set_search_path()
        moved = await self._conn.execute(
            """
            UPDATE expediente_metadata_templates AS t
               SET trd_serie_id = $2
             WHERE t.trd_serie_id = $1
               AND NOT EXISTS (
                     SELECT 1 FROM expediente_metadata_templates x
                      WHERE x.trd_serie_id = $2 AND x.version = t.version
                   )
            """,
            old_serie_id,
            new_serie_id,
        )
        skipped: int = await self._conn.fetchval(
            """
            SELECT COUNT(*) FROM expediente_metadata_templates t
             WHERE t.trd_serie_id = $1
               AND EXISTS (
                     SELECT 1 FROM expediente_metadata_templates x
                      WHERE x.trd_serie_id = $2 AND x.version = t.version
                   )
            """,
            old_serie_id,
            new_serie_id,
        )
        return int(moved.split()[-1]), int(skipped)

    async def clear_revision_pendiente_por_serie(
        self, serie_id: uuid.UUID, *, motivo: str
    ) -> int:
        """D6 — ratificación (`migrada -> convalidada`): limpia
        `trd_revision_requerida`/`trd_revision_motivo` SOLO de los
        expedientes `closed`/`transferred` amarrados a `serie_id` cuyo
        motivo sea EXACTAMENTE `motivo` (por defecto, el caller pasa
        `'cerrado_bajo_serie_migrada'`) -- otros motivos
        (`cierre_sin_snapshot_de_retencion`, `serie_no_resoluble`) no se
        resuelven con esta ratificación y quedan intactos."""
        await self._set_search_path()
        result = await self._conn.execute(
            """
            UPDATE expedientes
               SET trd_revision_requerida = false, trd_revision_motivo = NULL
             WHERE trd_serie_id = $1
               AND status IN ('closed', 'transferred')
               AND trd_revision_requerida
               AND trd_revision_motivo = $2
            """,
            serie_id,
            motivo,
        )
        return int(result.split()[-1])

    async def list_expedientes_disposicion_vencida(
        self,
        *,
        offset: int,
        limit: int,
        max_clearance: int,
        fase: str,
        disposition_code: str | None = None,
        incluir_aplazados: bool = False,
    ) -> tuple[list[asyncpg.Record], int]:
        """`GET /trd/disposicion-vencida` (RF-TRD-08, 2026-08-28): expedientes
        cuyo calendario de retención ya venció.

        Lee el **snapshot congelado** (`expedientes.disposition`), nunca la
        fila viva de `trd_series`: el calendario que gobierna a un expediente
        es el que se congeló al cerrarlo (ADR-025 D3/D4), y una convalidación
        posterior no puede adelantar ni retrasar un vencimiento ya fijado.

        `fase`: `'gestion'` mira `fin_archivo_gestion` (toca transferir al
        archivo central) y `'central'` mira `fin_archivo_central` (toca la
        **disposición final**). Son dos colas distintas con dos actos
        distintos, y mezclarlas invitaría a ejecutar una disposición final
        sobre un expediente que solo debía cambiar de estante.

        **No-read-up en la MISMA condición que las filas** (RF-SEG-08). El
        `WHERE` se construye una vez y lo comparten el `COUNT` y la página:
        recortar solo las filas dejaría que el total delatara cuántos
        expedientes clasificados hay vencidos — la lección de la cola de
        anulaciones, donde el recuento era el punto delicado. `USUA_PERM_TRD`
        (gate del router) es ORTOGONAL al clearance, igual que en el gemelo
        `list_expedientes_revision_pendiente`.

        La comparación es `<= hoy`: «vencido» incluye el día en que vence, no
        solo los posteriores. «Hoy» es el de Colombia (`local_today`, `$2`), no
        el `CURRENT_DATE` de la sesión, que es UTC.
        """
        await self._set_search_path()
        # `fase` NUNCA viene cruda del cliente -- el router la restringe con un
        # `Literal`, y aquí se vuelve a resolver contra un mapa cerrado: lo que
        # se interpola es el nombre de una CLAVE de este módulo, no una entrada.
        campo = {"gestion": "fin_archivo_gestion", "central": "fin_archivo_central"}[fase]

        conditions = [
            "e.nivel_seguridad <= $1",
            "e.status IN ('closed', 'transferred')",
            "e.disposition IS NOT NULL",
            # El calendario puede no traer la fecha de esta fase (un snapshot
            # sin `archivo_central_years`, p. ej.): sin fecha no hay
            # vencimiento que afirmar, y afirmarlo sería inventarlo.
            f"e.disposition->>'{campo}' IS NOT NULL",
            f"(e.disposition->>'{campo}')::date <= $2::date",
            # R.4.9 (Modelo SGDEA): un vencimiento APLAZADO sale de la cola
            # activa hasta la fecha en que toca volver a mirarlo. No
            # desaparece —sigue consultable pidiendo `incluir_aplazados`— y
            # vuelve solo: un aplazamiento sin fecha de regreso sería un olvido
            # con mejor nombre, y por eso la fecha es obligatoria en la BD.
            (
                "(d.decision IS NULL OR d.decision <> 'aplazada'"
                " OR d.revisar_de_nuevo_el <= $2::date)"
                if not incluir_aplazados
                else "TRUE"
            ),
        ]
        params: list[object] = [max_clearance, local_today()]
        idx = 3
        if disposition_code is not None:
            conditions.append(f"e.disposition->>'disposition_code' = ${idx}")
            params.append(disposition_code)
            idx += 1
        where = " AND ".join(conditions)

        # La ÚLTIMA decisión sobre ESTE vencimiento concreto (no sobre «el
        # vencimiento vigente»): el `LATERAL` amarra por expediente + fase +
        # fecha, así que una decisión de 2026 no se lee como si autorizara el
        # vencimiento que una TRD reformulada ordene en 2030.
        #
        # El JOIN va en el COUNT **y** en la página, literalmente el mismo
        # texto: si solo estuviera en la página, el total contaría los
        # aplazados que la página oculta y el aviso de la pantalla mentiría.
        lateral = f"""
              LEFT JOIN LATERAL (
                  SELECT dd.decision, dd.motivo, dd.revisar_de_nuevo_el,
                         dd.decidido_por, dd.decidido_at
                    FROM disposicion_decisiones dd
                   WHERE dd.expediente_id = e.id
                     AND dd.fase = '{fase}'
                     AND dd.fecha_vencimiento = (e.disposition->>'{campo}')::date
                   ORDER BY dd.decidido_at DESC
                   LIMIT 1
              ) d ON TRUE
        """
        total: int = await self._conn.fetchval(
            f"SELECT COUNT(*) FROM expedientes e {lateral} WHERE {where}", *params
        )
        rows = await self._conn.fetch(
            f"""
            SELECT e.id, e.code, e.status, e.nivel_seguridad,
                   e.trd_serie_code, e.closed_at, e.disposition,
                   (e.disposition->>'{campo}')::date AS fecha_vencimiento,
                   $2::date - (e.disposition->>'{campo}')::date AS dias_vencido,
                   d.decision, d.motivo AS decision_motivo,
                   d.revisar_de_nuevo_el, d.decidido_por, d.decidido_at
              FROM expedientes e
              {lateral}
             WHERE {where}
             ORDER BY (e.disposition->>'{campo}')::date ASC, e.code ASC
             LIMIT ${idx} OFFSET ${idx + 1}
            """,
            *params,
            limit,
            offset,
        )
        return list(rows), total

    async def list_candidatos_eliminacion(
        self, expediente_ids: list[uuid.UUID], *, max_clearance: int
    ) -> list[asyncpg.Record]:
        """Todo lo necesario para JUZGAR si cada expediente puede entrar en un
        lote de eliminación (E04, RF-TRD-07). No decide: reúne.

        Trae, por expediente: su inventario, la última decisión sobre el
        vencimiento del archivo central. La retención del sello del contenido
        (ADR-050) es de storage: la añade `ArchiveService` con
        `storage_api.seal_retention_by_owner` (la más larga de los sellos del
        expediente). El sello del acta de transferencia no cuenta: es un
        instrumento de control y sobrevive al contenido como prueba.

        Acotado por clearance (RF-SEG-08): un expediente fuera de alcance
        simplemente no aparece, igual que no aparece en la cola. Quien no puede
        verlo tampoco puede proponer su eliminación.

        `radicados_incluidos` cuenta los vínculos vivos: es el volumen que se
        publica en el inventario, no el detalle (que no se publica nunca)."""
        await self._set_search_path()
        # Condición 6 (C-5 / C7, ADR-043): motivos de las retenciones legales ACTIVAS, en la MISMA
        # consulta (no en una comprobación previa). El registro es de storage-service (mismo
        # schema de tenant); si no existe, fail-closed: el centinela hace que el servicio rechace
        # con `estado_retencion_desconocido` en vez de admitir lo que no puede comprobar.
        hay_registro = await self._conn.fetchval(
            "SELECT to_regclass('preservacion_legal_hold') IS NOT NULL"
        )
        holds_expr = (
            "(SELECT string_agg(DISTINCT h.motivo_tipo, ',' ORDER BY h.motivo_tipo) "
            "   FROM preservacion_legal_hold h "
            "  WHERE h.expediente_id = e.id::text AND h.levantado_at IS NULL)"
            if hay_registro
            else "'__desconocido__'"
        )
        return list(
            await self._conn.fetch(
                f"""
                SELECT e.id, e.code, e.name, e.status, e.nivel_seguridad,
                       e.trd_serie_code, e.disposition,
                       {holds_expr} AS holds_activos,
                       -- Selección (S) con `conservar`: entra a la muestra que se conserva y
                       -- NUNCA entra a un lote de destrucción (migración 076).
                       EXISTS (SELECT 1 FROM expediente_valoracion_hold hv
                                WHERE hv.expediente_id = e.id AND hv.seleccion = 'conservar')
                           AS seleccionado_conservar,
                       e.fecha_extrema_inicial, e.fecha_extrema_final,
                       (e.disposition->>'fin_archivo_central')::date AS fecha_vencimiento,
                       d.decision,
                       (SELECT COUNT(*) FROM expediente_radicados er
                         WHERE er.expediente_id = e.id) AS radicados_incluidos,
                       (SELECT l.codigo
                          FROM eliminacion_lote_items li
                          JOIN eliminacion_lotes l ON l.id = li.lote_id
                         WHERE li.expediente_id = e.id
                           AND l.estado <> 'anulado'
                         LIMIT 1) AS lote_existente
                  FROM expedientes e
                  LEFT JOIN LATERAL (
                      SELECT dd.decision
                        FROM disposicion_decisiones dd
                       WHERE dd.expediente_id = e.id
                         AND dd.fase = 'central'
                         AND dd.fecha_vencimiento
                             = (e.disposition->>'fin_archivo_central')::date
                       ORDER BY dd.decidido_at DESC
                       LIMIT 1
                  ) d ON TRUE
                 WHERE e.id = ANY($1::uuid[])
                   AND e.nivel_seguridad <= $2
                """,
                expediente_ids,
                max_clearance,
            )
        )

    async def crear_lote_eliminacion(
        self, *, codigo: str, observaciones: str | None, creado_por: uuid.UUID
    ) -> asyncpg.Record:
        """Crea el lote en `borrador`. El inventario se añade aparte."""
        await self._set_search_path()
        return await self._conn.fetchrow(
            """
            INSERT INTO eliminacion_lotes (codigo, observaciones, creado_por)
            VALUES ($1, $2, $3)
            RETURNING *
            """,
            codigo,
            observaciones,
            creado_por,
        )

    async def add_item_lote_eliminacion(self, lote_id: uuid.UUID, item: dict) -> None:
        """Congela una fila del inventario. Ver la cabecera de la migración
        047: no es una copia por comodidad, es lo que se publica y lo que el
        acta describirá -- y el expediente va a dejar de existir."""
        await self._set_search_path()
        await self._conn.execute(
            """
            INSERT INTO eliminacion_lote_items (
                lote_id, expediente_id, expediente_code, expediente_nombre,
                trd_serie_code, disposition_code, fecha_vencimiento,
                fecha_extrema_inicial, fecha_extrema_final, nivel_seguridad,
                radicados_incluidos, seal_retain_until
            )
            VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12)
            """,
            lote_id,
            item["expediente_id"],
            item["expediente_code"],
            item["expediente_nombre"],
            item["trd_serie_code"],
            item["disposition_code"],
            item["fecha_vencimiento"],
            item["fecha_extrema_inicial"],
            item["fecha_extrema_final"],
            item["nivel_seguridad"],
            item["radicados_incluidos"],
            item["seal_retain_until"],
        )

    # -- C-5 / C14 (ADR-043): soporte documental de las constancias de firma inobtenible ---------

    async def soportes_citados_sin_huella(
        self, expediente_ids: list[uuid.UUID]
    ) -> list[uuid.UUID]:
        """Transferencias de las constancias vigentes que citan un anexo de los expedientes
        pero NO traen su huella SHA-256: la baja de soporte las rechaza (migración 076)."""
        await self._set_search_path()
        rows = await self._conn.fetch(
            """
            SELECT DISTINCT e.transferencia_id
              FROM transferencia_acta_firma_excepcion e
              JOIN expediente_radicados er ON er.radicado_id = e.referencia_radicado_id
             WHERE er.expediente_id = ANY($1::uuid[])
               AND e.referencia_anexo_id IS NOT NULL
               AND (e.referencia_anexo_sha256 IS NULL OR btrim(e.referencia_anexo_sha256) = '')
               AND NOT EXISTS (SELECT 1 FROM transferencia_acta_firma_excepcion_revocacion r
                                WHERE r.excepcion_id = e.id)
            """,
            expediente_ids,
        )
        return [r["transferencia_id"] for r in rows]

    async def congelar_soportes_citados(
        self, lote_id: uuid.UUID, expediente_ids: list[uuid.UUID]
    ) -> list[asyncpg.Record]:
        """Congela, al proponer, las constancias de firma inobtenible VIGENTES (no revocadas) cuyo
        radicado de soporte está en alguno de los expedientes admitidos. Es la BAJA DE SOPORTE que
        el Comité avala con el lote: hasta ese aval `v_anexo_citado_vigente` sigue bloqueando la
        purga del anexo. No rechaza nada: informa. Una constancia con varios expedientes del lote
        se congela UNA vez (PK `(lote_id, excepcion_id)`)."""
        await self._set_search_path()
        return list(
            await self._conn.fetch(
                """
                INSERT INTO eliminacion_lote_soporte_citado
                    (lote_id, expediente_id, excepcion_id, transferencia_id, rol, ordinal,
                     file_id, anexo_sha256)
                SELECT DISTINCT ON (e.id)
                       $1, er.expediente_id, e.id, e.transferencia_id, e.rol, e.ordinal,
                       e.referencia_anexo_id, e.referencia_anexo_sha256
                  FROM transferencia_acta_firma_excepcion e
                  JOIN expediente_radicados er ON er.radicado_id = e.referencia_radicado_id
                 WHERE er.expediente_id = ANY($2::uuid[])
                   AND e.referencia_anexo_id IS NOT NULL
                   AND NOT EXISTS (SELECT 1 FROM transferencia_acta_firma_excepcion_revocacion r
                                    WHERE r.excepcion_id = e.id)
                 ORDER BY e.id, er.expediente_id
                ON CONFLICT (lote_id, excepcion_id) DO NOTHING
                RETURNING expediente_id, excepcion_id, transferencia_id, rol, ordinal
                """,
                lote_id,
                expediente_ids,
            )
        )

    async def list_soportes_lote(
        self, lote_id: uuid.UUID, *, max_clearance: int | None = None
    ) -> list[asyncpg.Record]:
        """Las bajas de soporte del lote con el código del expediente del inventario. Con
        `max_clearance` se recorta por el nivel del ítem (no-read-up, como el inventario)."""
        await self._set_search_path()
        return list(
            await self._conn.fetch(
                """
                SELECT s.expediente_id, li.expediente_code, s.excepcion_id, s.transferencia_id,
                       s.rol, s.ordinal, s.soporte_eliminado_at
                  FROM eliminacion_lote_soporte_citado s
                  JOIN eliminacion_lote_items li
                    ON li.lote_id = s.lote_id AND li.expediente_id = s.expediente_id
                 WHERE s.lote_id = $1 AND ($2::int IS NULL OR li.nivel_seguridad <= $2)
                 ORDER BY li.expediente_code, s.transferencia_id, s.rol, s.ordinal
                """,
                lote_id,
                max_clearance,
            )
        )

    async def count_soportes_lote(self, lote_id: uuid.UUID) -> int:
        await self._set_search_path()
        return int(
            await self._conn.fetchval(
                "SELECT COUNT(*) FROM eliminacion_lote_soporte_citado WHERE lote_id = $1", lote_id
            )
        )

    async def soportes_bloqueantes_de_expediente(
        self, expediente_id: uuid.UUID
    ) -> list[asyncpg.Record]:
        """Constancias cuyo anexo sigue CITADO (vista contrato `v_anexo_citado_vigente`: ni
        revocadas ni con baja avalada) y cuyo radicado de soporte está en este expediente. Es la
        comprobación previa a la purga: evita el borrado PARCIAL que dejaría storage al negarse a
        mitad (la red final sigue siendo el gate de storage)."""
        await self._set_search_path()
        return list(
            await self._conn.fetch(
                """
                SELECT v.excepcion_id, v.transferencia_id, v.rol, v.ordinal
                  FROM v_anexo_citado_vigente v
                  JOIN transferencia_acta_firma_excepcion e ON e.id = v.excepcion_id
                  JOIN expediente_radicados er ON er.radicado_id = e.referencia_radicado_id
                 WHERE er.expediente_id = $1
                 ORDER BY v.transferencia_id, v.rol, v.ordinal
                """,
                expediente_id,
            )
        )

    async def marcar_soportes_eliminados(
        self, lote_id: uuid.UUID, expediente_id: uuid.UUID
    ) -> list[asyncpg.Record]:
        """Fija `soporte_eliminado_at` (único UPDATE admitido por el trigger de la 075)."""
        await self._set_search_path()
        return list(
            await self._conn.fetch(
                """
                UPDATE eliminacion_lote_soporte_citado
                   SET soporte_eliminado_at = now()
                 WHERE lote_id = $1 AND expediente_id = $2 AND soporte_eliminado_at IS NULL
                RETURNING excepcion_id, transferencia_id, rol, ordinal, file_id
                """,
                lote_id,
                expediente_id,
            )
        )

    async def get_lote_eliminacion(
        self, lote_id: uuid.UUID, *, max_clearance: int
    ) -> tuple[asyncpg.Record | None, list[asyncpg.Record]]:
        """El lote y su inventario, **acotado por clearance en los ítems**.

        El lote se ve entero (su código, su estado, su acta); lo que se recorta
        son las FILAS del inventario, igual que en cualquier otro listado de
        expedientes. Un lote puede así aparecer con menos ítems de los que
        tiene -- y por eso el total NO se recalcula contando lo devuelto: se
        expone aparte, para que nadie deduzca de una resta cuántos clasificados
        hay dentro."""
        await self._set_search_path()
        lote = await self._conn.fetchrow(
            "SELECT * FROM eliminacion_lotes WHERE id = $1", lote_id
        )
        if lote is None:
            return None, []
        items = await self._conn.fetch(
            """
            SELECT * FROM eliminacion_lote_items
             WHERE lote_id = $1 AND nivel_seguridad <= $2
             ORDER BY expediente_code
            """,
            lote_id,
            max_clearance,
        )
        return lote, list(items)

    async def publicar_lote_eliminacion(
        self, lote_id: uuid.UUID, *, publicado_hasta: date
    ) -> asyncpg.Record | None:
        """`borrador -> publicado` (RF-TRD-07, fase 2).

        El `WHERE ... AND estado = 'borrador'` cierra la transición contra una
        carrera: dos clics, un reintento del cliente o dos réplicas del gateway
        no pueden publicar dos veces ni publicar un lote ya avalado. Un `None`
        aquí significa que otro ganó, no que el lote no exista."""
        await self._set_search_path()
        return await self._conn.fetchrow(
            """
            UPDATE eliminacion_lotes
               SET estado = 'publicado', publicado_at = now(), publicado_hasta = $2
             WHERE id = $1 AND estado = 'borrador'
            RETURNING *
            """,
            lote_id,
            publicado_hasta,
        )

    async def avalar_lote_eliminacion(
        self,
        lote_id: uuid.UUID,
        *,
        acta_comite: str,
        fecha_aval: date,
        acto_administrativo: str,
        avalado_por: uuid.UUID,
    ) -> asyncpg.Record | None:
        """`publicado -> avalado` (RF-TRD-07, fase 3).

        La condición que de verdad importa está en el `WHERE`, no en la capa de
        servicio: **`publicado_hasta < hoy`**. Avalar mientras el
        plazo sigue abierto vacía de sentido la publicidad previa -- se estaría
        autorizando la destrucción antes de que venza el tiempo que la propia
        entidad dio para oponerse. Va aquí, en la MISMA sentencia que la
        transición, porque comprobarlo antes en Python y actualizar después
        deja una ventana en la que el plazo se lee abierto y se escribe cerrado
        (o al revés, en el cambio de día).

        `$7` (`local_today`) y no una fecha del cliente: el plazo lo mide el
        servidor, en el día de Colombia — no con el `CURRENT_DATE` de la
        sesión, que es UTC y cerraría el plazo a las 19:00. Por lo mismo, el
        día de publicación es el de `publicado_at` en esa zona (`$8`).

        **Separación de funciones (AREA-06-01)**: `creado_por <> $5` -- quien
        propuso el lote no lo avala. Va en la MISMA sentencia por la misma
        razón que el plazo: una comprobación previa en Python deja una ventana
        entre leer y escribir, y es el único punto donde el hecho de que el
        proponente y el avalador sean la misma persona se puede impedir sin
        depender de ninguna otra capa (ni el gateway ni el RBAC comparan
        actores).

        Un `None` no distingue «no existe» de «no está publicado» de «el plazo
        sigue abierto» de «el avalador es el proponente»; el diagnóstico lo
        compone el servicio con una lectura aparte, que solo EXPLICA -- la
        guarda sigue siendo esta."""
        await self._set_search_path()
        return await self._conn.fetchrow(
            f"""
            WITH {_noop_cte(6)}
            UPDATE eliminacion_lotes l
               SET estado = 'avalado',
                   acta_comite = $2,
                   fecha_aval = $3,
                   acto_administrativo = $4,
                   avalado_por = $5,
                   avalado_at = now()
             WHERE l.id = $1
               AND l.estado = 'publicado'
               AND l.publicado_hasta < $7::date
               -- ADR-035: la ventanilla es el canal de oposicion y estuvo cerrada
               -- mientras la entidad no fue operativa. El plazo se cuenta en dias
               -- OPERATIVOS: un dia tocado por una no-operatividad no corre.
               AND (
                   SELECT count(*)
                     FROM generate_series(
                              (l.publicado_at AT TIME ZONE $8)::date, $7::date - 1,
                              interval '1 day'
                          ) g(d)
                    WHERE NOT EXISTS (
                        SELECT 1 FROM noop n
                         WHERE n.desde < g.d::date + 1 AND n.hasta > g.d::date
                    )
               ) >= l.publicado_hasta - (l.publicado_at AT TIME ZONE $8)::date + 1
               AND l.creado_por <> $5
            RETURNING l.*
            """,
            lote_id,
            acta_comite,
            fecha_aval,
            acto_administrativo,
            avalado_por,
            self._tenant_slug,
            local_today(),
            str(local_zone()),
        )

    async def plazo_oposicion_efectivo(self, lote_id: uuid.UUID) -> asyncpg.Record | None:
        """Plazo de oposicion EFECTIVO de un lote publicado (ADR-035).

        Devuelve `plazo_efectivo_hasta` (ultimo dia del plazo ya extendido por
        los dias en que la entidad no fue operativa, suponiendo operativos los
        dias futuros) y `dias_suspendidos` (= efectivo - `publicado_hasta`). Lee
        los asientos `tenant.updated` de `public.audit_log`. Solo EXPLICA y
        declara en el acta: la guarda es el `WHERE` de `avalar_lote_eliminacion`,
        que usa el mismo `_noop_cte`. `None` si el lote no existe o no se publico."""
        await self._set_search_path()
        return await self._conn.fetchrow(
            f"""
            WITH {_noop_cte(2)},
            l AS (
                SELECT (publicado_at AT TIME ZONE $4)::date AS d0, publicado_hasta,
                       publicado_hasta - (publicado_at AT TIME ZONE $4)::date + 1 AS plazo
                  FROM eliminacion_lotes
                 WHERE id = $1 AND publicado_at IS NOT NULL
            ),
            dias AS (
                SELECT g.d::date AS dia,
                       NOT EXISTS (
                           SELECT 1 FROM noop n
                            WHERE n.desde < g.d::date + 1 AND n.hasta > g.d::date
                       ) AS operativo
                  FROM l, generate_series(
                           l.d0, GREATEST(l.publicado_hasta, $3::date) + l.plazo,
                           interval '1 day'
                       ) g(d)
            ),
            acum AS (
                SELECT dia,
                       count(*) FILTER (WHERE operativo) OVER (ORDER BY dia) AS corridos
                  FROM dias
            )
            SELECT l.publicado_hasta,
                   (SELECT min(dia) FROM acum WHERE corridos >= l.plazo)
                       AS plazo_efectivo_hasta
              FROM l
            """,
            lote_id,
            self._tenant_slug,
            local_today(),
            str(local_zone()),
        )

    async def anular_lote_eliminacion(
        self, lote_id: uuid.UUID, *, motivo: str, anulado_por: uuid.UUID
    ) -> asyncpg.Record | None:
        """`borrador | publicado | avalado -> anulado` (RF-TRD-07, fase 3).

        Se puede retirar un lote hasta el último momento, **pero nunca después
        de ejecutarlo**: lo ejecutado ya no existe, y marcarlo «anulado»
        afirmaría que no se destruyó algo que sí se destruyó. Por eso la
        condición se escribe por ADMISIÓN de los tres estados vivos y no
        negando `ejecutado`: un estado nuevo entra en el CHECK antes de que
        nadie se acuerde de esta línea, y con la lista negativa entraría
        además, callando."""
        await self._set_search_path()
        return await self._conn.fetchrow(
            """
            UPDATE eliminacion_lotes
               SET estado = 'anulado',
                   anulado_motivo = $2,
                   anulado_por = $3,
                   anulado_at = now()
             WHERE id = $1
               AND estado IN ('borrador', 'publicado', 'avalado')
            RETURNING *
            """,
            lote_id,
            motivo,
            anulado_por,
        )

    async def get_lote_estado(self, lote_id: uuid.UUID) -> asyncpg.Record | None:
        """Lectura de DIAGNÓSTICO: estado y plazo de publicidad, para explicar
        por qué una transición no se aplicó. No es una guarda -- la guarda es
        el `WHERE` de la propia transición (ver `avalar_lote_eliminacion`)."""
        await self._set_search_path()
        return await self._conn.fetchrow(
            """
            SELECT estado, publicado_hasta, creado_por, avalado_por,
                   (publicado_hasta IS NOT NULL AND publicado_hasta >= $2::date)
                       AS publicidad_abierta
              FROM eliminacion_lotes WHERE id = $1
            """,
            lote_id,
            local_today(),
        )

    # ------------------------------------------------------------------
    # Vista PÚBLICA del inventario (RF-TRD-07 fase 2, publicidad previa)
    # ------------------------------------------------------------------
    # El chokepoint es el ESTADO del lote, no un interruptor de despliegue.
    # Deliberadamente NO se reutiliza `public_interop_enabled` (la cosecha
    # OAI/CMIS): la política no es la misma -- publicar el registro de
    # correspondencia es una decisión de la entidad, y publicar el inventario
    # de lo que va a eliminar es una OBLIGACIÓN del procedimiento. Atarlas al
    # mismo interruptor dejaría a una entidad sin poder eliminar por no haber
    # activado una cosecha que no le interesa. Un chokepoint se reutiliza
    # cuando la política es la misma, no porque el nombre encaje.
    #
    # El chokepoint es «este lote LLEGÓ A PUBLICARSE» (`publicado_at IS NOT
    # NULL`) y no una lista de estados admitidos. La lista decía
    # ("publicado", "avalado", "ejecutado") y dejaba fuera un caso que sí
    # importa: un lote publicado que luego se ANULA desaparecía de la vista
    # pública, justo de quien leyó el inventario y podía estar esperando saber
    # en qué quedó su oposición. Escrito por la marca del acto, el caso no se
    # puede olvidar: `borrador` es el único estado sin `publicado_at`, así que
    # la condición admite exactamente lo que debe.
    _COND_PUBLICO = "l.publicado_at IS NOT NULL"

    async def list_lotes_publicos(self) -> list[asyncpg.Record]:
        """Lotes cuyo inventario es público. Incluye los ya `avalado` y
        `ejecutado` a propósito: la constancia de QUÉ se eliminó tiene que
        seguir siendo consultable después — es la cara pública de la lápida, y
        retirarla al ejecutar convertiría la publicidad previa en un trámite
        que se borra a sí mismo. Y también los `anulado` que se llegaron a
        publicar: la constancia de que algo NO se eliminó le importa a quien
        leyó que iba a eliminarse."""
        await self._set_search_path()
        return list(
            await self._conn.fetch(
                f"""
                SELECT l.id, l.codigo, l.estado, l.publicado_at, l.publicado_hasta,
                       l.fecha_aval, l.acto_administrativo, l.ejecutado_at,
                       (SELECT COUNT(*) FROM eliminacion_lote_items li
                         WHERE li.lote_id = l.id) AS total_items
                  FROM eliminacion_lotes l
                 WHERE {self._COND_PUBLICO}
                 ORDER BY l.publicado_at DESC
                """,
            )
        )

    async def get_lote_publico(
        self, lote_id: uuid.UUID
    ) -> tuple[asyncpg.Record | None, list[asyncpg.Record]]:
        """Un lote público con su inventario.

        **El recorte va en la FUENTE**, no en quien pinta: el `SELECT` no trae
        el nombre del expediente cuando su nivel de seguridad es superior a
        PÚBLICA. La fila SÍ sale —con su código, su serie, sus fechas extremas
        y su volumen—, porque omitirla dejaría de cumplir la publicidad previa
        justo sobre los expedientes que más importa que alguien pueda objetar;
        lo que se retiene es la DESCRIPCIÓN, que es donde vive el contenido
        («Historia laboral de …»). Se marca con `nombre_reservado` para que la
        pantalla lo DIGA en vez de dejar un hueco mudo."""
        await self._set_search_path()
        lote = await self._conn.fetchrow(
            f"""
            SELECT l.id, l.codigo, l.estado, l.publicado_at, l.publicado_hasta,
                   l.fecha_aval, l.acto_administrativo, l.ejecutado_at, l.observaciones,
                   l.anulado_motivo
              FROM eliminacion_lotes l
             WHERE l.id = $1 AND {self._COND_PUBLICO}
            """,
            lote_id,
        )
        if lote is None:
            return None, []
        items = await self._conn.fetch(
            """
            SELECT expediente_code,
                   CASE WHEN nivel_seguridad > 1 THEN NULL ELSE expediente_nombre END
                       AS expediente_nombre,
                   (nivel_seguridad > 1) AS nombre_reservado,
                   trd_serie_code, disposition_code, fecha_vencimiento,
                   fecha_extrema_inicial, fecha_extrema_final, radicados_incluidos
              FROM eliminacion_lote_items
             WHERE lote_id = $1
             ORDER BY expediente_code
            """,
            lote_id,
        )
        return lote, list(items)

    async def contar_items_lote(self, lote_id: uuid.UUID) -> int:
        """El total REAL de ítems del lote, sin recortar por clearance.

        Se expone a propósito junto al inventario recortado: si el total se
        recalculara contando lo devuelto, la resta entre lo que el lote dice
        tener y lo que se ve delataría cuántos expedientes clasificados
        contiene. Aquí el número honesto es el total; lo que se protege es el
        DETALLE."""
        await self._set_search_path()
        total: int = await self._conn.fetchval(
            "SELECT COUNT(*) FROM eliminacion_lote_items WHERE lote_id = $1", lote_id
        )
        return total

    async def list_lotes_eliminacion(
        self, *, estado: str | None, offset: int, limit: int
    ) -> tuple[list[asyncpg.Record], int]:
        """Listado de lotes. No se recorta por clearance: un lote **no es un
        expediente** -- su código, su estado y su acta no dicen nada del
        archivo. Lo que se recorta es su inventario, al abrirlo."""
        await self._set_search_path()
        cond = "TRUE" if estado is None else "estado = $1"
        params: list[object] = [] if estado is None else [estado]
        idx = len(params) + 1
        total: int = await self._conn.fetchval(
            f"SELECT COUNT(*) FROM eliminacion_lotes WHERE {cond}", *params
        )
        rows = await self._conn.fetch(
            f"""
            SELECT l.*,
                   (SELECT COUNT(*) FROM eliminacion_lote_items li
                     WHERE li.lote_id = l.id) AS total_items
              FROM eliminacion_lotes l
             WHERE {cond}
             ORDER BY l.creado_at DESC
             LIMIT ${idx} OFFSET ${idx + 1}
            """,
            *params,
            limit,
            offset,
        )
        return list(rows), total

    # ------------------------------------------------------------------
    # El ACTA de eliminación (RF-TRD-07 fase 4) -- conservación permanente
    # ------------------------------------------------------------------

    async def list_items_lote_completo(self, lote_id: uuid.UUID) -> list[asyncpg.Record]:
        """El inventario **entero**, sin recortar por clearance.

        Es la única lectura del inventario que no se acota, y a propósito: lo
        que construye el acta tiene que ser lo que se destruye. Un acta a la
        que le faltan los expedientes clasificados no da fe de nada. Lo que se
        acota es **quién puede leer el acta después** -- ver
        `ArchiveService.get_acta_eliminacion`."""
        await self._set_search_path()
        return list(
            await self._conn.fetch(
                "SELECT * FROM eliminacion_lote_items WHERE lote_id = $1 ORDER BY expediente_code",
                lote_id,
            )
        )

    async def mark_acta_eliminacion_seal_requested(self, lote_id: uuid.UUID, seal_id: uuid.UUID) -> int:
        """Anota el sello `elimination_act_signed` pedido. El `AND seal_requested_at IS NULL`
        cierra la carrera entre el disparo síncrono y la reconciliación: quien llega segundo
        afecta **cero filas** y no escribe un asiento fantasma."""
        await self._set_search_path()
        resultado: str = await self._conn.execute(
            """
            UPDATE eliminacion_acta_firma
               SET seal_requested_at = now(), seal_id = $2,
                   seal_request_ultimo_error = NULL, seal_request_proximo_at = NULL
             WHERE lote_id = $1 AND seal_requested_at IS NULL
            """,
            lote_id,
            seal_id,
        )
        return int(resultado.rsplit(" ", 1)[-1])

    async def bump_acta_eliminacion_seal_request(
        self,
        lote_id: uuid.UUID,
        *,
        motivo: str,
        proximo_at: datetime | None,
        agotado: bool,
    ) -> None:
        """Anota el fallo de la petición sin tocar la firma (el acta ya está firmada) y
        programa el reintento con el backoff que decide el servicio."""
        await self._set_search_path()
        await self._conn.execute(
            """
            UPDATE eliminacion_acta_firma
               SET seal_request_ultimo_error = $2,
                   seal_request_intentos = seal_request_intentos + 1,
                   seal_request_proximo_at = $3,
                   seal_request_agotado = $4
             WHERE lote_id = $1 AND seal_requested_at IS NULL
            """,
            lote_id,
            motivo,
            proximo_at,
            agotado,
        )

    async def list_acta_eliminacion_seal_pending(self, limit: int) -> list[asyncpg.Record]:
        """Actas de eliminación 'firmado' sin sello pedido, no agotadas y con el backoff
        cumplido."""
        await self._set_search_path()
        return list(
            await self._conn.fetch(
                """
                SELECT lote_id FROM eliminacion_acta_firma
                 WHERE estado = 'firmado' AND seal_requested_at IS NULL
                   AND seal_request_agotado = FALSE
                   AND (seal_request_proximo_at IS NULL OR seal_request_proximo_at <= now())
                 ORDER BY seal_request_proximo_at ASC NULLS FIRST
                 LIMIT $1
                """,
                limit,
            )
        )

    async def set_tombstones_file(self, lote_id: uuid.UUID, file_id: uuid.UUID) -> None:
        """Guarda el XML de lápidas del lote ejecutado (una sola vez)."""
        await self._set_search_path()
        await self._conn.execute(
            "UPDATE eliminacion_lotes SET tombstones_file_id = $2 "
            "WHERE id = $1 AND tombstones_file_id IS NULL",
            lote_id,
            file_id,
        )

    async def mark_tombstones_seal_requested(self, lote_id: uuid.UUID, seal_id: uuid.UUID) -> int:
        await self._set_search_path()
        resultado: str = await self._conn.execute(
            """
            UPDATE eliminacion_lotes
               SET tombstones_seal_requested_at = now(), tombstones_seal_id = $2,
                   tombstones_seal_request_ultimo_error = NULL,
                   tombstones_seal_request_proximo_at = NULL
             WHERE id = $1 AND tombstones_seal_requested_at IS NULL
            """,
            lote_id,
            seal_id,
        )
        return int(resultado.rsplit(" ", 1)[-1])

    async def bump_tombstones_seal_request(
        self,
        lote_id: uuid.UUID,
        *,
        motivo: str,
        proximo_at: datetime | None,
        agotado: bool,
    ) -> None:
        await self._set_search_path()
        await self._conn.execute(
            """
            UPDATE eliminacion_lotes
               SET tombstones_seal_request_ultimo_error = $2,
                   tombstones_seal_request_intentos = tombstones_seal_request_intentos + 1,
                   tombstones_seal_request_proximo_at = $3,
                   tombstones_seal_request_agotado = $4
             WHERE id = $1 AND tombstones_seal_requested_at IS NULL
            """,
            lote_id,
            motivo,
            proximo_at,
            agotado,
        )

    async def list_tombstones_seal_pending(self, limit: int) -> list[asyncpg.Record]:
        """Lotes ejecutados cuyo sello de lápidas aún no se pidió, no agotados y con el
        backoff cumplido."""
        await self._set_search_path()
        return list(
            await self._conn.fetch(
                """
                SELECT id AS lote_id FROM eliminacion_lotes
                 WHERE estado = 'ejecutado' AND tombstones_seal_requested_at IS NULL
                   AND tombstones_seal_request_agotado = FALSE
                   AND (tombstones_seal_request_proximo_at IS NULL
                        OR tombstones_seal_request_proximo_at <= now())
                 ORDER BY tombstones_seal_request_proximo_at ASC NULLS FIRST
                 LIMIT $1
                """,
                limit,
            )
        )

    async def get_lote_row(self, lote_id: uuid.UUID) -> asyncpg.Record:
        """La fila del lote entera, para construir el acta. No recorta nada: el
        lote en sí no es un expediente -- su código, su aval y su acto
        administrativo no dicen nada del archivo."""
        await self._set_search_path()
        return await self._conn.fetchrow(
            "SELECT * FROM eliminacion_lotes WHERE id = $1", lote_id
        )

    async def max_nivel_items_lote(self, lote_id: uuid.UUID) -> int:
        """El nivel de seguridad MÁS ALTO del inventario.

        Es el nivel que hay que despejar para leer el acta: el documento es
        monolítico y su firma cubre el conjunto, así que no se puede servir
        recortado. Se **deriva del contenido**, nunca de un campo declarado --
        mismo criterio que resolver el nivel de una firma por su `objeto_id`.
        Un lote sin ítems devuelve 1 (PÚBLICA): no hay nada que proteger."""
        await self._set_search_path()
        nivel: int | None = await self._conn.fetchval(
            "SELECT MAX(nivel_seguridad) FROM eliminacion_lote_items WHERE lote_id = $1",
            lote_id,
        )
        return nivel or 1

    async def insert_acta_eliminacion(
        self,
        lote_id: uuid.UUID,
        *,
        acta_xml: str,
        acta_sha256: str,
        metodo_borrado: str,
        observaciones: str | None,
        generado_por: uuid.UUID,
        generado_at: datetime,
    ) -> asyncpg.Record | None:
        """Congela el acta. `ON CONFLICT DO NOTHING` devuelve `None` cuando ya
        existía: el acta es **única y permanente**, y un segundo intento no la
        regenera -- regenerarla produciría un documento distinto (otro
        instante, otro SHA) para una eliminación que ya tenía el suyo."""
        await self._set_search_path()
        return await self._conn.fetchrow(
            """
            INSERT INTO eliminacion_acta (
                lote_id, acta_xml, acta_sha256, metodo_borrado, observaciones,
                generado_por, generado_at
            ) VALUES ($1, $2, $3, $4, $5, $6, $7)
            ON CONFLICT (lote_id) DO NOTHING
            RETURNING *
            """,
            lote_id,
            acta_xml,
            acta_sha256,
            metodo_borrado,
            observaciones,
            generado_por,
            generado_at,
        )

    async def insert_acta_eliminacion_firma_pendiente(self, lote_id: uuid.UUID) -> None:
        """Fila de bookkeeping del sellado, en la MISMA tx que congela el acta:
        así **toda** acta nace con su estado de firma, y ninguna queda fuera
        del alcance de la reconciliación por haberse escrito a medias."""
        await self._set_search_path()
        await self._conn.execute(
            "INSERT INTO eliminacion_acta_firma (lote_id) VALUES ($1) ON CONFLICT DO NOTHING",
            lote_id,
        )

    async def get_acta_eliminacion(self, lote_id: uuid.UUID) -> asyncpg.Record | None:
        """El acta con su estado de sellado. `LEFT JOIN`: el acta manda y su
        firma acompaña -- un acta sin fila de firma seguiría siendo un acta."""
        await self._set_search_path()
        return await self._conn.fetchrow(
            """
            SELECT a.*, f.estado AS firma_estado, f.firma_id, f.firmado_file_id,
                   f.xades_level, f.acreditado, f.last_error, f.firmado_at,
                   f.seal_requested_at, f.seal_id, f.seal_request_intentos,
                   f.seal_request_ultimo_error, f.seal_request_agotado
              FROM eliminacion_acta a
              LEFT JOIN eliminacion_acta_firma f ON f.lote_id = a.lote_id
             WHERE a.lote_id = $1
            """,
            lote_id,
        )

    async def mark_acta_eliminacion_firmada(
        self,
        lote_id: uuid.UUID,
        *,
        firma_id: uuid.UUID,
        xml_file_id: uuid.UUID,
        xades_level: str | None,
        acreditado: bool,
    ) -> int:
        """`pendiente_firma -> firmado`. El `AND estado <> 'firmado'` cierra la
        carrera entre el intento síncrono y la reconciliación: quien llega
        segundo afecta **cero filas** y no escribe un asiento fantasma sobre
        una firma que ya no es la vigente."""
        await self._set_search_path()
        resultado: str = await self._conn.execute(
            """
            UPDATE eliminacion_acta_firma
               SET estado = 'firmado', firma_id = $2, firmado_file_id = $3,
                   xades_level = $4, acreditado = $5, firmado_at = now(),
                   last_error = NULL, reconcile_proximo_at = NULL
             WHERE lote_id = $1 AND estado <> 'firmado'
            """,
            lote_id,
            firma_id,
            xml_file_id,
            xades_level,
            acreditado,
        )
        return int(resultado.rsplit(" ", 1)[-1])

    async def mark_acta_eliminacion_pendiente(
        self, lote_id: uuid.UUID, *, last_error: str, proximo_at: datetime | None
    ) -> None:
        """Re-arma el backoff tras un intento fallido, sin tocar `estado`
        cuando ya es `firmado` (una degradación tardía no puede des-firmar)."""
        await self._set_search_path()
        await self._conn.execute(
            """
            UPDATE eliminacion_acta_firma
               SET last_error = $2,
                   reconcile_intentos = reconcile_intentos + 1,
                   reconcile_proximo_at = $3
             WHERE lote_id = $1 AND estado <> 'firmado'
            """,
            lote_id,
            last_error,
            proximo_at,
        )

    # ------------------------------------------------------------------
    # La EJECUCIÓN (RF-TRD-07 fase 5) -- la lápida y el borrado
    # ------------------------------------------------------------------

    async def list_radicados_de_expediente(self, expediente_id: uuid.UUID) -> list[uuid.UUID]:
        """Los radicados vinculados, **sin recortar por clearance**: se van a
        destruir todos, y recortar aquí dejaría vivos justo los clasificados que
        la TRD ordena eliminar."""
        await self._set_search_path()
        rows = await self._conn.fetch(
            "SELECT radicado_id FROM expediente_radicados WHERE expediente_id = $1",
            expediente_id,
        )
        return [r["radicado_id"] for r in rows]

    async def insert_lapida(self, datos: dict) -> asyncpg.Record | None:
        """Escribe la lápida. `ON CONFLICT DO NOTHING`: un reintento tras un
        fallo a medias no la duplica ni la reescribe -- es permanente."""
        await self._set_search_path()
        return await self._conn.fetchrow(
            """
            INSERT INTO expediente_lapida (
                expediente_id, expediente_code, trd_serie_code,
                fecha_extrema_inicial, fecha_extrema_final,
                radicados_eliminados, anexos_eliminados,
                lote_id, lote_codigo, acta_comite, acto_administrativo,
                acta_sha256, eliminado_por
            ) VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12,$13)
            ON CONFLICT (expediente_id) DO NOTHING
            RETURNING *
            """,
            datos["expediente_id"],
            datos["expediente_code"],
            datos["trd_serie_code"],
            datos["fecha_extrema_inicial"],
            datos["fecha_extrema_final"],
            datos["radicados_eliminados"],
            datos["anexos_eliminados"],
            datos["lote_id"],
            datos["lote_codigo"],
            datos["acta_comite"],
            datos["acto_administrativo"],
            datos["acta_sha256"],
            datos["eliminado_por"],
        )

    async def delete_expediente(self, expediente_id: uuid.UUID) -> bool:
        """Borrado FÍSICO del expediente. El único `DELETE FROM expedientes`.

        Caen en cascada su índice electrónico, sus vínculos a radicados
        y sus ubicaciones físicas -- todo eso DESCRIBE un contenido que ya no
        existe. **No** caen la hoja de ruta (`expediente_eventos`, sin FK desde
        siempre), el inventario del lote, las decisiones de disposición ni las
        transferencias con su acta: la migración 049 soltó esas tres claves
        foráneas justo para que sobrevivan."""
        await self._set_search_path()
        tag: str = await self._conn.execute(
            "DELETE FROM expedientes WHERE id = $1", expediente_id
        )
        return tag.rsplit(" ", 1)[-1] != "0"

    async def marcar_lote_ejecutado(
        self, lote_id: uuid.UUID, *, ejecutado_por: uuid.UUID
    ) -> asyncpg.Record | None:
        """`avalado -> ejecutado`. El `WHERE ... AND estado = 'avalado'` cierra
        la carrera: dos clics no ejecutan dos veces una destrucción."""
        await self._set_search_path()
        return await self._conn.fetchrow(
            """
            UPDATE eliminacion_lotes
               SET estado = 'ejecutado', ejecutado_at = now(), ejecutado_por = $2
             WHERE id = $1 AND estado = 'avalado'
            RETURNING *
            """,
            lote_id,
            ejecutado_por,
        )

    async def get_lapida(self, expediente_id: uuid.UUID) -> asyncpg.Record | None:
        await self._set_search_path()
        return await self._conn.fetchrow(
            "SELECT * FROM expediente_lapida WHERE expediente_id = $1", expediente_id
        )

    async def list_lapidas_de_lote(self, lote_id: uuid.UUID) -> list[asyncpg.Record]:
        await self._set_search_path()
        return list(
            await self._conn.fetch(
                "SELECT * FROM expediente_lapida WHERE lote_id = $1 ORDER BY expediente_code",
                lote_id,
            )
        )

    async def list_destinatarios_disposicion(self) -> list[asyncpg.Record]:
        """Quién puede DECIDIR sobre un vencimiento, con su correo y su
        clearance (E04, RF-TRD-06 R.4.8).

        «Usuario autorizado» se resuelve por **consulta a las tablas RBAC del
        tenant**, nunca por una lista de correos configurada: una lista se
        desincroniza de los permisos en silencio y acaba avisando a quien ya no
        decide (y callando a quien sí). El criterio es exactamente el gate del
        endpoint que decide -- `USUA_PERM_TRD` con `crud >= 3` -- para que no
        se avise a nadie de un acto que el backend le va a negar.

        Un ROOT entra por su propia vía (`u.is_root`), igual que en
        `check_permission`, y con clearance máximo.

        Devuelve el `max_level` de cada destinatario porque **el recuento del
        aviso se recorta por él**: ver `contar_vencimientos_sin_decidir`."""
        await self._set_search_path()
        return list(
            await self._conn.fetch(
                """
                SELECT u.id,
                       u.email,
                       CASE WHEN u.is_root THEN 3
                            ELSE COALESCE((
                                SELECT MAX(rc.max_level)
                                  FROM auth_memberships m2
                                  JOIN role_clearance rc ON rc.group_id = m2.group_id
                                 WHERE m2.user_id = u.id
                            ), 1)
                       END AS max_clearance
                  FROM auth_users u
                 WHERE u.email IS NOT NULL
                   AND btrim(u.email) <> ''
                   AND (
                        u.is_root
                        OR EXISTS (
                            SELECT 1
                              FROM auth_memberships m
                              JOIN auth_group_permissions gp ON gp.group_id = m.group_id
                              JOIN auth_permissions p ON p.id = gp.permission_id
                             WHERE m.user_id = u.id
                               AND p.nombre = 'USUA_PERM_TRD'
                               AND gp.crud >= 3
                        )
                   )
                """
            )
        )

    async def list_destinatarios_indice_agotado(
        self, expediente_id: uuid.UUID
    ) -> list[asyncpg.Record]:
        """Quién debe enterarse de que el sellado de un índice se AGOTÓ (AREA-07-03).

        El criterio es el del endpoint que lo repara, `POST /{id}/indice/firmar`:
        `USUA_PERM_EXPEDIENTE` Y `PERM_FIRMA` (no se avisa de un acto que el
        backend le va a negar), más el clearance del EXPEDIENTE en cuestión:
        decirle a quien no alcanza un expediente reservado que su índice no se pudo
        sellar le confirma que existe (la misma regla que el aviso de disposición).
        Un ROOT entra por `is_root`, con clearance máximo."""
        await self._set_search_path()
        return list(
            await self._conn.fetch(
                """
                SELECT u.id, u.email
                  FROM auth_users u
                  JOIN expedientes e ON e.id = $1
                 WHERE u.email IS NOT NULL
                   AND btrim(u.email) <> ''
                   AND (
                        CASE WHEN u.is_root THEN 3
                             ELSE COALESCE((
                                 SELECT MAX(rc.max_level)
                                   FROM auth_memberships m2
                                   JOIN role_clearance rc ON rc.group_id = m2.group_id
                                  WHERE m2.user_id = u.id
                             ), 1)
                        END
                   ) >= e.nivel_seguridad
                   AND (
                        u.is_root
                        OR (
                            EXISTS (
                                SELECT 1
                                  FROM auth_memberships m
                                  JOIN auth_group_permissions gp ON gp.group_id = m.group_id
                                  JOIN auth_permissions p ON p.id = gp.permission_id
                                 WHERE m.user_id = u.id
                                   AND p.nombre = 'USUA_PERM_EXPEDIENTE'
                                   AND gp.crud >= 1
                            )
                            AND EXISTS (
                                SELECT 1
                                  FROM auth_memberships m
                                  JOIN auth_group_permissions gp ON gp.group_id = m.group_id
                                  JOIN auth_permissions p ON p.id = gp.permission_id
                                 WHERE m.user_id = u.id
                                   AND p.nombre = 'PERM_FIRMA'
                                   AND gp.crud >= 1
                            )
                        )
                   )
                """,
                expediente_id,
            )
        )

    async def contar_vencimientos_sin_decidir(
        self, *, max_clearance: int, dias: int
    ) -> int:
        """Cuántos vencimientos del archivo central llevan `dias` o más **sin
        decisión**, para el clearance dado.

        **El recuento se recorta igual que la cola, y por el mismo motivo.**
        Decirle «tienes 14 vencimientos pendientes» a quien solo alcanza 9 le
        está diciendo que existen 5 expedientes clasificados. Es la lección de
        la cola de anulaciones reapareciendo en un sitio nuevo: allí el punto
        delicado era el total de la lista, aquí es el número del aviso.

        Por eso el aviso se compone **por destinatario** y no una vez por
        tenant: dos personas con distinto clearance reciben números distintos,
        y cada uno es cierto para quien lo lee.

        Un vencimiento APLAZADO cuya fecha de regreso ya pasó vuelve a contar:
        es la otra mitad de R.4.9 -- el aplazamiento devuelve el expediente a
        la cola, no lo saca de ella para siempre."""
        await self._set_search_path()
        total: int = await self._conn.fetchval(
            """
            SELECT COUNT(*)
              FROM expedientes e
              LEFT JOIN LATERAL (
                  SELECT dd.decision, dd.revisar_de_nuevo_el
                    FROM disposicion_decisiones dd
                   WHERE dd.expediente_id = e.id
                     AND dd.fase = 'central'
                     AND dd.fecha_vencimiento
                         = (e.disposition->>'fin_archivo_central')::date
                   ORDER BY dd.decidido_at DESC
                   LIMIT 1
              ) d ON TRUE
             WHERE e.nivel_seguridad <= $1
               AND e.status IN ('closed', 'transferred')
               AND e.disposition IS NOT NULL
               AND e.disposition->>'fin_archivo_central' IS NOT NULL
               AND (e.disposition->>'fin_archivo_central')::date
                   <= $3::date - make_interval(days => $2)
               AND (
                    d.decision IS NULL
                    OR (d.decision = 'aplazada' AND d.revisar_de_nuevo_el <= $3::date)
               )
            """,
            max_clearance,
            dias,
            local_today(),
        )
        return total

    async def registrar_decision_disposicion(
        self,
        *,
        expediente_id: uuid.UUID,
        fase: str,
        decision: str,
        fecha_vencimiento: date,
        disposition_code: str | None,
        motivo: str | None,
        revisar_de_nuevo_el: date | None,
        decidido_por: uuid.UUID,
    ) -> asyncpg.Record:
        """Inserta la decisión sobre un vencimiento (RF-TRD-06/08, migración
        046). La tabla es **append-only**: una confirmación no se edita ni se
        retira, se sustituye por una decisión posterior — quien la firma
        responde de que la disposición de la TRD procede sobre ese expediente.

        `fecha_vencimiento` y `disposition_code` se guardan **congelados**: la
        decisión es sobre ESE vencimiento y bajo ESA orden de la TRD, no sobre
        «lo que la serie diga cuando alguien ejecute»."""
        await self._set_search_path()
        row = await self._conn.fetchrow(
            """
            INSERT INTO disposicion_decisiones (
                expediente_id, fase, decision, fecha_vencimiento,
                disposition_code, motivo, revisar_de_nuevo_el, decidido_por
            )
            VALUES ($1, $2, $3, $4, $5, $6, $7, $8)
            RETURNING *
            """,
            expediente_id,
            fase,
            decision,
            fecha_vencimiento,
            disposition_code,
            motivo,
            revisar_de_nuevo_el,
            decidido_por,
        )
        return row

    async def get_expediente_vencimiento(
        self, expediente_id: uuid.UUID, *, fase: str, max_clearance: int
    ) -> asyncpg.Record | None:
        """El expediente y su vencimiento de esta fase, **acotado por
        clearance** (RF-SEG-08).

        Se lee aquí y no se confía en lo que mande el cliente: la fecha y el
        código de disposición sobre los que se decide salen del snapshot
        congelado en la base, nunca del cuerpo de la petición — si viajaran en
        el body, confirmar una eliminación sería cuestión de mandar la fecha
        adecuada. Mismo criterio que el nivel de firma resuelto por
        `objeto_id` en signature-service.

        Devuelve `None` tanto si no existe como si el llamante no lo alcanza:
        distinguirlos convertiría el endpoint en un oráculo de qué expedientes
        clasificados hay."""
        await self._set_search_path()
        campo = {"gestion": "fin_archivo_gestion", "central": "fin_archivo_central"}[fase]
        return await self._conn.fetchrow(
            f"""
            SELECT e.id, e.code, e.status, e.nivel_seguridad, e.disposition,
                   (e.disposition->>'{campo}')::date AS fecha_vencimiento
              FROM expedientes e
             WHERE e.id = $1
               AND e.nivel_seguridad <= $2
               AND e.disposition IS NOT NULL
               AND e.disposition->>'{campo}' IS NOT NULL
            """,
            expediente_id,
            max_clearance,
        )

    async def list_expedientes_revision_pendiente(
        self, *, offset: int, limit: int, max_clearance: int, tipo: str | None = None
    ) -> tuple[list[asyncpg.Record], int]:
        """`GET /trd/revision-pendiente` (ADR-025, Increment 2; `tipo_instrumento`
        y filtro `tipo` -- ADR-026 D2/D5, Increment 2, aditivo): informe de
        expedientes marcados `trd_revision_requerida` -- cualquier motivo
        (D4/D6), no solo `cerrado_bajo_serie_migrada`.

        Hallazgo de seguridad [Alta, BLOQUEANTE]: este informe filtraba
        `WHERE trd_revision_requerida` a secas -- sin `nivel_seguridad <=
        max_clearance`, cualquier portador de `USUA_PERM_TRD` (permiso
        ORTOGONAL al clearance: tener potestad sobre el instrumento no es
        tener nivel para leer los expedientes que gobierna) enumeraba
        RESERVADA/CLASIFICADA. Mismo criterio, MISMA condición como PRIMERA
        del `WHERE`, compartida por el `COUNT` y la página, que
        `list_expedientes` (ver esa docstring) -- CONSERVADO íntegro, sin
        tocarlo, al añadir el `LEFT JOIN`/`tipo` (ADR-026 lo exige
        explícitamente).

        `LEFT JOIN` (no `INNER`): un `trd_serie_id` huérfano (fila borrada o
        nunca resuelta) no debe hacer desaparecer el expediente del informe
        -- sigue siendo una revisión pendiente, solo que `tipo_instrumento`
        sale `NULL`. Hoy, en la práctica, esta marca la genera únicamente
        TRD (ninguna TVD llega nunca a `migrada`, ADR-026 §"Máquina de
        estados"), pero el campo se expone igual para que el informe no
        quede mudo si eso cambia."""
        await self._set_search_path()
        conditions = ["e.nivel_seguridad <= $1", "e.trd_revision_requerida"]
        params: list[object] = [max_clearance]
        idx = 2
        if tipo is not None:
            conditions.append(f"t.tipo_instrumento = ${idx}")
            params.append(tipo)
            idx += 1
        where = " AND ".join(conditions)

        total: int = await self._conn.fetchval(
            f"""
            SELECT COUNT(*)
              FROM expedientes e
              LEFT JOIN trd_series t ON t.id = e.trd_serie_id
             WHERE {where}
            """,
            *params,
        )
        rows = await self._conn.fetch(
            f"""
            SELECT e.id, e.code, e.status, e.trd_serie_id, e.trd_serie_code,
                   e.trd_revision_motivo, e.closed_at, t.tipo_instrumento
              FROM expedientes e
              LEFT JOIN trd_series t ON t.id = e.trd_serie_id
             WHERE {where}
             ORDER BY e.closed_at ASC NULLS LAST, e.code ASC
             LIMIT ${idx} OFFSET ${idx + 1}
            """,
            *params,
            limit,
            offset,
        )
        return rows, total

    # ------------------------------------------------------------------
    # Tipos documentales (3.er nivel TRD, RF-MET-07)
    # ------------------------------------------------------------------

    _TD_COLS = (
        "id, trd_serie_id, code, nombre, obligatorio, metadata_template, "
        "activo, admite_ventanilla_publica, publicable, default_response_days, "
        "created_at"
    )

    async def create_tipo_documental(self, data: dict) -> asyncpg.Record:
        await self._set_search_path()
        cols = list(data.keys())
        placeholders = ", ".join(f"${i}" for i in range(1, len(cols) + 1))
        row = await self._conn.fetchrow(
            f"INSERT INTO tipos_documentales ({', '.join(cols)}) "
            f"VALUES ({placeholders}) RETURNING {self._TD_COLS}",
            *data.values(),
        )
        assert row is not None
        return row

    async def list_tipos_documentales(
        self, *, trd_serie_id: uuid.UUID | None, activo: bool | None
    ) -> list[asyncpg.Record]:
        await self._set_search_path()
        conds: list[str] = []
        params: list[object] = []
        idx = 1
        if trd_serie_id is not None:
            conds.append(f"trd_serie_id = ${idx}")
            params.append(trd_serie_id)
            idx += 1
        if activo is not None:
            conds.append(f"activo = ${idx}")
            params.append(activo)
            idx += 1
        where = f"WHERE {' AND '.join(conds)}" if conds else ""
        return list(
            await self._conn.fetch(
                f"SELECT {self._TD_COLS} FROM tipos_documentales {where} ORDER BY code",
                *params,
            )
        )

    async def get_tipo_documental(
        self, tipo_id: uuid.UUID, *, for_update: bool = False
    ) -> asyncpg.Record | None:
        await self._set_search_path()
        return await self._conn.fetchrow(
            f"SELECT {self._TD_COLS} FROM tipos_documentales WHERE id = $1"
            + (" FOR UPDATE" if for_update else ""),
            tipo_id,
        )

    async def update_tipo_documental(self, tipo_id: uuid.UUID, data: dict) -> asyncpg.Record | None:
        await self._set_search_path()
        if not data:
            return await self.get_tipo_documental(tipo_id)
        set_clause = ", ".join(f"{c} = ${i}" for i, c in enumerate(data, start=1))
        idx = len(data) + 1
        return await self._conn.fetchrow(
            f"UPDATE tipos_documentales SET {set_clause} "
            f"WHERE id = ${idx} RETURNING {self._TD_COLS}",
            *data.values(),
            tipo_id,
        )

    async def contar_publicados_del_tipo(self, code: str) -> int | None:
        """Radicados de este tipo que siguen publicados (C-4/C10), para avisar al quitar la
        marca `publicable`: despublicar el tipo no despublica en silencio lo ya difundido
        (habría `radicados.publicable=true` sin servirse: dos verdades), así que se
        INFORMA cuántos quedan y el retiro es un acto explícito por radicado.

        `radicados` es de document-service (mismo schema, sin FK): `None` si no se puede
        contar (tabla o columna ausentes) -- se dice «no sé», no «cero»."""
        await self._set_search_path()
        hay = await self._conn.fetchval(
            "SELECT EXISTS (SELECT 1 FROM information_schema.columns "
            " WHERE table_schema = current_schema() AND table_name = 'radicados' "
            "   AND column_name IN ('publicable', 'doc_class') "
            " GROUP BY table_name HAVING count(*) = 2)"
        )
        if not hay:
            return None
        return int(
            await self._conn.fetchval(
                "SELECT count(*) FROM radicados WHERE doc_class = $1 AND publicable", code
            )
            or 0
        )

    async def delete_tipo_documental(self, tipo_id: uuid.UUID) -> bool:
        await self._set_search_path()
        result = await self._conn.execute("DELETE FROM tipos_documentales WHERE id = $1", tipo_id)
        return result.endswith("1")

    # ------------------------------------------------------------------
    # Búsqueda full-text de expedientes (E09, ADR-014)
    # ------------------------------------------------------------------

    async def search_expedientes(
        self,
        *,
        q: str | None,
        status: str | None,
        date_from: date | None,
        date_to: date | None,
        metadata_filter: dict | None,
        page: int,
        size: int,
        user_id: uuid.UUID | None,
    ) -> tuple[list[asyncpg.Record], int]:
        await self._set_search_path()
        conds: list[str] = []
        params: list[object] = []
        idx = 1
        q_idx: int | None = None

        # Control de acceso por clasificación (RF-SEG-08 / RF-BUS-04): solo expedientes
        # cuyo nivel no supere el clearance del llamante. El search_path ya apunta al
        # tenant, así que el resolutor ve las tablas RBAC. Siempre aplica.
        clearance = await resolve_caller_clearance(self._conn, user_id)
        conds.append(f"nivel_seguridad <= ${idx}")
        params.append(clearance)
        idx += 1

        if q:
            params.append(q)
            q_idx = idx
            idx += 1
            conds.append(
                # Misma configuración que el `search_vector` de la migración
                # tenant/043: consulta e índice tienen que hablar el mismo
                # idioma. Y la MISMA que usa la búsqueda de radicados, para que
                # el mismo texto no dé resultados distintos según la pantalla.
                f"(search_vector @@ websearch_to_tsquery('public.spanish_unaccent'::regconfig, ${q_idx}) "
                f"OR code ILIKE '%' || ${q_idx} || '%')"
            )
        if status:
            params.append(status)
            conds.append(f"status = ${idx}")
            idx += 1
        if date_from is not None:
            params.append(date_from)
            conds.append(f"opened_at >= ${idx}")
            idx += 1
        if date_to is not None:
            params.append(date_to)
            conds.append(f"opened_at <= ${idx}")
            idx += 1
        if metadata_filter:
            params.append(json.dumps(metadata_filter))
            conds.append(f"metadata @> ${idx}::jsonb")
            idx += 1

        where = " AND ".join(conds) if conds else "TRUE"
        rank_expr = (
            f"ts_rank(search_vector, websearch_to_tsquery('public.spanish_unaccent'::regconfig, ${q_idx}))" if q_idx else "0"
        )
        order_by = "rank DESC, opened_at DESC" if q_idx else "opened_at DESC"

        total: int = (
            await self._conn.fetchval(f"SELECT COUNT(*) FROM expedientes WHERE {where}", *params)
            or 0
        )
        offset = (page - 1) * size
        rows = await self._conn.fetch(
            f"SELECT id, code, name, status, opened_at, {rank_expr} AS rank "
            f"FROM expedientes WHERE {where} ORDER BY {order_by} "
            f"LIMIT ${idx} OFFSET ${idx + 1}",
            *params,
            size,
            offset,
        )
        return rows, total


# ------------------------------------------------------------------
# Row mappers
# ------------------------------------------------------------------


def _json_obj(raw: object) -> dict:
    # asyncpg devuelve JSONB como str; toleramos dict por si hay codec.
    if raw is None:
        return {}
    if isinstance(raw, dict):
        return raw
    if not isinstance(raw, (str, bytes, bytearray)):
        # Ni dict, ni None, ni texto: `json.loads` lanzaria un TypeError
        # opaco. Se devuelve vacio, que es lo que esta funcion ya tolera.
        return {}
    return json.loads(raw)


def _row_to_expediente(row: asyncpg.Record) -> Expediente:
    return Expediente(
        id=row["id"],
        code=row["code"],
        name=row["name"],
        description=row["description"],
        trd_serie_id=row["trd_serie_id"],
        status=row["status"],
        opened_by=row["opened_by"],
        opened_at=row["opened_at"],
        closed_at=row["closed_at"],
        updated_at=row["updated_at"],
        metadata=_json_obj(row["metadata"]),
        metadata_template_id=row["metadata_template_id"],
        disposition=(_json_obj(row["disposition"]) if row["disposition"] is not None else None),
        nivel_seguridad=row["nivel_seguridad"],
        trd_serie_code=row["trd_serie_code"],
        trd_revision_requerida=row["trd_revision_requerida"],
        trd_revision_motivo=row["trd_revision_motivo"],
        # ADR-026 (Increment 2, migración 041): `row.get`-style tolerancia
        # para filas leídas antes de la 041 en algún path residual de test
        # -- en producción la columna siempre existe tras la migración.
        origen=row["origen"] if "origen" in row.keys() else "corriente",
        fecha_extrema_inicial=(
            row["fecha_extrema_inicial"] if "fecha_extrema_inicial" in row.keys() else None
        ),
        fecha_extrema_final=(
            row["fecha_extrema_final"] if "fecha_extrema_final" in row.keys() else None
        ),
        # Migración 042. El default es el seguro y la dirección importa: si una
        # consulta futura no trajera la columna, se ve «no publicado», nunca lo
        # contrario. La difusión real no depende de este mapeo — el chokepoint
        # `oai_repository._PUBLIC` lee la columna en su propio SQL.
        publicable=bool(row["publicable"]) if "publicable" in row.keys() else False,
        publicado_at=row["publicado_at"] if "publicado_at" in row.keys() else None,
        foliated_at=row["foliated_at"] if "foliated_at" in row.keys() else None,
    )


def _row_to_radicado(row: asyncpg.Record) -> ExpedienteRadicado:
    return ExpedienteRadicado(
        expediente_id=row["expediente_id"],
        radicado_id=row["radicado_id"],
        tracking_number=row["tracking_number"],
        content_hash=row["content_hash"],
        added_at=row["added_at"],
        formato=row["formato"],
        tamano_bytes=row["tamano_bytes"],
        folios=row["folios"],
        orden_documental=row["orden_documental"],
        estado=row["estado"],
        excluido_at=row["excluido_at"],
        excluido_causal=row["excluido_causal"],
        dependencia_productora_codigo=row["dependencia_productora_codigo"],
        dependencia_productora_nombre=row["dependencia_productora_nombre"],
        tipologia=row["tipologia"],
        folio_from=row["folio_from"] if "folio_from" in row.keys() else None,
        folio_to=row["folio_to"] if "folio_to" in row.keys() else None,
    )


def _row_to_trd_serie(row: asyncpg.Record) -> TrdSerie:
    # C-4/C6: `retention_years`/`total_retention` ya no son columnas; `TrdSerie` los
    # DERIVA de las dos fases (propiedades de solo lectura), así que no hay forma de
    # pasarlos al repositorio ni de que queden en desacuerdo.
    return TrdSerie(
        id=row["id"],
        code=row["code"],
        name=row["name"],
        description=row["description"],
        disposition=row["disposition"],
        is_active=row["is_active"],
        created_at=row["created_at"],
        parent_id=row["parent_id"],
        archivo_gestion_years=row["archivo_gestion_years"],
        archivo_central_years=row["archivo_central_years"],
        version=row["version"],
        valid_from=row["valid_from"],
        estado=row["estado"],
        valid_to=row["valid_to"],
        acto_administrativo=row["acto_administrativo"],
        acta_comite=row["acta_comite"],
        fecha_aprobacion_comite=row["fecha_aprobacion_comite"],
        fecha_convalidacion=row["fecha_convalidacion"],
        instancia_convalidante=row["instancia_convalidante"],
        rusd_radicado=row["rusd_radicado"],
        fecha_publicacion=row["fecha_publicacion"],
        supersede_a=row["supersede_a"],
        created_by=row["created_by"],
        # ADR-026 (Increment 1, migración 039): `row.get` con default para
        # tolerar filas leídas ANTES de la 039 en algún path residual de test
        # -- en producción la columna siempre existe tras la migración.
        tipo_instrumento=row["tipo_instrumento"] if "tipo_instrumento" in row.keys() else "TRD",
        fondo_nombre=row["fondo_nombre"] if "fondo_nombre" in row.keys() else None,
        fecha_extrema_inicial=(
            row["fecha_extrema_inicial"] if "fecha_extrema_inicial" in row.keys() else None
        ),
        fecha_extrema_final=(
            row["fecha_extrema_final"] if "fecha_extrema_final" in row.keys() else None
        ),
        justificacion_valoracion=(
            row["justificacion_valoracion"] if "justificacion_valoracion" in row.keys() else None
        ),
    )
