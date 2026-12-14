-- OrpycaMCP — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
-- Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
--
-- Preservation: plans, migrations, events and legal holds.

-- ── preservacion_plan ─────────────────────────────────────────────────────────

CREATE TABLE preservacion_plan (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    version integer NOT NULL,
    formatos_destino text[] DEFAULT '{}'::text[] NOT NULL,
    num_copias integer DEFAULT 1 NOT NULL,
    periodicidad_fixity_dias integer DEFAULT 180 NOT NULL,
    politica_migracion text,
    contingencia text,
    creado_por text,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    formatos_origen text[] DEFAULT '{}'::text[] NOT NULL,
    CONSTRAINT preservacion_plan_pkey PRIMARY KEY (id),
    CONSTRAINT preservacion_plan_version_key UNIQUE (version)
);

COMMENT ON COLUMN preservacion_plan.formatos_origen IS 'Tipos MIME que la entidad declara en riesgo de obsolescencia (RF-PRE-04). Vacío = política no declarada en el plan.';

-- ── preservacion_migracion ────────────────────────────────────────────────────

CREATE TABLE preservacion_migracion (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    file_id_origen uuid NOT NULL,
    file_id_destino uuid,
    formato_origen text NOT NULL,
    formato_destino text NOT NULL,
    sha256_origen character(64) NOT NULL,
    sha256_destino character(64),
    herramienta text NOT NULL,
    estado text NOT NULL,
    motivo text,
    iniciada_por uuid,
    iniciada_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT preservacion_migracion_estado_check CHECK ((estado = ANY (ARRAY['migrado'::text, 'fallido'::text, 'no_verificado'::text]))),
    CONSTRAINT preservacion_migracion_forma_check CHECK (((estado <> 'migrado'::text) OR ((file_id_destino IS NOT NULL) AND (sha256_destino ~ '^[0-9a-f]{64}$'::text)))),
    CONSTRAINT preservacion_migracion_sha_origen_check CHECK ((sha256_origen ~ '^[0-9a-f]{64}$'::text)),
    CONSTRAINT preservacion_migracion_pkey PRIMARY KEY (id)
);

COMMENT ON TABLE preservacion_migracion IS 'Cadena de procedencia de una migración de formato (E10, RF-PRE-04): origen y destino, hashes antes y después, herramienta y desenlace. El original NUNCA se reemplaza.';

COMMENT ON COLUMN preservacion_migracion.estado IS 'migrado (derivado producido Y verificado conforme) | fallido (no se pudo convertir, o el resultado no era conforme) | no_verificado (se convirtió pero no había con qué comprobar la conformidad -- NO se promueve a copia de preservación).';

CREATE INDEX ix_preservacion_migracion_origen ON preservacion_migracion USING btree (file_id_origen, iniciada_at DESC);
CREATE UNIQUE INDEX ux_preservacion_migracion_vigente ON preservacion_migracion USING btree (file_id_origen, formato_destino) WHERE (estado = 'migrado'::text);

-- ── preservacion_evento ───────────────────────────────────────────────────────

CREATE TABLE preservacion_evento (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    object_ref text NOT NULL,
    tipo character varying(24) NOT NULL,
    resultado character varying(16) DEFAULT 'ok'::character varying NOT NULL,
    hash_before character(64),
    hash_after character(64),
    detalle jsonb,
    agente text,
    ts timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT preservacion_evento_resultado_check CHECK ((resultado IN ('ok', 'fallo', 'no_evaluado'))),
    CONSTRAINT preservacion_evento_pkey PRIMARY KEY (id)
);

CREATE INDEX ix_preservacion_evento_obj ON preservacion_evento USING btree (object_ref, ts);

-- ── preservacion_legal_hold ───────────────────────────────────────────────────

CREATE TABLE preservacion_legal_hold (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    expediente_id text NOT NULL,
    motivo_tipo text NOT NULL,
    fundamento text NOT NULL,
    acta_ref text NOT NULL,
    fijado_por uuid,
    fijado_at timestamp with time zone DEFAULT now() NOT NULL,
    levantado_por uuid,
    levantado_at timestamp with time zone,
    levantado_fundamento text,
    levantado_acta_ref text,
    CONSTRAINT ck_plh_fijado_por CHECK (((motivo_tipo = 'valoracion_pendiente'::text) OR (fijado_por IS NOT NULL))),
    CONSTRAINT ck_plh_fundamento CHECK ((length(btrim(fundamento)) >= 10)),
    CONSTRAINT ck_plh_levantamiento CHECK ((((levantado_at IS NULL) AND (levantado_fundamento IS NULL) AND (levantado_acta_ref IS NULL)) OR ((levantado_at IS NOT NULL) AND (levantado_fundamento IS NOT NULL) AND (levantado_acta_ref IS NOT NULL)))),
    CONSTRAINT ck_plh_motivo CHECK ((motivo_tipo = ANY (ARRAY['judicial'::text, 'disciplinario'::text, 'fiscal'::text, 'administrativo'::text, 'ddhh_memoria_historica'::text, 'valoracion_pendiente'::text]))),
    CONSTRAINT preservacion_legal_hold_pkey PRIMARY KEY (id)
);

