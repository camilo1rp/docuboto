-- OrpycaMCP — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
-- Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
--
-- Electronic index of a case file.

-- ── expediente_indice ─────────────────────────────────────────────────────────

CREATE TABLE expediente_indice (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    expediente_id uuid NOT NULL,
    version integer NOT NULL,
    xml text NOT NULL,
    xml_sha256 character(64) NOT NULL,
    content_hash character(64) NOT NULL,
    algoritmo text DEFAULT 'SHA-256'::text NOT NULL,
    xsd_version text DEFAULT 'v1'::text NOT NULL,
    num_documentos integer NOT NULL,
    estado text DEFAULT 'vigente'::text NOT NULL,
    firma_id uuid,
    firmado_file_id uuid,
    generado_por text,
    generado_ts timestamp with time zone DEFAULT now() NOT NULL,
    reconcile_intentos integer DEFAULT 0 NOT NULL,
    reconcile_proximo_at timestamp with time zone,
    reconcile_ultimo_error text,
    reconcile_agotado boolean DEFAULT false NOT NULL,
    seal_requested_at timestamp with time zone,
    seal_id uuid,
    seal_request_intentos integer DEFAULT 0 NOT NULL,
    seal_request_proximo_at timestamp with time zone,
    seal_request_ultimo_error text,
    seal_request_agotado boolean DEFAULT false NOT NULL,
    CONSTRAINT expediente_indice_estado_check CHECK ((estado = ANY (ARRAY['vigente'::text, 'pendiente_firma'::text, 'firmado'::text]))),
    CONSTRAINT expediente_indice_expediente_id_version_key UNIQUE (expediente_id, version),
    CONSTRAINT expediente_indice_pkey PRIMARY KEY (id),
    CONSTRAINT expediente_indice_expediente_id_fkey FOREIGN KEY (expediente_id) REFERENCES expedientes(id) ON DELETE CASCADE
);

COMMENT ON COLUMN expediente_indice.reconcile_intentos IS 'Reintentos consumidos por el job de reconciliación del sellado (residual Ac. AGN 001/2024 art. 4.3.2.4).';

COMMENT ON COLUMN expediente_indice.reconcile_proximo_at IS 'Próximo intento elegible del job (backoff exponencial); NULL = elegible de inmediato.';

COMMENT ON COLUMN expediente_indice.reconcile_ultimo_error IS 'Motivo del último fallo de sellado — visible en GET /expedientes/indices/pendientes-firma.';

COMMENT ON COLUMN expediente_indice.reconcile_agotado IS 'TRUE cuando se agotó indice_reconciliation_max_intentos: permanece pendiente_firma, requiere intervención manual (POST /indice/firmar).';

COMMENT ON COLUMN expediente_indice.seal_requested_at IS 'Cuándo quedó registrado el sello del cierre (ADR-050: seal event=expediente_closed con el índice firmado y los anexos). El sello lo completa storage (bucle seal-pending); aquí solo se sabe que se pidió. NULL = aún no pedido.';

COMMENT ON COLUMN expediente_indice.seal_id IS 'seal.id del sello del cierre — foránea lógica a storage.';

COMMENT ON COLUMN expediente_indice.seal_request_intentos IS 'Reintentos de run_once_seal_request pidiendo el sello (sin TRD, document no responde…).';

COMMENT ON COLUMN expediente_indice.seal_request_agotado IS 'TRUE cuando se agotaron los reintentos de pedir el sello: requiere intervención manual.';

CREATE INDEX idx_indice_exp ON expediente_indice USING btree (expediente_id, version DESC);
CREATE INDEX ix_expediente_indice_reconcile_pendiente ON expediente_indice USING btree (reconcile_proximo_at) WHERE ((estado = 'pendiente_firma'::text) AND (reconcile_agotado = false));
CREATE INDEX ix_expediente_indice_seal_pendiente ON expediente_indice USING btree (seal_request_proximo_at) WHERE ((estado = 'firmado'::text) AND (seal_requested_at IS NULL) AND (seal_request_agotado = false));

