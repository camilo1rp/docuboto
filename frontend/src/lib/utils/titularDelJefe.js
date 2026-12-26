// Docuboto — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
// Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
// Contacto: aurigadl@gmail.com
//
// Software libre: este archivo se distribuye bajo la Licencia Pública General
// Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
// conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
// SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.

/**
 * titularDelJefe.js — la frase que abre el panel de quien firma (CR-001 UI-49).
 *
 * Una plantilla con datos, no un texto generado: dice lo mismo con el asistente apagado.
 */

/** @param {number} n @param {string} uno @param {string} varios */
const cuantos = (n, uno, varios) => `${n.toLocaleString("es-CO")} ${n === 1 ? uno : varios}`;

/**
 * @param {{ dependencia: { nombre: string }|null, vencidos: { total: number, error: string|null },
 *           porVencer: number|null }|null|undefined} d
 * @returns {string} vacío si no hay con qué afirmarlo
 */
export function titularDelJefe(d) {
  if (!d?.dependencia || d.vencidos.error) return "";
  const { nombre } = d.dependencia;
  const vencidos = cuantos(d.vencidos.total, "vencido", "vencidos");
  if (d.porVencer === null) return d.vencidos.total ? `Tiene ${vencidos} en ${nombre}.` : "";
  if (!d.vencidos.total && !d.porVencer) return `Nada vencido ni por vencer en ${nombre}.`;
  if (!d.vencidos.total)
    return `Tiene ${d.porVencer.toLocaleString("es-CO")} por vencer en ${nombre}.`;
  return `Tiene ${vencidos} y ${d.porVencer.toLocaleString("es-CO")} por vencer en ${nombre}.`;
}
