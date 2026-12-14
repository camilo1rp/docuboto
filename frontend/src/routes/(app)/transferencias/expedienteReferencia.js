// Docuboto — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
// Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
// Contacto: aurigadl@gmail.com
//
// Software libre: este archivo se distribuye bajo la Licencia Pública General
// Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
// conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
// SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.

/**
 * Lectura de expedientes que hace la pantalla de transferencias por el proxy
 * BFF (ADR-056). Resolver un código a su UUID lo hace
 * `$lib/utils/expedientePorCodigo.js`, común con el archivo físico.
 */

/**
 * Ficha de un expediente para etiquetar el listado (`anotarCodigoExpediente`).
 * `null` si no existe o quien mira no puede leerlo (no-read-up).
 * @param {string} id
 * @returns {Promise<any|null>}
 */
export async function obtenerExpediente(id) {
  const res = await fetch(`/api/v1/expedientes/${encodeURIComponent(id)}`);
  return res.ok ? await res.json() : null;
}
