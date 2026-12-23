// Docuboto — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
// Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
// Contacto: aurigadl@gmail.com
//
// Software libre: este archivo se distribuye bajo la Licencia Pública General
// Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
// conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
// SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.

/**
 * Estado del formulario de Radicar (CR-001 UI-20).
 *
 * Lo comparten la página y sus bloques (remitente, documento, metadatos,
 * destino), y es lo que el autoguardado de PR-21 escribirá en `sessionStorage`.
 *
 * Es una FÁBRICA y no un store de módulo: un store único sobreviviría a la
 * navegación y la página volvería con los datos del radicado anterior. Cada
 * montaje de la página crea el suyo.
 */
import { writable } from "svelte/store";
import { coerceSchemaValue } from "$lib/utils/schemaField.js";

/**
 * @typedef {{
 *   docType: 'E'|'S'|'I'|'',
 *   subject: string,
 *   senderName: string,
 *   senderEntity: string,
 *   destinatarios: any[],
 *   remitentes: any[],
 *   originDeptCode: string,
 *   destDeptCode: string,
 *   pages: string,
 *   observations: string,
 *   nivelSeguridad: string,
 *   responseDays: string,
 *   docClass: string,
 *   extraMetadata: Record<string, any>,
 *   selectedSerieId: string,
 *   destDeptCodeFlujo: string,
 * }} RadicarForm
 */

/** Los tres tipos de radicado, con su texto y su icono. */
export const DOC_TYPE_OPTIONS = [
  {
    value: "E",
    label: "Entrada",
    icon: "fa-inbox",
    desc: "Documento recibido de fuera de la entidad",
  },
  {
    value: "S",
    label: "Salida",
    icon: "fa-paper-plane",
    desc: "Documento enviado hacia el exterior",
  },
  {
    value: "I",
    label: "Interno",
    icon: "fa-exchange-alt",
    desc: "Comunicación entre dependencias internas",
  },
];

/** @returns {RadicarForm} */
export function valoresIniciales() {
  return {
    docType: "",
    subject: "",
    senderName: "",
    senderEntity: "",
    // Destinatarios de una Salida (E01, RF-RAD-05): uno o varios, con su
    // contacto congelado para este envío. Conviven con `senderName` y
    // `senderEntity`, que siguen alimentando búsqueda, reportes e índice.
    destinatarios: [],
    // El remitente de una Entrada, elegido del directorio: una lista de uno
    // para reutilizar el mismo componente y el mismo formato de actor.
    remitentes: [],
    originDeptCode: "",
    destDeptCode: "",
    pages: "0",
    observations: "",
    // Como texto: el `bind:value` de un `<select>` devuelve texto.
    nivelSeguridad: "1",
    responseDays: "",
    docClass: "",
    extraMetadata: {},
    selectedSerieId: "",
    destDeptCodeFlujo: "",
  };
}

/** @param {Partial<RadicarForm>} [inicial] */
export function crearFormularioRadicar(inicial = {}) {
  const store = writable({ ...valoresIniciales(), ...inicial });
  return {
    ...store,
    /** @param {Partial<RadicarForm>} [conservar] lo que «Radicar otro» mantiene */
    reiniciar: (conservar = {}) => store.set({ ...valoresIniciales(), ...conservar }),
  };
}

/**
 * Los actores que viajan en el POST, con el primero marcado como principal.
 *
 * «Sin decidir» es la opción vacía del selector de envío (`""`), y el backend
 * solo admite `email|fisico|ambos` o `null`: mandar la cadena vacía hacía que
 * TODA entrada con un remitente elegido del directorio fallara con 422 si no se
 * decidía antes el envío (medido en la pila, 2026-10-02).
 *
 * @param {RadicarForm} f
 */
export function actoresPayload(f) {
  const lista = f.docType === "E" ? f.remitentes : f.docType === "S" ? f.destinatarios : [];
  return lista.map((a, i) => ({ ...a, canal: a.canal || null, principal: i === 0 }));
}

/**
 * El cuerpo del POST `/api/v1/documents`.
 *
 * @param {RadicarForm} f
 * @param {{ anexos: AnexoItem[], plantilla: any }} extra
 * @returns {import('$lib/types/api.js').DocumentCreate}
 */
