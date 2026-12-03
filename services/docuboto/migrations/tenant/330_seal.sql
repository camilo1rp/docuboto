-- OrpycaMCP — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
-- Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
--
-- ADR-050 §1 y §4: el sellado.
--
-- Al ocurrir un hecho que la norma considera definitivo (cierre del expediente,
-- transferencia, ejecución de la eliminación), sus artefactos se SELLAN: cada uno
-- se copia al bucket con Object Lock `orpycamcp-{slug}-sealed` (clave = sha256)
-- con una retención que no se puede levantar antes de la fecha que calcula la TRD,
-- y un manifiesto firmado con el sello institucional los enumera. Un sello nace
-- `pending` y pasa a `sealed` cuando todos sus objetos y su manifiesto están bajo
-- retención; si la nube no responde, el hecho igual se consuma y el bucle
-- `seal-pending` lo reintenta.

CREATE TABLE seal (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    event text NOT NULL,
    owner_type text NOT NULL,
    owner_id text NOT NULL,
    expediente_id text,
    status text DEFAULT 'pending' NOT NULL,
    retain_until timestamp with time zone,
    deferred_reason text,
    retention_mode text NOT NULL,
    legal_hold boolean DEFAULT false NOT NULL,
    metadata jsonb DEFAULT '{}'::jsonb NOT NULL,
    manifest_file_id uuid,
    manifest_sha256 character varying(64),
    manifest_firma_id uuid,
    attempts integer DEFAULT 0 NOT NULL,
    next_attempt_at timestamp with time zone DEFAULT now() NOT NULL,
    last_error text,
    requested_by text,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    sealed_at timestamp with time zone,
    renewed_at timestamp with time zone,
    CONSTRAINT seal_pkey PRIMARY KEY (id),
    CONSTRAINT seal_event_check CHECK ((event = ANY (ARRAY['expediente_closed'::text, 'transfer_received'::text, 'transfer_signature'::text, 'transfer_exception'::text, 'elimination_act_signed'::text, 'elimination_executed'::text, 'signature_renewed'::text]))),
    CONSTRAINT seal_owner_type_check CHECK ((owner_type = ANY (ARRAY['expediente'::text, 'transferencia'::text, 'acto'::text, 'lote'::text, 'firma'::text]))),
    -- El contenido del expediente es suyo: expediente_id = owner_id.
    CONSTRAINT seal_expediente_owner_check CHECK (((owner_type <> 'expediente'::text) OR (expediente_id = owner_id))),
    CONSTRAINT seal_status_check CHECK ((status = ANY (ARRAY['pending'::text, 'sealed'::text]))),
    CONSTRAINT seal_retention_mode_check CHECK ((retention_mode = ANY (ARRAY['COMPLIANCE'::text, 'GOVERNANCE'::text]))),
    -- Retención diferida (valoración pendiente, ADR-043): sin fecha, solo el hold.
    CONSTRAINT seal_deferred_check CHECK (((retain_until IS NULL) = (deferred_reason IS NOT NULL))),
    CONSTRAINT seal_deferred_hold_check CHECK (((deferred_reason IS NULL) OR legal_hold)),
    CONSTRAINT seal_sealed_manifest_check CHECK (((status <> 'sealed'::text) OR ((manifest_file_id IS NOT NULL) AND (sealed_at IS NOT NULL)))),
    CONSTRAINT seal_owner_event_key UNIQUE (event, owner_type, owner_id)
);

COMMENT ON COLUMN seal.event IS 'Qué hecho lo pidió. Cuatro actos lo disparan (cierre, transferencia, eliminación, renovación LTA de lo ya sellado), pero cada artefacto FIRMADO que un acto produce en su momento lleva su propio sello: expediente_closed (índice y anexos), transfer_received (acta FUID firmada), transfer_signature (cada firma personal), transfer_exception (cada acta de firma inobtenible o su revocación, con su sobre), elimination_act_signed (acta, antes de ejecutar), elimination_executed (lápidas), signature_renewed (el XML renovado por LTA).';
COMMENT ON COLUMN seal.expediente_id IS 'El expediente al que pertenece lo sellado, si alguno (el contenido, el acta de su transferencia, sus firmas). Un hold del expediente alcanza a todos sus sellos; la disposición solo espera a los de su contenido (owner_type=expediente). NULL en lo que es de un lote de eliminación.';