COMMENT ON TABLE preservacion_legal_hold IS 'Retenciones legales por MOTIVO (C-5/C7). Los sellos del expediente (seal.expediente_id) están en legal hold mientras exista >= 1 fila activa.';

CREATE INDEX ix_plh_expediente_activo ON preservacion_legal_hold USING btree (expediente_id) WHERE (levantado_at IS NULL);
CREATE UNIQUE INDEX ux_plh_valoracion_activa ON preservacion_legal_hold USING btree (expediente_id) WHERE ((motivo_tipo = 'valoracion_pendiente'::text) AND (levantado_at IS NULL));

-- ── Functions ─────────────────────────────────────────────────────────────────

CREATE FUNCTION reject_plh_mutation() RETURNS trigger
    LANGUAGE plpgsql
    AS $$
BEGIN
    IF TG_OP = 'UPDATE' THEN
        IF OLD.levantado_at IS NULL
           AND NEW.levantado_at IS NOT NULL
           AND NEW.id = OLD.id
           AND NEW.expediente_id = OLD.expediente_id
           AND NEW.motivo_tipo = OLD.motivo_tipo
           AND NEW.fundamento = OLD.fundamento
           AND NEW.acta_ref = OLD.acta_ref
           AND NEW.fijado_por IS NOT DISTINCT FROM OLD.fijado_por
           AND NEW.fijado_at = OLD.fijado_at THEN
            RETURN NEW;
        END IF;
        RAISE EXCEPTION 'preservacion_legal_hold: el único UPDATE admitido es levantar un hold activo (una vez)';
    END IF;
    RAISE EXCEPTION 'preservacion_legal_hold es append-only (Ley 594/2000): % rechazado', TG_OP;
END;
$$;

-- Una pasada de la verificación periódica de fixity (ADR-050): rehash de los blobs
-- en disco y comprobación de su réplica en la nube. La última fila dice cuándo
-- le vuelve a tocar a la entidad (preservacion_plan.periodicidad_fixity_dias).
CREATE TABLE fixity_run (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    started_at timestamp with time zone DEFAULT now() NOT NULL,
    finished_at timestamp with time zone,
    blobs_checked integer DEFAULT 0 NOT NULL,
    blobs_missing integer DEFAULT 0 NOT NULL,
    blobs_corrupt integer DEFAULT 0 NOT NULL,
    replicas_checked integer DEFAULT 0 NOT NULL,
    replicas_missing integer DEFAULT 0 NOT NULL,
    replicas_mismatch integer DEFAULT 0 NOT NULL,
    replica_orphans_deleted integer DEFAULT 0 NOT NULL,
    sealed_checked integer DEFAULT 0 NOT NULL,
    sealed_missing integer DEFAULT 0 NOT NULL,
    sealed_mismatch integer DEFAULT 0 NOT NULL,
    problems jsonb DEFAULT '[]'::jsonb NOT NULL,
    CONSTRAINT fixity_run_pkey PRIMARY KEY (id)
);

COMMENT ON TABLE fixity_run IS 'Pasadas de la verificación de fixity (ADR-050). problems: hasta 100 {sha256, where: disk|replica|sealed, status, detail}; el asiento de auditoría fixity.checked lleva los mismos conteos.';

CREATE INDEX ix_fixity_run_started ON fixity_run USING btree (started_at DESC);

-- ── Triggers ──────────────────────────────────────────────────────────────────

CREATE TRIGGER trg_plh_no_mutar BEFORE DELETE OR UPDATE ON preservacion_legal_hold FOR EACH ROW EXECUTE FUNCTION reject_plh_mutation();
CREATE TRIGGER trg_plh_no_truncar BEFORE TRUNCATE ON preservacion_legal_hold FOR EACH STATEMENT EXECUTE FUNCTION reject_plh_mutation();