-- ── expediente_indice_item ────────────────────────────────────────────────────

CREATE TABLE expediente_indice_item (
    indice_id uuid NOT NULL,
    document_id uuid NOT NULL,
    orden integer NOT NULL,
    titulo text,
    tipologia text,
    fecha_declaracion date,
    fecha_archivado timestamp with time zone,
    valor_huella character(64),
    funcion_resumen text DEFAULT 'SHA-256'::text NOT NULL,
    formato text,
    tamano_bytes bigint,
    folios integer,
    orden_documental integer,
    nivel_seguridad_snapshot smallint,
    estado text,
    dependencia_productora_codigo integer,
    dependencia_productora_nombre text,
    folio_from integer,
    folio_to integer,
    CONSTRAINT ck_expediente_indice_item_estado CHECK (((estado IS NULL) OR (estado = ANY (ARRAY['vinculado'::text, 'excluido'::text])))),
    CONSTRAINT expediente_indice_item_folio_range_pair_check CHECK (((folio_from IS NULL) = (folio_to IS NULL))),
    CONSTRAINT expediente_indice_item_folio_range_check CHECK (((folio_from IS NULL) OR ((folio_from >= 1) AND (folio_to >= folio_from)))),
    CONSTRAINT expediente_indice_item_folios_check CHECK (((folios IS NULL) OR (folios >= 0))),
    CONSTRAINT expediente_indice_item_tamano_bytes_check CHECK (((tamano_bytes IS NULL) OR (tamano_bytes >= 0))),
    CONSTRAINT expediente_indice_item_pkey PRIMARY KEY (indice_id, document_id),
    CONSTRAINT expediente_indice_item_indice_id_fkey FOREIGN KEY (indice_id) REFERENCES expediente_indice(id) ON DELETE CASCADE
);

COMMENT ON COLUMN expediente_indice_item.fecha_declaracion IS 'DEPRECADA desde E15 perfil v4 (R2): nunca poblada. La fecha de declaración se deriva de fecha_archivado/added_at (equivalencia declaracion == incorporacion; Orfeo SGD_EXP_FECH vs fech_radi) — una sola fuente de verdad, ver <fechaDeclaracion> en el XML (index_builder.build_xml). Columna conservada NULL por compatibilidad histórica de la tabla; no usar.';

COMMENT ON COLUMN expediente_indice_item.folios IS 'Snapshot inmutable de folios en la versión del índice (E15 RT-15); NULL = no declarado.';

COMMENT ON COLUMN expediente_indice_item.orden_documental IS 'Snapshot del orden_documental ESTABLE del vínculo al generar esta versión del índice (E15 perfil v3); NULL en versiones anteriores a v3.';

COMMENT ON COLUMN expediente_indice_item.nivel_seguridad_snapshot IS 'Snapshot de expedientes.nivel_seguridad al generar esta versión (listaControlAcceso, E15 perfil v3); NULL en versiones anteriores a v3.';

COMMENT ON COLUMN expediente_indice_item.estado IS 'Snapshot de expediente_radicados.estado (vinculado/excluido) al generar esta versión, para reconstruir el hueco trazable en versiones históricas; NULL en versiones anteriores a v3.';

COMMENT ON COLUMN expediente_indice_item.dependencia_productora_codigo IS 'Snapshot inmutable de expediente_radicados.dependencia_productora_codigo en la versión del índice (E15 perfil v4); NULL en versiones anteriores a v4 o en vínculos sin productora declarada.';

COMMENT ON COLUMN expediente_indice_item.dependencia_productora_nombre IS 'Snapshot inmutable de expediente_radicados.dependencia_productora_nombre; ver dependencia_productora_codigo.';

COMMENT ON COLUMN expediente_indice_item.folio_from IS 'Snapshot inmutable de expediente_radicados.folio_from en la versión del índice (ADR-055 §3); NULL = el vínculo no estaba foliado al generar esta versión.';

COMMENT ON COLUMN expediente_indice_item.folio_to IS 'Snapshot inmutable de expediente_radicados.folio_to; ver folio_from.';
