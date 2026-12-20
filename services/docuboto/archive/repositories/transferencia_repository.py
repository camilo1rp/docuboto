# OrpycaMCP — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
# Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
# Contacto: aurigadl@gmail.com
#
# Software libre: este archivo se distribuye bajo la Licencia Pública General
# Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
# conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
# SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.

"""Repositorio de transferencias documentales (E12). search_path al tenant."""

from __future__ import annotations

# `builtins.list` en las anotaciones de este módulo NO es una manía de estilo:
# la clase define un método `list`, que dentro del cuerpo de la clase sombrea al
# `list` incorporado. Sin cualificar, `-> list[...]` resuelve al MÉTODO y la
# anotación queda sin significado (mypy: "Function ... is not valid as a type").
# Se cualifica en vez de renombrar el método porque `list` es su nombre correcto
# y renombrarlo obligaría a tocar routers y servicios de otros módulos.
import builtins
import json
import uuid
from datetime import datetime

import asyncpg
from orpycamcp_common.database import tenant_schema

_COLS = (
    "id, tipo, estado, expediente_id, ubicacion_origen_id, ubicacion_destino_id, "
    "creada_por, observacion, created_at, enviada_at, enviada_por, recibida_at, decidida_por, "
    # H-K/H-J (migración 021): motivo propio del rechazo (nunca pisa
    # `observacion`) + sello temporal propio del acto.
    "motivo_rechazo, rechazada_at, "
    # Migración 052 (Anexo FUID, Ac. AGN 001/2024): cabecera del acta capturada
    # en la PREPARACIÓN. Sí van en `_COLS` -- son cinco escalares cortos que
    # `recibir()` necesita para congelar el acta y la ficha necesita para
    # mostrarla, no un XML como el de `_ACTA_COLS`.
    "objeto, oficina_productora_codigo, oficina_productora_nombre, "
    "unidad_administrativa_codigo, unidad_administrativa_nombre"
)

# Migración 022 (E12 H-I): acta de entrega congelada, 1:1 con la transferencia
# RECIBIDA. Columnas propias -- deliberadamente NO se añaden a `_COLS` (el
# XML no debe arrastrarse por el hot path de `insert`/`get`/`list`/
# `update_estado`, ver docstring de la migración).
_ACTA_COLS = (
    "a.transferencia_id, a.acta_fuid_xml, a.acta_fuid_sha256, a.elaborado_por, "
    "a.entregado_por, a.recibido_por, a.elaborado_at, a.entregado_at, a.recibido_at, "
    "a.indice_version, a.indice_firma_id, a.indice_sha256, a.congelada_at"
)

#: **Los tres responsables del FUID se resuelven a un nombre aquí, no en la
#: pantalla.** El acta CONGELA el identificador interno de quien elaboró,
#: entregó y recibió, y así debe seguir: es un documento probatorio y su
#: contenido no se toca (Ley 594/2000). Pero la ficha del acta enseñaba los tres
#: como `50b64803-568d-49f7-9299-cb140279d947`, que no responde quién —séptima
#: aparición del mismo defecto en este repositorio—. Se resuelve al LEER, con el
#: mismo JOIN por TEXTO y por la IZQUIERDA que ya usa `audit_read.py`: el
#: responsable puede no ser un usuario del catálogo (actas migradas, actos del
#: sistema) y un `::uuid` haría fallar la consulta entera por una fila que ni se
#: estaba preguntando. El identificador congelado sigue viajando en la
#: respuesta: es la clave con la que se cruza el acta con el registro de firmas.
_ACTA_NOMBRES = (
    "ue.username AS elaborado_por_nombre, "
    "uen.username AS entregado_por_nombre, "
    "ur.username AS recibido_por_nombre"
)
_ACTA_JOIN_NOMBRES = (
    "LEFT JOIN auth_users ue ON ue.id::text = a.elaborado_por "
    "LEFT JOIN auth_users uen ON uen.id::text = a.entregado_por "
    "LEFT JOIN auth_users ur ON ur.id::text = a.recibido_por"
)

# Migración 026 (H-H, E06/F4): tabla HERMANA mutable de `transferencia_acta`
# -- rastrea el sellado XAdES del acta, 1:1 por transferencia. Deliberadamente
# NO fusionada en `_ACTA_COLS`: `transferencia_acta` sigue siendo append-only,
# esta tabla es la ÚNICA que admite UPDATE.
_ACTA_FIRMA_COLS = (
    "transferencia_id, estado, firma_id, firmado_file_id, xades_level, acreditado, "
    "last_error, reconcile_intentos, reconcile_proximo_at, reconcile_agotado, "
    "created_at, firmado_at"
)

# ADR-050: estado de la PETICIÓN del sello del acta firmada — ORTOGONAL a
# `estado`/`reconcile_*` de arriba (esas son del SELLADO XAdES).
_ACTA_FIRMA_SEAL_COLS = (
    "seal_requested_at, seal_id, seal_request_intentos, "
    "seal_request_proximo_at, seal_request_ultimo_error, seal_request_agotado"
)

# Migración 027 (E17/F4 Incremento 1 -- firma PERSONAL PKI por-usuario del
# acta): tabla ADITIVA sobre `transferencia_acta_firma` (sello institucional,
# migración 026) -- 1:N por transferencia (una fila por `rol` firmante,
# 'recibe', 'entrega' y 'elabora' -- los tres con escritor, Inc.1 a Inc.3),
# estrictamente append-only (sin columnas reconcile_*:
# la firma personal exige un TOTP interactivo, nunca se reconcilia en
# background).
_ACTA_FIRMA_PERSONAL_COLS = (
    "id, transferencia_id, rol, firmante_id, firma_id, firmado_file_id, "
    "xades_level, ca_fingerprint, acreditado, creada_en"
)

_ACTA_FIRMA_EXCEPCION_COLS = (
    "id, transferencia_id, rol, parte_id, motivo, fundamento, referencia_documental, "
    "declarada_por, declarada_en, referencia_radicado_id, referencia_anexo_id, "
    "constancia_sha256, firma_id, firmado_file_id, xades_level, firma_personal_id, "
    "firmado_personal_file_id, xades_level_personal, firma_personal_requerida, "
    # Migración 062 (FIRMA-2): cadena e instantánea de identidad/soporte. Migración 063: el
    # fundamento se huella con un compromiso con sal por registro (las columnas `fundamento_hmac*`
    # de la 062 quedan como dato legado: no se proyectan).
    "ordinal, sustituye_a, constancia_version, referencia_radicado_numero, "
    "referencia_anexo_sha256, declarante_nombre, declarante_cargo, declarante_fuente, "
    "parte_nombre, parte_cargo, parte_fuente, fundamento_sal, fundamento_compromiso, "
    "fundamento_compromiso_algoritmo, "
    # Migración 064: sobre de revelación del fundamento (va en el sello de su acto).
    "sobre_firma_id, sobre_file_id, sobre_sha256, sobre_xades_level"
)

