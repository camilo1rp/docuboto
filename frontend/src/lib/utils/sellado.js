// Docuboto — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
// Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
// Contacto: aurigadl@gmail.com
//
// Software libre: este archivo se distribuye bajo la Licencia Pública General
// Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
// conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
// SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.

/**
 * Textos del archivo sellado (ADR-050): los sellos que ponen bajo Object Lock, en
 * la nube de la entidad, lo que un hecho archivístico dejó firmado. No confundir con
 * los «sellos de archivo» de `sellos.js` (la cadena ArchiveTimeStamp de una firma
 * XAdES-LTA).
 */

/** Qué hecho pidió el sello. */
export const EVENTO_LABELS = {
  expediente_closed: "Cierre del expediente",
  transfer_received: "Acta de transferencia",
  transfer_signature: "Firma del acta de transferencia",
  transfer_exception: "Constancia de firma inobtenible",
  elimination_act_signed: "Acta de eliminación",
  elimination_executed: "Lápidas de la eliminación",
  signature_renewed: "Renovación de firma (LTA)",
};

export const ESTADO_SELLO_LABELS = {
  pending: "Pendiente",
  sealed: "Sellado",
};

/** Lo que respondió el reintento manual de una petición, dicho a la persona. */
export const RESULTADO_REINTENTO = {
  pedido: {
    ok: true,
    texto: "Petición registrada. El sello se completará en la próxima pasada del sellado.",
  },
  pendiente: {
    ok: false,
    texto: "La petición volvió a fallar. Quedó en cola y el sistema la seguirá intentando.",
  },
  agotado: {
    ok: false,
    texto: "La petición volvió a fallar y agotó sus reintentos automáticos.",
  },
  omitido: {
    ok: true,
    texto: "No había nada que pedir: el sello ya estaba registrado.",
  },
};

/** @param {string|null|undefined} id */
export function idCorto(id) {
  return id ? String(id).slice(0, 8) : "—";
}

/**
 * De quién es el sello o la petición, sin nombrar lo reservado.
 * @param {{reserved?: boolean, event?: string, owner_type?: string, owner_id?: string|null,
 *   expediente_code?: string|null, lote_codigo?: string|null, transferencia_id?: string|null}} f
 */
export function textoDueno(f) {
  if (f.reserved) return "Expediente reservado";
  if (f.expediente_code) return `Expediente ${f.expediente_code}`;
  if (f.lote_codigo) return `Lote ${f.lote_codigo}`;
  const tipo = f.owner_type ?? tipoDeEvento(f.event);
  const id = f.owner_id ?? f.transferencia_id;
  const nombres = {
    expediente: "Expediente",
    transferencia: "Transferencia",
    acto: "Acto de la transferencia",
    lote: "Lote de eliminación",
    firma: "Firma",
  };
  return `${nombres[tipo] ?? "Dueño"} ${idCorto(id)}`;
}

/** @param {string|undefined} event */
function tipoDeEvento(event) {
  if (event === "expediente_closed") return "expediente";
  if (event === "transfer_exception") return "acto";
  if (event?.startsWith("transfer_")) return "transferencia";
  if (event?.startsWith("elimination_")) return "lote";
  return undefined;
}

/**
 * La retención de un sello: fecha, diferida (valoración pendiente) o hold.
 * @param {{retain_until?: string|null, deferred_reason?: string|null, legal_hold?: boolean}} s
 * @param {(iso: string) => string} fmt
 */
export function textoRetencion(s, fmt) {
  if (s.deferred_reason) return "Diferida: espera la valoración";
  return s.retain_until ? `Hasta ${fmt(s.retain_until)}` : "—";
}
