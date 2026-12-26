-- OrpycaMCP — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
-- Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
--
-- Active steps take the due date and document type of their radicado when they have none.
-- Closed steps keep what they were processed with. Same instant as `end_of_local_day`,
-- in the default zone of TZ_RADICACION: a migration cannot read the app's settings.

UPDATE flow_steps s
   SET due_at = COALESCE(s.due_at, (r.due_date + time '23:59:59') AT TIME ZONE 'America/Bogota'),
       doc_type = COALESCE(s.doc_type, r.doc_type)
  FROM radicados r
 WHERE r.id = s.radicado_id
   AND s.status IN ('pending', 'in_progress')
   AND r.status NOT IN ('closed', 'anulado')
   AND ((s.due_at IS NULL AND r.due_date IS NOT NULL) OR s.doc_type IS NULL);