# Constancia + revocación (hecho posterior, fila aparte) + la petición del sello de cada acto
# (ADR-050). `seal_*` es NULL cuando el acto no tiene petición (constancia legada sin firmar).
# `constancia_xml`/`revocacion_xml` NO se proyectan: son pesados y solo los necesita la
# verificación del fundamento.
_ACTA_FIRMA_EXCEPCION_SELECT = (
    "SELECT "
    + ", ".join(f"e.{c.strip()}" for c in _ACTA_FIRMA_EXCEPCION_COLS.split(","))
    + """,
       r.id AS revocacion_id, r.revocada_por, r.revocada_en, r.fundamento AS revocacion_fundamento,
       r.revocacion_version, r.revocacion_sha256,
       r.firma_id AS revocacion_firma_id,
       r.firmado_file_id AS revocacion_firmado_file_id,
       r.xades_level AS revocacion_xades_level,
       r.firma_personal_id AS revocacion_firma_personal_id,
       r.firmado_personal_file_id AS revocacion_firmado_personal_file_id,
       r.xades_level_personal AS revocacion_xades_level_personal,
       r.revocante_nombre, r.revocante_cargo, r.revocante_fuente,
       r.fundamento_sal AS revocacion_fundamento_sal,
       r.fundamento_compromiso AS revocacion_fundamento_compromiso,
       r.fundamento_compromiso_algoritmo AS revocacion_fundamento_compromiso_algoritmo,
       r.causa AS revocacion_causa,
       r.sobre_firma_id AS revocacion_sobre_firma_id,
       r.sobre_file_id AS revocacion_sobre_file_id,
       r.sobre_sha256 AS revocacion_sobre_sha256,
       r.sobre_xades_level AS revocacion_sobre_xades_level,
       se.seal_requested_at AS seal_requested_at,
       se.seal_request_agotado AS seal_request_agotado,
       sr.seal_requested_at AS revocacion_seal_requested_at,
       sr.seal_request_agotado AS revocacion_seal_request_agotado,
       -- C14 (ADR-043): estado DERIVADO del soporte documental citado.
       CASE WHEN e.referencia_anexo_id IS NULL THEN NULL
            WHEN sb.lote_id IS NULL THEN 'vigente'
            WHEN sb.soporte_eliminado_at IS NULL THEN 'baja_avalada'
            ELSE 'eliminado_por_trd' END AS soporte_estado,
       sb.codigo AS soporte_lote_codigo,
       sb.acta_sha256 AS soporte_acta_sha256,
       sb.soporte_eliminado_at AS soporte_eliminado_at
  FROM transferencia_acta_firma_excepcion e
  LEFT JOIN LATERAL (
        SELECT s.lote_id, l.codigo, s.soporte_eliminado_at,
               (SELECT a.acta_sha256 FROM eliminacion_acta a WHERE a.lote_id = s.lote_id)
                   AS acta_sha256
          FROM eliminacion_lote_soporte_citado s
          JOIN eliminacion_lotes l ON l.id = s.lote_id
         WHERE s.excepcion_id = e.id AND l.estado IN ('avalado', 'ejecutado')
         ORDER BY s.soporte_eliminado_at NULLS LAST
         LIMIT 1
  ) sb ON TRUE
  LEFT JOIN transferencia_acta_firma_excepcion_revocacion r ON r.excepcion_id = e.id
  LEFT JOIN transferencia_seal_request se ON se.excepcion_id = e.id
  LEFT JOIN transferencia_seal_request sr ON sr.revocacion_id = r.id
"""
)

# Columnas que `update_estado` NUNCA acepta en `assignments`: `estado` tiene su
# propio parámetro (para que la guarda `expected_estado` quede visible en la
# firma, no enterrada en un dict libre) y `id` identifica la fila, no un valor
# a escribir. Un solo escritor de la columna de estado — mismo principio que
# retiró `status` de `ArchiveRepository.update_expediente` (ver su docstring).
_FORBIDDEN_ASSIGNMENT_COLS = frozenset({"estado", "id"})