export function construirPayload(f, { anexos, plantilla }) {
  const anexosPayload = anexos
    .filter((a) => a.uploaded && a.fileId)
    .map((a, idx) => ({
      file_id: a.fileId,
      filename: a.name,
      file_size: a.size,
      mime_type: a.mime || null,
      tipo_anexo: null,
      es_principal: idx === 0,
      folios: null,
    }));

  // Metadatos extra del tipo documental: lista blanca campo a campo por las
  // claves del esquema (nunca se reenvía `extraMetadata` íntegro) y coerción por
  // tipo declarado. El backend valida con jsonschema estricto (Draft 2020-12) y
  // rechaza un booleano o un enum enviado como texto de `<select>`.
  // `coerceSchemaValue` devuelve `undefined` para vacíos, no soportados o
  // coerción inválida, y esas claves no se asignan.
  const propiedades = plantilla?.json_schema?.properties ?? {};
  /** @type {Record<string, any>} */
  const metadata = {};
  for (const [key, propSchema] of Object.entries(propiedades)) {
    const valor = coerceSchemaValue(propSchema, f.extraMetadata[key]);
    if (valor !== undefined) metadata[key] = valor;
  }

  // El destino del paso Flujo solo existe en salidas e internas: una entrada no
  // lo ve, y uno que quedara de antes no puede ganarle al que sí está en pantalla.
  const destino = (f.docType !== "E" && f.destDeptCodeFlujo) || f.destDeptCode;
  return {
    doc_type: /** @type {'E'|'S'|'I'} */ (f.docType),
    subject: f.subject.trim(),
    doc_class: f.docClass || null,
    origin_dept: null,
    dest_dept: null,
    origin_dept_code: f.originDeptCode ? Number(f.originDeptCode) : null,
    dest_dept_code: destino ? Number(destino) : null,
    sender_name: f.senderName.trim() || null,
    sender_entity: f.senderEntity.trim() || null,
    pages: Number(f.pages) || 0,
    observations: f.observations.trim() || null,
    nivel_seguridad: /** @type {1|2|3} */ (Number(f.nivelSeguridad) || 1),
    response_days: f.responseDays ? Number(f.responseDays) : null,
    metadata,
    anexos: anexosPayload,
    actores: actoresPayload(f),
  };
}

/**
 * El cuerpo de una salida (HTML del editor) como texto, para cuando el radicado
 * pasa a ser una entrada, cuyas observaciones son texto plano. Sin esto el campo
 * aparecía con `<p></p>` escrito, y así se guardaba.
 *
 * @param {string} html
 */
export function textoPlano(html) {
  if (!/<[a-z][^>]*>/i.test(html)) return html;
  const doc = new DOMParser().parseFromString(
    html.replace(/<br\s*\/?>|<\/(p|li|h[1-6]|div)>/gi, "\n"),
    "text/html",
  );
  return (doc.body.textContent ?? "").replace(/\n{3,}/g, "\n\n").trim();
}

// ---------------------------------------------------------------------------
// Anexos
// ---------------------------------------------------------------------------

/**
 * @typedef {{ id: string, file: File, name: string, size: number, mime: string, uploading: boolean, uploaded: boolean, error: string, fileId: string|null }} AnexoItem
 */

let secuenciaAnexo = 0;

/**
 * Un anexo nuevo. El identificador es único en la sesión del navegador: lo
 * usan la lista reordenable y el documento leído en el paso 0.
 *
 * @param {File} file
 * @param {string|null} [fileId] si ya está en el almacén
 * @returns {AnexoItem}
 */
export function nuevoAnexo(file, fileId = null) {
  return {
    id: `anexo-${++secuenciaAnexo}`,
    file,
    name: file.name,
    size: file.size,
    mime: file.type,
    uploading: false,
    uploaded: fileId !== null,
    error: "",
    fileId,
  };
}

/** @param {number} bytes */
export function formatSize(bytes) {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1048576) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / 1048576).toFixed(1)} MB`;
}
