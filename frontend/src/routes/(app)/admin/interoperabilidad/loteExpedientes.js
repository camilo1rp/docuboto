// Docuboto — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
// Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
// Contacto: aurigadl@gmail.com
//
// Software libre: este archivo se distribuye bajo la Licencia Pública General
// Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
// conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
// SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.

/**
 * Los expedientes de una carga masiva, listos para `POST /batch/expedientes`.
 *
 * **Los radicados se vinculan por `radicado_ids`, y solo por ahí.**
 * `tracking_numbers` es una lista de etiquetas PARALELA por índice a
 * `radicado_ids` (E15 perfil v4, R1), no otra forma de nombrar un radicado. La
 * pantalla pedía «números de radicado a vincular», los mandaba en
 * `tracking_numbers` con `radicado_ids` vacío, y el lote terminaba «Completado ·
 * 0 con error» con un expediente sin un solo radicado dentro.
 *
 * Por eso cada número se resuelve a su UUID (`GET /documents/by-tracking/{n}`,
 * que aplica el no-read-up) y salen las dos listas alineadas. Esto lo hacía el
 * proxy `/admin/interoperabilidad/api/lotes/expedientes`; con el proxy BFF único
 * (ADR-056) lo hace la página.
 */

import { resolverRadicado } from "../../envios/radicadoPorNumero.js";

/**
 * @typedef {{name: string, description: string, tracking_numbers: string}} FilaExpediente
 * @typedef {{name: string, description: string|null, radicado_ids?: string[], tracking_numbers?: string[]}} ExpedienteLote
 */

/**
 * @param {typeof globalThis.fetch} fetchFn
 * @param {FilaExpediente[]} filas lo que tecleó la persona; los números van separados por coma
 * @returns {Promise<{expedientes: ExpedienteLote[], noResueltos: string[]}>}
 *   `noResueltos` no vacío significa que el lote NO se debe crear: un expediente
 *   al que le falta un documento no es uno incompleto, es uno equivocado.
 */
export async function prepareBatchExpedientes(fetchFn, filas) {
  /** @type {string[]} */
  const noResueltos = [];
  /** @type {ExpedienteLote[]} */
  const expedientes = [];
  for (const fila of filas) {
    /** @type {ExpedienteLote} */
    const item = { name: fila.name.trim(), description: fila.description.trim() || null };
    const numeros = fila.tracking_numbers
      .split(",")
      .map((t) => t.trim())
      .filter(Boolean);
    /** @type {string[]} */
    const ids = [];
    /** @type {string[]} */
    const etiquetas = [];
    // En orden y uno a uno: las dos listas son paralelas por índice, y
    // desalinearlas etiquetaría cada radicado con el número del siguiente.
    for (const numero of numeros) {
      const id = await resolverRadicado(fetchFn, numero);
      if (id) {
        ids.push(id);
        etiquetas.push(numero);
      } else {
        noResueltos.push(numero);
      }
    }
    if (ids.length > 0) {
      item.radicado_ids = ids;
      item.tracking_numbers = etiquetas;
    }
    expedientes.push(item);
  }
  return { expedientes, noResueltos };
}

/**
 * Lo que se dice cuando algún número no lleva a un radicado.
 * @param {string[]} noResueltos
 */
export function unresolvedRadicadosMessage(noResueltos) {
  return (
    `No se pudo identificar ${noResueltos.length === 1 ? "el radicado" : "los radicados"}: ` +
    `${noResueltos.join(", ")}. Compruebe el número, o si tiene acceso a ese documento.`
  );
}