class TransferenciaRepository:
    def __init__(self, conn: asyncpg.Connection, tenant_slug: str) -> None:
        self._conn = conn
        self._tenant_slug = tenant_slug

    async def set_search_path(self) -> None:
        """Fija el `search_path` del tenant para quien lee tablas del tenant sin pasar por un
        método del repositorio (p. ej. la política de la entidad en `sgd_param_admin`)."""
        await self._sp()

    async def _sp(self) -> None:
        schema = tenant_schema(self._tenant_slug)  # valida + normaliza (fail-closed)
        await self._conn.execute(f'SET search_path TO "{schema}"')

    async def insert(self, data: dict) -> asyncpg.Record:
        await self._sp()
        cols = list(data.keys())
        ph = ", ".join(f"${i}" for i in range(1, len(cols) + 1))
        row = await self._conn.fetchrow(
            f"INSERT INTO transferencias ({', '.join(cols)}) VALUES ({ph}) " f"RETURNING {_COLS}",
            *data.values(),
        )
        assert row is not None
        return row

    async def get(self, transferencia_id: uuid.UUID) -> asyncpg.Record | None:
        await self._sp()
        return await self._conn.fetchrow(
            f"SELECT {_COLS} FROM transferencias WHERE id = $1", transferencia_id
        )

    async def list(self, *, estado: str | None, tipo: str | None) -> builtins.list[asyncpg.Record]:
        await self._sp()
        conds: builtins.list[str] = []
        params: builtins.list[object] = []
        if estado is not None:
            params.append(estado)
            conds.append(f"estado = ${len(params)}")
        if tipo is not None:
            params.append(tipo)
            conds.append(f"tipo = ${len(params)}")
        where = f"WHERE {' AND '.join(conds)}" if conds else ""
        return list(
            await self._conn.fetch(
                f"SELECT {_COLS} FROM transferencias {where} " "ORDER BY created_at DESC",
                *params,
            )
        )

    async def update_estado(
        self,
        transferencia_id: uuid.UUID,
        *,
        expected_estado: str,
        estado: str,
        assignments: dict | None = None,
    ) -> asyncpg.Record | None:
        """Transiciona `estado` con guarda TOCTOU (H-A) — gemela de
        `ArchiveRepository.transition_expediente` (ver su docstring, H3/cf83324).

        Antes este método emitía `UPDATE ... WHERE id = $N` SIN comprobar el
        estado de origen: `TransferenciaService._require` validaba la
        transición ANTES de llamar aquí, pero esa validación quedaba FUERA de
        la sentencia — dos llamadas concurrentes (p. ej. `rechazar()` y
        `recibir()` sobre la MISMA transferencia 'enviada') podían leer ambas
        el mismo estado de origen, pasar `_require`, y comprometer AMBOS
        `UPDATE`. El desenlace letal: `rechazada` + expediente ya congelado
        `transferred` por el `recibir()` concurrente -- un estado jurídicamente
        imposible e irreversible en un `audit_log` INDELEBLE (Ley 594/2000 art.
        16; Acuerdo AGN 001/2024 Tít. 4.4).

        `expected_estado` es OBLIGATORIO y solo por *keyword*, sin default: con
        un default "permisivo" un call-site futuro podría omitirlo y el TOCTOU
        volvería en silencio; sin default, olvidarlo es un `TypeError` en la
        primera llamada, no un bug que sobrevive a los tests. `estado` sale del
        dict libre para que la guarda sea visible en la firma, no un valor más
        entre `assignments` (que además la RECHAZA explícitamente, junto con
        `id`, ver `_FORBIDDEN_ASSIGNMENT_COLS`).

        `None` (perdedor de la carrera) es responsabilidad del LLAMANTE:
        `_require` sigue siendo la validación temprana/UX (404/409 con mensaje
        de negocio); este `WHERE` es quien serializa de verdad bajo
        concurrencia real y quien decide el caso alcanzable.
        """
        assignments = assignments or {}
        forbidden = _FORBIDDEN_ASSIGNMENT_COLS & assignments.keys()
        if forbidden:
            raise ValueError(
                f"update_estado: assignments no puede incluir {sorted(forbidden)} "
                "-- usa los parámetros `estado`/`transferencia_id` dedicados."
            )
        await self._sp()
        cols = list(assignments.keys())
        set_parts = ["estado = $1"]
        params: builtins.list[object] = [estado]
        idx = 2
        for c in cols:
            set_parts.append(f"{c} = ${idx}")
            params.append(assignments[c])
            idx += 1
        id_idx = idx
        params.append(transferencia_id)
        idx += 1
        expected_idx = idx
        params.append(expected_estado)
        return await self._conn.fetchrow(
            f"UPDATE transferencias SET {', '.join(set_parts)} "
            f"WHERE id = ${id_idx} AND estado = ${expected_idx} "
            f"RETURNING {_COLS}",
            *params,
        )

    async def bump_fixity_fallos(self, transferencia_id: uuid.UUID) -> int:
        """Número de este intento de recepción fallido por fixity (migración 066): incrementa y
        devuelve el contador. Va en la misma tx que el asiento `*_failed`."""
        await self._sp()
        n = await self._conn.fetchval(
            "UPDATE transferencias SET fixity_fallos_intentos = fixity_fallos_intentos + 1 "
            "WHERE id = $1 RETURNING fixity_fallos_intentos",
            transferencia_id,
        )
        return int(n)

    async def insert_acta(self, data: dict) -> None:
        """Congela el acta de entrega (E12 H-I): escritura ÚNICA dentro de la
        MISMA `conn.transaction()` de `TransferenciaService.recibir` -- no hay
        ruta de `UPDATE` sobre esta tabla en el repositorio (la `PRIMARY KEY`
        de la migración 022 impide además un segundo `INSERT`), así que el
        acta es append-only de facto. Sin `RETURNING`: el llamante ya tiene
        todos los valores que insertó, no necesita releerlos."""
        await self._sp()
        cols = list(data.keys())
        ph = ", ".join(f"${i}" for i in range(1, len(cols) + 1))
        await self._conn.execute(
            f"INSERT INTO transferencia_acta ({', '.join(cols)}) VALUES ({ph})",
            *data.values(),
        )

    async def get_acta(self, transferencia_id: uuid.UUID) -> asyncpg.Record | None:
        """Devuelve el acta YA CONGELADA -- `None` si la transferencia aún no
        se recibió (o fue rechazada, que nunca produce acta, ver
        `TransferenciaService.recibir`)."""
        await self._sp()
        # `auth_users` la crea AUTH-SERVICE, no este servicio: en el esquema de
        # una entidad real está —todas las migraciones aterrizan en el mismo
        # schema— pero un despliegue parcial, o un esquema de pruebas
        # provisionado solo con las migraciones de archivo, no la tiene. El
        # nombre del responsable es una cortesía; el acta es el documento
        # probatorio. Que la falta de una tabla de OTRO servicio tumbe la
        # lectura del acta sería cambiar un dato ausente por un error, así que
        # se comprueba antes y se degrada a leerla sin nombres.
        # Se comprueba la COLUMNA y no la tabla: `auth_users` puede existir con
        # otra forma (un esquema de pruebas la crea con lo mínimo que necesita
        # el clearance), y entonces la tabla está pero `username` no — mirar
        # solo la tabla es comprobar la mitad y fallar igual.
        if await self._conn.fetchval(
            """SELECT EXISTS (
                   SELECT 1 FROM information_schema.columns
                    WHERE table_schema = current_schema()
                      AND table_name = 'auth_users'
                      AND column_name = 'username')"""
        ):
            return await self._conn.fetchrow(
                f"""SELECT {_ACTA_COLS}, {_ACTA_NOMBRES}
                      FROM transferencia_acta a
                      {_ACTA_JOIN_NOMBRES}
                     WHERE a.transferencia_id = $1""",
                transferencia_id,
            )
        return await self._conn.fetchrow(
            f"SELECT {_ACTA_COLS} FROM transferencia_acta a WHERE a.transferencia_id = $1",
            transferencia_id,
        )

    async def dependencia_de_usuario(self, user_id: uuid.UUID) -> asyncpg.Record | None:
        """Oficina productora y unidad administrativa del usuario que actúa.

        La oficina es su dependencia ACTIVA (`auth_users.active_depe_id`,
        migración 006 de auth-service — el contexto que el propio usuario
        eligió) y, si no tiene contexto activo, su URD PRINCIPAL
        (`urd_usuaroldep.es_principal`). La unidad administrativa es la
        dependencia PADRE (`dependencias.parent_id`); una oficina sin padre es
        raíz y ES su propia unidad administrativa — repetirla dice la verdad,
        dejarla vacía no.

        `auth_users`, `urd_usuaroldep` y `dependencias` las crean auth-service
        y tenant-service, no este servicio: viven en el MISMO schema del tenant
        pero un despliegue parcial o un esquema de pruebas provisionado solo
        con las migraciones de archivo no las tiene. Se comprueban las COLUMNAS
        (no las tablas: `auth_users` puede existir con otra forma, ver
        `get_acta`) y se degrada a `None` — la transferencia se prepara igual y
        la cabecera del acta queda declaradamente vacía, que es lo que pasaba
        siempre antes de esta migración.
        """
        await self._sp()
        if not await self._conn.fetchval(
            """SELECT
                 (SELECT COUNT(*) FROM information_schema.columns
                   WHERE table_schema = current_schema()
                     AND (table_name, column_name) IN
                         (('auth_users', 'active_depe_id'),
                          ('urd_usuaroldep', 'es_principal'),
                          ('dependencias', 'parent_id'))) = 3"""
        ):
            return None
        return await self._conn.fetchrow(
            """
            WITH depe AS (
                SELECT COALESCE(
                         u.active_depe_id,
                         (SELECT r.depe_id FROM urd_usuaroldep r
                           WHERE r.user_id = u.id AND r.es_principal AND r.is_active
                           LIMIT 1)
                       ) AS codigo
                  FROM auth_users u
                 WHERE u.id = $1
            )
            SELECT d.codigo   AS oficina_productora_codigo,
                   d.nombre   AS oficina_productora_nombre,
                   COALESCE(p.codigo, d.codigo) AS unidad_administrativa_codigo,
                   COALESCE(p.nombre, d.nombre) AS unidad_administrativa_nombre
              FROM depe
              JOIN dependencias d ON d.codigo = depe.codigo
              LEFT JOIN dependencias p ON p.id = d.parent_id
            """,
            user_id,
        )

    # -----------------------------------------------------------------
    # transferencia_acta_firma (H-H, E06/F4) -- estado MUTABLE del sellado
    # -----------------------------------------------------------------

    async def insert_acta_firma_pendiente(
        self, transferencia_id: uuid.UUID, *, fixity_premis_detalle: dict | None = None
    ) -> None:
        """Crea la fila de bookkeeping `'pendiente_firma'` -- escritura LOCAL
        de BD (sin HTTP), llamada DENTRO de la MISMA `conn.transaction()` que
        `insert_acta` en `TransferenciaService.recibir` (preserva la
        atomicidad H-A/H-I: nunca HTTP dentro de esa tx). Garantiza que TODA
        acta congelada tenga su fila de firma-tracking aunque el proceso
        muera entre el commit y el intento de sellado post-commit -- el job
        de reconciliación la recoge igual."""
        await self._sp()
        if fixity_premis_detalle is None:
            await self._conn.execute(
                "INSERT INTO transferencia_acta_firma (transferencia_id) VALUES ($1)",
                transferencia_id,
            )
            return
        # AREA-07-05 (migración 056): el detalle de la fixity de la recepción queda aquí,
        # en la MISMA tx, para poder registrar/reintentar su evento PREMIS después.
        await self._conn.execute(
            "INSERT INTO transferencia_acta_firma (transferencia_id, fixity_premis_detalle) "
            "VALUES ($1, $2::jsonb)",
            transferencia_id,
            json.dumps(fixity_premis_detalle),
        )

    async def get_fixity_premis(self, transferencia_id: uuid.UUID) -> asyncpg.Record | None:
        """Detalle de la fixity de la recepción y su estado de registro PREMIS, junto con el
        expediente y el receptor (AREA-07-05)."""
        await self._sp()
        return await self._conn.fetchrow(
            "SELECT taf.transferencia_id, taf.fixity_premis_detalle, taf.fixity_premis_at, "
            "taf.fixity_premis_intentos, t.expediente_id, t.decidida_por "
            "FROM transferencia_acta_firma taf "
            "JOIN transferencias t ON t.id = taf.transferencia_id "
            "WHERE taf.transferencia_id = $1",
            transferencia_id,
        )

    async def mark_fixity_premis_registrado(self, transferencia_id: uuid.UUID) -> int:
        """Marca el evento PREMIS del fixity-check como confirmado por storage-service. El
        `WHERE ... IS NULL` lo fija UNA sola vez (idempotente ante una carrera del disparo
        post-commit con la barrida de reconciliación)."""
        await self._sp()
        tag = await self._conn.execute(
            "UPDATE transferencia_acta_firma SET fixity_premis_at = now(), "
            "fixity_premis_proximo_at = NULL, fixity_premis_ultimo_error = NULL "
            "WHERE transferencia_id = $1 AND fixity_premis_at IS NULL",
            transferencia_id,
        )
        try:
            return int(tag.split()[-1])
        except (AttributeError, ValueError, IndexError):
            return 0

    async def bump_fixity_premis_intento(
        self,
        transferencia_id: uuid.UUID,
        *,
        proximo_at: datetime | None,
        ultimo_error: str,
        agotado: bool,
    ) -> None:
        """Registra un intento FALLIDO de registrar el evento PREMIS (backoff)."""
        await self._sp()
        await self._conn.execute(
            "UPDATE transferencia_acta_firma SET "
            "fixity_premis_intentos = fixity_premis_intentos + 1, "
            "fixity_premis_proximo_at = $2, fixity_premis_ultimo_error = $3, "
            "fixity_premis_agotado = $4 WHERE transferencia_id = $1",
            transferencia_id,
            proximo_at,
            ultimo_error,
            agotado,
        )

    async def list_fixity_premis_pending(self, limit: int) -> builtins.list[asyncpg.Record]:
        """Recepciones con el evento PREMIS del fixity-check sin confirmar, no agotadas y con
        el backoff cumplido. Solo las que guardaron `fixity_premis_detalle` (las anteriores a
        la migración 056 no tienen con qué reconstruirlo)."""
        await self._sp()
        return list(
            await self._conn.fetch(
                """
                SELECT taf.transferencia_id, taf.fixity_premis_intentos
                  FROM transferencia_acta_firma taf
                 WHERE taf.fixity_premis_detalle IS NOT NULL
                   AND taf.fixity_premis_at IS NULL
                   AND taf.fixity_premis_agotado = FALSE
                   AND (taf.fixity_premis_proximo_at IS NULL
                        OR taf.fixity_premis_proximo_at <= now())
                 ORDER BY taf.fixity_premis_proximo_at ASC NULLS FIRST
                 LIMIT $1
                """,
                limit,
            )
        )

    async def get_acta_firma(self, transferencia_id: uuid.UUID) -> asyncpg.Record | None:
        await self._sp()
        return await self._conn.fetchrow(
            f"SELECT {_ACTA_FIRMA_COLS} FROM transferencia_acta_firma WHERE transferencia_id = $1",
            transferencia_id,
        )

    async def mark_acta_firmada(
        self,
        transferencia_id: uuid.UUID,
        *,
        firma_id: uuid.UUID,
        xml_file_id: uuid.UUID | None,
        xades_level: str | None,
        acreditado: bool,
    ) -> int:
        """Marca el acta como sellada e inmutable (gemela de
        `IndexRepository.mark_signed`). `WHERE estado <> 'firmado'` es
        defensa en profundidad Y el mecanismo real de idempotencia bajo
        carrera manual-vs-job (ver `SignOutcome`/`_sellar_acta_post_commit`):
        devuelve el número de filas afectadas (0 o 1) para que el llamante
        NUNCA escriba un asiento `archive.acta_firmada` fantasma sobre un
        efecto que esta llamada no produjo. Resetea el backoff -- un acta
        recién firmada no tiene nada más que reconciliar."""
        await self._sp()
        tag = await self._conn.execute(
            "UPDATE transferencia_acta_firma SET estado='firmado', firma_id=$2, "
            "firmado_file_id=$3, xades_level=$4, acreditado=$5, "
            "reconcile_intentos=0, reconcile_agotado=false, reconcile_proximo_at=NULL, "
            "last_error=NULL, firmado_at=now() "
            "WHERE transferencia_id=$1 AND estado <> 'firmado'",
            transferencia_id,
            firma_id,
            xml_file_id,
            xades_level,
            acreditado,
        )
        try:
            return int(tag.split()[-1])
        except (AttributeError, ValueError, IndexError):
            # Mismo fallback defensivo que `IndexRepository.mark_signed`
            # (docstring ahí): solo protege mocks de test sin status tag
            # realista, asyncpg SIEMPRE devuelve "UPDATE n".
            return 0

    async def mark_acta_firma_pendiente(
        self, transferencia_id: uuid.UUID, *, last_error: str | None
    ) -> None:
        """Degrada/re-arma a `'pendiente_firma'` (gemela de
        `IndexRepository.mark_pendiente`): re-arma SIEMPRE el backoff
        (`reconcile_agotado=false, reconcile_intentos=0`) y fija
        `reconcile_proximo_at=now()` -- toda degradación queda de inmediato
        elegible para el job de reconciliación, sin esperar un primer
        `bump_acta_firma_intento`. Usada tanto por el intento síncrono
        post-commit de `recibir()` (degradación) como por el reintento manual
        `POST /transferencias/{id}/acta/firmar` (re-armado explícito antes de
        reintentar) -- mismo criterio C1 que su gemelo del índice: un acta
        `reconcile_agotado=TRUE` cuyo reintento manual vuelve a fallar no debe
        quedar invisible ni para el job ni para el operador.

        `WHERE estado <> 'firmado'`: un acta ya sellada (inmutable) nunca se
        degrada de vuelta a pendiente."""
        await self._sp()
        await self._conn.execute(
            "UPDATE transferencia_acta_firma SET estado='pendiente_firma', "
            "last_error=$2, reconcile_proximo_at=now(), "
            "reconcile_agotado=false, reconcile_intentos=0 "
            "WHERE transferencia_id=$1 AND estado <> 'firmado'",
            transferencia_id,
            last_error,
        )

    async def bump_acta_firma_intento(
        self,
        transferencia_id: uuid.UUID,
        *,
        proximo_at: datetime | None,
        last_error: str,
        agotado: bool,
    ) -> None:
        """Registra un intento de sellado FALLIDO del job de reconciliación
        (gemela de `IndexRepository.bump_intento`) -- incrementa
        `reconcile_intentos` atómicamente en el propio UPDATE, sin lectura
        previa. `proximo_at=None` es válido cuando `agotado=True` (ya no hay
        "próximo intento" que programar)."""
        await self._sp()
        await self._conn.execute(
            "UPDATE transferencia_acta_firma SET "
            "reconcile_intentos = reconcile_intentos + 1, "
            "reconcile_proximo_at = $2, last_error = $3, reconcile_agotado = $4 "
            "WHERE transferencia_id = $1",
            transferencia_id,
            proximo_at,
            last_error,
            agotado,
        )

    # -----------------------------------------------------------------
    # transferencia_acta_firma_personal (E17/F4 Inc.1) -- firma PERSONAL
    # PKI por-usuario, ADITIVA sobre el sello institucional, append-only
    # -----------------------------------------------------------------

    async def get_acta_firma_personal(
        self, transferencia_id: uuid.UUID, *, rol: str
    ) -> asyncpg.Record | None:
        """Fila de firma personal para UN rol -- `None` si ese rol aún no
        firmó (idempotencia de `firmar_personal`: una fila existente
        significa "ya firmado", nunca se re-firma ni se re-quema el TOTP)."""
        await self._sp()
        return await self._conn.fetchrow(
            f"SELECT {_ACTA_FIRMA_PERSONAL_COLS} FROM transferencia_acta_firma_personal "
            "WHERE transferencia_id = $1 AND rol = $2",
            transferencia_id,
            rol,
        )

    async def list_acta_firma_personal(self, transferencia_id: uuid.UUID) -> builtins.list[asyncpg.Record]:
        """Todas las firmas personales de una transferencia: a lo sumo una por
        rol —'recibe' (archivista receptor), 'entrega' (co-firma del remitente) y
        'elabora' (elaborador del FUID)—, los tres con escritor en
        `TransferenciaService` (Inc.1 a Inc.3)."""
        await self._sp()
        return list(
            await self._conn.fetch(
                f"SELECT {_ACTA_FIRMA_PERSONAL_COLS} FROM transferencia_acta_firma_personal "
                "WHERE transferencia_id = $1 ORDER BY rol",
                transferencia_id,
            )
        )

    # -----------------------------------------------------------------
    # AREA-07-10 (migración 059): excepción de firma («firma inobtenible»)
    # -----------------------------------------------------------------

    async def list_acta_firma_excepciones(
        self, transferencia_id: uuid.UUID
    ) -> builtins.list[asyncpg.Record]:
        """Cadena COMPLETA de constancias de excepción de firma de una transferencia (por rol y
        ordinal), las revocadas incluidas: la revocación es un hecho que se muestra, no se
        esconde. Quien decide qué cuenta como «vigente» filtra por `revocada_en IS NULL`."""
        await self._sp()
        return list(
            await self._conn.fetch(
                _ACTA_FIRMA_EXCEPCION_SELECT
                + " WHERE e.transferencia_id = $1 ORDER BY e.rol, e.ordinal",
                transferencia_id,
            )
        )

    async def get_excepcion_vigente(
        self, transferencia_id: uuid.UUID, *, rol: str
    ) -> asyncpg.Record | None:
        """La constancia VIGENTE del rol: la que NO tiene revocación. Es la única que impide
        firmar y la única que cubre a la parte en el cálculo de estado; una revocada es historia.
        A lo sumo una por rol (la cadena es lineal: se re-declara solo tras revocar)."""
        await self._sp()
        return await self._conn.fetchrow(
            _ACTA_FIRMA_EXCEPCION_SELECT
            + " WHERE e.transferencia_id = $1 AND e.rol = $2 AND r.id IS NULL"
            " ORDER BY e.ordinal DESC LIMIT 1",
            transferencia_id,
            rol,
        )

    async def get_ultima_excepcion(
        self, transferencia_id: uuid.UUID, *, rol: str
    ) -> asyncpg.Record | None:
        """El ÚLTIMO eslabón de la cadena del rol (vigente o revocado): sobre él se decide si se
        declara (ordinal 1), si se re-declara (revocado y protegido) o si hay conflicto."""
        await self._sp()
        return await self._conn.fetchrow(
            _ACTA_FIRMA_EXCEPCION_SELECT
            + " WHERE e.transferencia_id = $1 AND e.rol = $2 ORDER BY e.ordinal DESC LIMIT 1",
            transferencia_id,
            rol,
        )

    async def get_excepcion_por_id(
        self, transferencia_id: uuid.UUID, excepcion_id: uuid.UUID
    ) -> asyncpg.Record | None:
        await self._sp()
        return await self._conn.fetchrow(
            _ACTA_FIRMA_EXCEPCION_SELECT + " WHERE e.transferencia_id = $1 AND e.id = $2",
            transferencia_id,
            excepcion_id,
        )

    async def get_xml_constancia_y_revocacion(
        self, excepcion_id: uuid.UUID
    ) -> asyncpg.Record | None:
        """Los XML canónicos guardados (constancia y, si existe, su revocación) para la
        verificación del fundamento: se recalcula el HMAC y se compara con lo que dice el XML."""
        await self._sp()
        return await self._conn.fetchrow(
            "SELECT e.constancia_xml, r.revocacion_xml "
            "FROM transferencia_acta_firma_excepcion e "
            "LEFT JOIN transferencia_acta_firma_excepcion_revocacion r ON r.excepcion_id = e.id "
            "WHERE e.id = $1",
            excepcion_id,
        )

    async def list_xml_cadena(self, transferencia_id: uuid.UUID) -> dict[uuid.UUID, asyncpg.Record]:
        """XML canónicos guardados de TODA la cadena de la transferencia (constancia y revocación),
        por id de constancia: la verificación de los enlaces los cotejan contra las filas y contra
        los artefactos firmados. Pesado: solo lo pide la verificación on-demand."""
        await self._sp()
        rows = await self._conn.fetch(
            "SELECT e.id, e.constancia_xml, r.revocacion_xml "
            "FROM transferencia_acta_firma_excepcion e "
            "LEFT JOIN transferencia_acta_firma_excepcion_revocacion r ON r.excepcion_id = e.id "
            "WHERE e.transferencia_id = $1",
            transferencia_id,
        )
        return {r["id"]: r for r in rows}

    async def get_ancla_cadena(
        self, transferencia_id: uuid.UUID, rol: str
    ) -> datetime | None:
        """Instante del ÚLTIMO acto (declaración o revocación) de la cadena del rol: ancla común
        de la retención de los sellos de todos sus eslabones (A3)."""
        await self._sp()
        return await self._conn.fetchval(
            "SELECT GREATEST(MAX(e.declarada_en), MAX(r.revocada_en)) "
            "FROM transferencia_acta_firma_excepcion e "
            "LEFT JOIN transferencia_acta_firma_excepcion_revocacion r ON r.excepcion_id = e.id "
            "WHERE e.transferencia_id = $1 AND e.rol = $2",
            transferencia_id,
            rol,
        )

    async def list_sobres_huerfanos(
        self, *, limit: int, gracia_horas: int
    ) -> builtins.list[asyncpg.Record]:
        """Ficheros del almacén con el nombre de un sobre de revelación (objeto_id `sobre-<uuid>`,
        migración 064) que NINGUNA constancia ni revocación referencia en `sobre_file_id` y que
        llevan más de `gracia_horas` subidos. `files` es de storage-service pero vive en el mismo
        esquema del tenant; si no existe (esquema parcial) no hay candidatos."""
        await self._sp()
        if await self._conn.fetchval("SELECT to_regclass('files')") is None:
            return []
        return list(
            await self._conn.fetch(
                r"""
                SELECT f.id, f.uploaded_at FROM files f
                 WHERE f.filename ~ '^acta-transferencia-sobre-[0-9a-f-]{36}-v[0-9]+-[0-9a-f-]{36}-firmado\.xml$'
                   AND f.uploaded_at < now() - ($1 * INTERVAL '1 hour')
                   AND NOT EXISTS (SELECT 1 FROM transferencia_acta_firma_excepcion e
                                    WHERE e.sobre_file_id = f.id)
                   AND NOT EXISTS (SELECT 1 FROM transferencia_acta_firma_excepcion_revocacion r
                                    WHERE r.sobre_file_id = f.id)
                 ORDER BY f.uploaded_at
                 LIMIT $2
                """,
                gracia_horas,
                limit,
            )
        )

    async def get_asiento_payload(
        self, *, tenant_slug: str, action: str, object_ref: str, clave: str, valor: str
    ) -> dict | None:
        """Payload del asiento `action` sobre `object_ref` cuyo `payload->>clave` es `valor`
        (el más antiguo). Lectura de `public.audit_log`, filtrada por tenant: la tabla se
        comparte entre entidades."""
        import json as _json

        row = await self._conn.fetchval(
            "SELECT payload FROM public.audit_log "
            "WHERE tenant_slug = $1 AND action = $2 AND object_ref = $3 "
            "AND payload->>$4 = $5 ORDER BY ts ASC LIMIT 1",
            tenant_slug,
            action,
            object_ref,
            clave,
            valor,
        )
        if row is None:
            return None
        return _json.loads(row) if isinstance(row, str | bytes) else dict(row)

    async def get_identidades(
        self, user_ids: builtins.list[uuid.UUID]
    ) -> dict[uuid.UUID, asyncpg.Record]:
        """Nombre, cargo y estado del certificado de firma de un lote de personas, tal como
        los resuelve el servidor (el cliente NO aporta quién es nadie). Solo columnas PÚBLICAS
        de `auth_users` / `auth_user_signing_key`: nunca el material de la clave privada.
        La persona que no está en el catálogo simplemente no aparece."""
        if not user_ids:
            return {}
        await self._sp()
        # `auth_users` y `auth_user_signing_key` las crea AUTH-SERVICE: en el esquema de una
        # entidad real están, pero un despliegue parcial o un esquema de pruebas provisionado
        # solo con las migraciones de archivo no las tiene (o las tiene con otra forma). Se
        # comprueban las COLUMNAS, igual que `get_acta`, y se degrada: sin catálogo la persona
        # queda `no_resuelta` (se declara el hueco), sin clave de firma queda sin certificado.
        presentes = await self._conn.fetchval(
            """SELECT COUNT(*) FROM information_schema.columns
                WHERE table_schema = current_schema()
                  AND (table_name, column_name) IN
                      (('auth_users', 'username'),
                       ('auth_user_signing_key', 'user_id'),
                       ('auth_user_signing_key', 'subject_dn'),
                       ('auth_user_signing_key', 'cargo'),
                       ('auth_user_signing_key', 'estado'),
                       ('auth_user_signing_key', 'cert_pem'),
                       ('auth_user_signing_key', 'not_after'))"""
        )
        presentes = int(presentes or 0)
        if presentes == 0:
            return {}
        if presentes < 7:
            # Hay catálogo pero la forma de la clave de firma no es la esperada.
            rows = await self._conn.fetch(
                "SELECT u.id, u.username, NULL::text AS subject_dn, NULL::text AS cargo, "
                "FALSE AS certificado_activo FROM auth_users u WHERE u.id = ANY($1::uuid[])",
                user_ids,
            )
            return {r["id"]: r for r in rows}
        rows = await self._conn.fetch(
            """
            SELECT u.id, u.username, k.subject_dn, k.cargo,
                   (k.id IS NOT NULL AND k.estado = 'activo' AND k.cert_pem IS NOT NULL
                    AND (k.not_after IS NULL OR k.not_after > now())) AS certificado_activo
              FROM auth_users u
              LEFT JOIN auth_user_signing_key k
                     ON k.user_id = u.id AND k.estado = 'activo'
             WHERE u.id = ANY($1::uuid[])
            """,
            user_ids,
        )
        return {r["id"]: r for r in rows}

    async def asegurar_soporte_citable(
        self, radicado_id: uuid.UUID, anexo_id: uuid.UUID
    ) -> str | None:
        """Dentro de la transacción de la constancia (C14, ADR-043): `None` si el anexo se puede
        citar, o el motivo de la negativa.

        - `FOR SHARE` sobre la fila de `files` (storage, mismo schema de tenant): choca con el
          `FOR UPDATE` con que storage bloquea la fila antes de purgar. Una de las dos espera a la
          otra: o la constancia ve el archivo ya borrado (`anexo_no_disponible`) o la purga espera,
          y en su comprobación posterior ve la constancia. Sin tabla `files` (esquema sin
          storage) no hay purga posible: se omite.
        - Un radicado de soporte que ya está en un lote de eliminación vivo no admite constancias
          nuevas: no tendrían baja de soporte congelada y bloquearían la ejecución
          (`radicado_en_lote_de_eliminacion`).
        """
        await self._sp()
        if await self._conn.fetchval("SELECT to_regclass('files') IS NOT NULL"):
            fila = await self._conn.fetchval(
                "SELECT 1 FROM files WHERE id = $1 AND deleted_at IS NULL FOR SHARE", anexo_id
            )
            if fila is None:
                return "anexo_no_disponible"
        lote = await self._conn.fetchval(
            """
            SELECT l.codigo
              FROM eliminacion_lote_items li
              JOIN eliminacion_lotes l ON l.id = li.lote_id
              JOIN expediente_radicados er ON er.expediente_id = li.expediente_id
             WHERE er.radicado_id = $1 AND l.estado IN ('borrador', 'publicado', 'avalado')
             LIMIT 1
            """,
            radicado_id,
        )
        return f"lote:{lote}" if lote is not None else None

    async def insert_acta_firma_excepcion(self, data: dict) -> asyncpg.Record | None:
        """Inserta la constancia. `ON CONFLICT DO NOTHING`: `None` para la perdedora de una
        carrera (misma (transferencia, rol, ordinal) o misma sustituida: NO debe asentar un acto
        que no produjo). Si el rol ya firmó personalmente, el declarante es parte de la
        transferencia o la cadena no se puede continuar (revocación sin sellar/proteger), los
        triggers levantan `CheckViolationError` con `constraint_name` estable."""
        await self._sp()
        cols = list(data.keys())
        ph = ", ".join(f"${i}" for i in range(1, len(cols) + 1))
        return await self._conn.fetchrow(
            f"INSERT INTO transferencia_acta_firma_excepcion ({', '.join(cols)}) "
            f"VALUES ({ph}) ON CONFLICT DO NOTHING "
            f"RETURNING {_ACTA_FIRMA_EXCEPCION_COLS}",
            *data.values(),
        )

    async def insert_acta_firma_excepcion_revocacion(self, data: dict) -> asyncpg.Record | None:
        """Revocación de UNA excepción: fila nueva, nunca UPDATE. `ON CONFLICT DO NOTHING` ->
        `None` para la perdedora de una carrera (ya estaba revocada)."""
        await self._sp()
        cols = list(data.keys())
        ph = ", ".join(f"${i}" for i in range(1, len(cols) + 1))
        return await self._conn.fetchrow(
            f"INSERT INTO transferencia_acta_firma_excepcion_revocacion ({', '.join(cols)}) "
            f"VALUES ({ph}) ON CONFLICT DO NOTHING "
            "RETURNING id, excepcion_id, revocada_por, fundamento, revocada_en, "
            "revocacion_version, revocacion_sha256, firma_id, firmado_file_id, xades_level, "
            "firma_personal_id, firmado_personal_file_id, xades_level_personal, "
            "revocante_nombre, revocante_cargo, revocante_fuente, fundamento_sal, "
            "fundamento_compromiso, fundamento_compromiso_algoritmo, causa, "
            "sobre_firma_id, sobre_file_id, sobre_sha256, sobre_xades_level",
            *data.values(),
        )

    async def insert_acta_firma_personal(self, data: dict) -> asyncpg.Record | None:
        """Inserta la fila de firma personal -- `ON CONFLICT (transferencia_id,
        rol) DO NOTHING`: bajo una carrera manual-vs-manual (dos peticiones
        concurrentes de `firmar_personal` para el MISMO rol, ambas ya
        pasaron el chequeo de idempotencia de lectura y ambas firmaron con
        signature-service, ver `TransferenciaService.firmar_personal`), solo
        UNA gana la escritura local -- `None` para la perdedora, que NUNCA
        debe escribir un asiento `archive.acta_firmada_personal` fantasma
        (misma clase de riesgo S1 que `mark_acta_firmada`)."""
        await self._sp()
        cols = list(data.keys())
        ph = ", ".join(f"${i}" for i in range(1, len(cols) + 1))
        return await self._conn.fetchrow(
            f"INSERT INTO transferencia_acta_firma_personal ({', '.join(cols)}) "
            f"VALUES ({ph}) ON CONFLICT (transferencia_id, rol) DO NOTHING "
            f"RETURNING {_ACTA_FIRMA_PERSONAL_COLS}",
            *data.values(),
        )

    async def list_acta_firmas_pendientes(self, limit: int) -> builtins.list[asyncpg.Record]:
        """Actas `'pendiente_firma'` elegibles para el job de reconciliación
        (gemela de `IndexRepository.list_pending_signature`). A diferencia
        del índice (append-only, `DISTINCT ON` sobre versiones), el acta es
        1:1 por transferencia -- no hay versión que resolver. Excluye
        `reconcile_agotado=TRUE` y respeta el backoff
        (`reconcile_proximo_at IS NULL OR <= now()`); mismo orden
        `NULLS FIRST` que su gemela (recién degradadas primero)."""
        await self._sp()
        return list(
            await self._conn.fetch(
                """
                SELECT taf.transferencia_id, taf.reconcile_intentos,
                       ta.acta_fuid_xml, ta.indice_version
                FROM transferencia_acta_firma taf
                JOIN transferencia_acta ta ON ta.transferencia_id = taf.transferencia_id
                WHERE taf.estado = 'pendiente_firma'
                  AND taf.reconcile_agotado = false
                  AND (taf.reconcile_proximo_at IS NULL OR taf.reconcile_proximo_at <= now())
                ORDER BY taf.reconcile_proximo_at ASC NULLS FIRST
                LIMIT $1
                """,
                limit,
            )
        )

    # -----------------------------------------------------------------
    # ADR-050: petición del sello del ACTA firmada (transfer_received)
    # -----------------------------------------------------------------

    async def get_acta_firma_seal(self, transferencia_id: uuid.UUID) -> asyncpg.Record | None:
        """Fila de `transferencia_acta_firma` con la petición de su sello, para
        `TransferenciaService.sellar_acta` (disparo post-commit y reconciliación)."""
        await self._sp()
        return await self._conn.fetchrow(
            f"SELECT {_ACTA_FIRMA_COLS}, {_ACTA_FIRMA_SEAL_COLS} "
            "FROM transferencia_acta_firma WHERE transferencia_id = $1",
            transferencia_id,
        )

    async def mark_acta_seal_requested(self, transferencia_id: uuid.UUID, seal_id: uuid.UUID) -> int:
        """Anota el sello pedido. Idempotente: solo la primera escritura cuenta (0 si otra
        llamada concurrente ya lo anotó; el llamador no escribe un asiento fantasma)."""
        await self._sp()
        result = await self._conn.execute(
            "UPDATE transferencia_acta_firma SET seal_requested_at = now(), seal_id = $2, "
            "seal_request_proximo_at = NULL, seal_request_ultimo_error = NULL "
            "WHERE transferencia_id = $1 AND seal_requested_at IS NULL",
            transferencia_id,
            seal_id,
        )
        return int(result.split()[-1])

    async def bump_acta_seal_request(
        self,
        transferencia_id: uuid.UUID,
        *,
        proximo_at: datetime | None,
        ultimo_error: str,
        agotado: bool,
    ) -> None:
        await self._sp()
        await self._conn.execute(
            "UPDATE transferencia_acta_firma SET "
            "seal_request_intentos = seal_request_intentos + 1, "
            "seal_request_proximo_at = $2, seal_request_ultimo_error = $3, "
            "seal_request_agotado = $4 WHERE transferencia_id = $1",
            transferencia_id,
            proximo_at,
            ultimo_error,
            agotado,
        )

    async def list_acta_seal_request_pending(self, limit: int) -> builtins.list[asyncpg.Record]:
        """Actas 'firmado' cuyo sello aún no se pidió, no agotadas y con el backoff cumplido."""
        await self._sp()
        return list(
            await self._conn.fetch(
                """
                SELECT transferencia_id, seal_request_intentos
                  FROM transferencia_acta_firma
                 WHERE estado = 'firmado' AND seal_requested_at IS NULL
                   AND seal_request_agotado = FALSE
                   AND (seal_request_proximo_at IS NULL OR seal_request_proximo_at <= now())
                 ORDER BY seal_request_proximo_at ASC NULLS FIRST
                 LIMIT $1
                """,
                limit,
            )
        )

    # -----------------------------------------------------------------
    # ADR-050: petición del sello de cada FIRMA PERSONAL (transfer_signature) y de cada
    # constancia de firma inobtenible o su revocación (transfer_exception). Una fila por acto
    # en `transferencia_seal_request`, insertada en la MISMA tx que el acto.
    # -----------------------------------------------------------------

    async def insert_seal_request(
        self,
        *,
        event: str,
        owner_type: str,
        owner_id: str,
        transferencia_id: uuid.UUID,
        firma_personal_id: uuid.UUID | None = None,
        excepcion_id: uuid.UUID | None = None,
        revocacion_id: uuid.UUID | None = None,
    ) -> None:
        await self._sp()
        await self._conn.execute(
            "INSERT INTO transferencia_seal_request (event, owner_type, owner_id, transferencia_id, "
            "firma_personal_id, excepcion_id, revocacion_id) VALUES ($1, $2, $3, $4, $5, $6, $7) "
            "ON CONFLICT (event, owner_type, owner_id) DO NOTHING",
            event,
            owner_type,
            owner_id,
            transferencia_id,
            firma_personal_id,
            excepcion_id,
            revocacion_id,
        )

    async def get_seal_request(
        self, event: str, owner_type: str, owner_id: str
    ) -> asyncpg.Record | None:
        """La petición con el expediente de su transferencia y el instante del acto (base de
        la retención): la firma personal, la declaración o la revocación."""
        await self._sp()
        return await self._conn.fetchrow(
            """
            SELECT r.*, t.expediente_id,
                   COALESCE(rv.revocada_en, e.declarada_en, fp.creada_en) AS actuada_en,
                   COALESCE(fp.rol, e.rol, er.rol) AS rol
              FROM transferencia_seal_request r
              JOIN transferencias t ON t.id = r.transferencia_id
              LEFT JOIN transferencia_acta_firma_personal fp ON fp.id = r.firma_personal_id
              LEFT JOIN transferencia_acta_firma_excepcion e ON e.id = r.excepcion_id
              LEFT JOIN transferencia_acta_firma_excepcion_revocacion rv ON rv.id = r.revocacion_id
              LEFT JOIN transferencia_acta_firma_excepcion er ON er.id = rv.excepcion_id
             WHERE r.event = $1 AND r.owner_type = $2 AND r.owner_id = $3
            """,
            event,
            owner_type,
            owner_id,
        )

    async def seal_request_files(self, fila: asyncpg.Record) -> builtins.list[tuple[uuid.UUID, str, str]]:
        """Los archivos firmados del acto, `(file_id, role, nombre)`: la firma personal; o el
        XML sellado de la constancia (o su revocación), su firma personal y su sobre."""
        await self._sp()
        if fila["firma_personal_id"] is not None:
            r = await self._conn.fetchrow(
                "SELECT rol, firmado_file_id FROM transferencia_acta_firma_personal WHERE id = $1",
                fila["firma_personal_id"],
            )
            if r is None or r["firmado_file_id"] is None:
                return []
            return [(r["firmado_file_id"], "signature", f"firma-personal-{r['rol']}.xml")]
        if fila["excepcion_id"] is not None:
            tabla, clave, nombre = "transferencia_acta_firma_excepcion", fila["excepcion_id"], "constancia"
        else:
            tabla, clave, nombre = (
                "transferencia_acta_firma_excepcion_revocacion",
                fila["revocacion_id"],
                "revocacion",
            )
        r = await self._conn.fetchrow(
            f"SELECT firmado_file_id, firmado_personal_file_id, sobre_file_id FROM {tabla} WHERE id = $1",
            clave,
        )
        if r is None:
            return []
        archivos = []
        if r["firmado_file_id"] is not None:
            archivos.append((r["firmado_file_id"], "acta", f"{nombre}.xml"))
        if r["firmado_personal_file_id"] is not None:
            archivos.append((r["firmado_personal_file_id"], "signature", f"{nombre}-firma-personal.xml"))
        if r["sobre_file_id"] is not None:
            archivos.append((r["sobre_file_id"], "envelope", f"{nombre}-sobre.xml"))
        return archivos

    async def mark_seal_requested(
        self, event: str, owner_type: str, owner_id: str, seal_id: uuid.UUID
    ) -> int:
        await self._sp()
        result = await self._conn.execute(
            "UPDATE transferencia_seal_request SET seal_requested_at = now(), seal_id = $4, "
            "seal_request_proximo_at = NULL, seal_request_ultimo_error = NULL "
            "WHERE event = $1 AND owner_type = $2 AND owner_id = $3 AND seal_requested_at IS NULL",
            event,
            owner_type,
            owner_id,
            seal_id,
        )
        return int(result.split()[-1])

    async def bump_seal_request(
        self,
        event: str,
        owner_type: str,
        owner_id: str,
        *,
        proximo_at: datetime | None,
        ultimo_error: str,
        agotado: bool,
    ) -> None:
        await self._sp()
        await self._conn.execute(
            "UPDATE transferencia_seal_request SET "
            "seal_request_intentos = seal_request_intentos + 1, "
            "seal_request_proximo_at = $4, seal_request_ultimo_error = $5, "
            "seal_request_agotado = $6 WHERE event = $1 AND owner_type = $2 AND owner_id = $3",
            event,
            owner_type,
            owner_id,
            proximo_at,
            ultimo_error,
            agotado,
        )

    async def list_seal_request_pending(self, limit: int) -> builtins.list[asyncpg.Record]:
        """Peticiones sin sello pedido, no agotadas y con el backoff cumplido."""
        await self._sp()
        return list(
            await self._conn.fetch(
                """
                SELECT event, owner_type, owner_id, seal_request_intentos
                  FROM transferencia_seal_request
                 WHERE seal_requested_at IS NULL AND seal_request_agotado = FALSE
                   AND (seal_request_proximo_at IS NULL OR seal_request_proximo_at <= now())
                 ORDER BY seal_request_proximo_at ASC NULLS FIRST
                 LIMIT $1
                """,
                limit,
            )
        )

    async def list_cadena_seals(
        self, transferencia_id: uuid.UUID, rol: str
    ) -> builtins.list[asyncpg.Record]:
        """Los sellos ya pedidos de la cadena del rol (constancias y revocaciones), para
        alinear su retención a la del último eslabón (A3)."""
        await self._sp()
        return list(
            await self._conn.fetch(
                """
                SELECT r.owner_id, r.seal_id
                  FROM transferencia_seal_request r
                  LEFT JOIN transferencia_acta_firma_excepcion e ON e.id = r.excepcion_id
                  LEFT JOIN transferencia_acta_firma_excepcion_revocacion rv ON rv.id = r.revocacion_id
                  LEFT JOIN transferencia_acta_firma_excepcion er ON er.id = rv.excepcion_id
                 WHERE r.event = 'transfer_exception' AND r.transferencia_id = $1
                   AND COALESCE(e.rol, er.rol) = $2 AND r.seal_id IS NOT NULL
                """,
                transferencia_id,
                rol,
            )
        )

    async def seal_request_personal(self, firma_personal_id: uuid.UUID) -> asyncpg.Record | None:
        """La petición del sello de una firma personal (paquete de entrega)."""
        await self._sp()
        return await self._conn.fetchrow(
            "SELECT seal_requested_at, seal_id FROM transferencia_seal_request "
            "WHERE firma_personal_id = $1",
            firma_personal_id,
        )