COMMENT ON TABLE seal IS 'Un sello por hecho y dueño (ADR-050). pending: aún hay objetos o manifiesto sin retención aplicada, el bucle seal-pending reintenta con backoff (next_attempt_at). sealed: todo bajo Object Lock. Nunca se borra.';
COMMENT ON COLUMN seal.retain_until IS 'Retención calculada por la TRD (storage.schemas.preservacion.RetentionFields). NULL solo con retención diferida: entonces el sello es legal hold hasta que la valoración fije la fecha.';
COMMENT ON COLUMN seal.metadata IS 'Lo que el dueño aporta al manifiesto (serie TRD, número del expediente, huella del índice, pid del asiento). Se copia tal cual al manifiesto firmado.';
COMMENT ON COLUMN seal.manifest_file_id IS 'files.id del manifiesto XML firmado (XAdES, sello institucional) que enumera los objetos del sello. También queda sellado (seal_object role=manifest).';

CREATE INDEX ix_seal_pending ON seal USING btree (next_attempt_at) WHERE (status = 'pending'::text);
CREATE INDEX ix_seal_owner ON seal USING btree (owner_type, owner_id);
CREATE INDEX ix_seal_expediente ON seal USING btree (expediente_id) WHERE (expediente_id IS NOT NULL);

CREATE TABLE seal_object (
    seal_id uuid NOT NULL,
    file_id uuid NOT NULL,
    sha256 character varying(64) NOT NULL,
    role text NOT NULL,
    name text NOT NULL,
    size bigint NOT NULL,
    mime_type text,
    version_id text,
    sealed_at timestamp with time zone,
    CONSTRAINT seal_object_pkey PRIMARY KEY (seal_id, file_id),
    CONSTRAINT seal_object_seal_fkey FOREIGN KEY (seal_id) REFERENCES seal(id) ON DELETE RESTRICT,
    CONSTRAINT seal_object_role_check CHECK ((role = ANY (ARRAY['index'::text, 'document'::text, 'acta'::text, 'signature'::text, 'envelope'::text, 'tombstones'::text, 'manifest'::text])))
);

COMMENT ON TABLE seal_object IS 'Cada artefacto de un sello. file_id queda como referencia aunque la disposición purgue después la fila de files: el manifiesto es la prueba de que existió. Un file_id aquí impide la purga de huérfanos.';
COMMENT ON COLUMN seal_object.sealed_at IS 'Cuándo quedó la retención aplicada y releída en el bucket -sealed. NULL = pendiente.';

CREATE INDEX ix_seal_object_sha256 ON seal_object USING btree (sha256);
CREATE INDEX ix_seal_object_file ON seal_object USING btree (file_id);

-- Un sello es prueba: no se borra ni se trunca. Sus objetos tampoco.
CREATE FUNCTION reject_seal_delete() RETURNS trigger
    LANGUAGE plpgsql
    AS $$
BEGIN
    RAISE EXCEPTION 'seal y seal_object no se borran (ADR-050): un sello es prueba de un hecho archivístico';
END;
$$;

CREATE TRIGGER trg_seal_no_borrar BEFORE DELETE ON seal FOR EACH ROW EXECUTE FUNCTION reject_seal_delete();
CREATE TRIGGER trg_seal_no_truncar BEFORE TRUNCATE ON seal FOR EACH STATEMENT EXECUTE FUNCTION reject_seal_delete();
CREATE TRIGGER trg_seal_object_no_borrar BEFORE DELETE ON seal_object FOR EACH ROW EXECUTE FUNCTION reject_seal_delete();
CREATE TRIGGER trg_seal_object_no_truncar BEFORE TRUNCATE ON seal_object FOR EACH STATEMENT EXECUTE FUNCTION reject_seal_delete();
