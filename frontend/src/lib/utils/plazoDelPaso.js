// Docuboto — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
// Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
// Contacto: aurigadl@gmail.com
//
// Software libre: este archivo se distribuye bajo la Licencia Pública General
// Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
// conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
// SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.

/**
 * plazoDelPaso.js — la fecha límite de un paso nuevo.
 *
 * El servidor guarda la fecha que llega, sin mirar la del radicado: un paso creado sin
 * ella queda sin semáforo y fuera del aviso de vencidos, aunque el radicado sí venza. Las
 * ventanas de asignar y trasladar traen escrita la del radicado, y avisan si se borra.
 */
import { formatearFecha } from "$lib/utils/fecha.js";

/**
 * Vencimiento del radicado, para quien solo tiene el paso.
 *
 * @param {string} radicadoId
 * @returns {Promise<string>} fecha pura, o vacío si el radicado no tiene plazo
 */
export async function vencimientoDelRadicado(radicadoId) {
  const res = await fetch(`/api/v1/documents/${encodeURIComponent(radicadoId)}`);
  const cuerpo = await res.json();
  if (!res.ok) throw cuerpo;
  return cuerpo.due_date ?? "";
}

/**
 * Lo que conviene saber junto al campo de la fecha.
 *
 * @param {string} elegida
 * @param {string|null|undefined} vence vencimiento del radicado
 */
export function pistaDelPlazo(elegida, vence) {
  if (!vence) return "";
  const fecha = formatearFecha(vence, { estilo: "medio" });
  if (!elegida) {
    return `Sin fecha, el trámite queda sin semáforo ni aviso de vencimiento. El radicado vence el ${fecha}.`;
  }
  if (elegida === vence) return "Es la fecha en que vence el radicado.";
  if (elegida > vence) return `Es posterior al vencimiento del radicado, el ${fecha}.`;
  return `El radicado vence el ${fecha}.`;
}
