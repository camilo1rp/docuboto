// Docuboto — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
// Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
// Contacto: aurigadl@gmail.com
//
// Software libre: este archivo se distribuye bajo la Licencia Pública General
// Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
// conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
// SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.

/**
 * Un expediente por su CÓDIGO, para las pantallas que actúan sobre él
 * (vincularlo a una unidad o localizarlo en el archivo físico, transferirlo).
 *
 * La app pide el UUID (`/unidades/{id}/expedientes`, `/expedientes/{id}/unidades`)
 * y ninguna pantalla lo muestra: lo que la persona tiene delante es el código
 * impreso en la carátula (`EXP-2026-0020`). Esta resolución vivía en los proxies
 * de `/archivo-fisico/api` y `/transferencias/api`; con el proxy BFF único
 * (ADR-056) la hace la página. El loader de la ficha usa su gemelo de servidor,
 * `$lib/server/expedienteRef.js`.
 *
 * La coincidencia es EXACTA: la búsqueda es de texto completo y devuelve
 * parecidos; vincular una carpeta a una caja, decir dónde está o transferirla
 * son actos sobre un expediente concreto, y el más parecido no vale.
 */

const UUID_RE = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

/**
 * @param {typeof globalThis.fetch} fetchFn
 * @param {string} referencia código o UUID del expediente
 * @returns {Promise<string|null>} el UUID, o `null` si no hay una única
 *   coincidencia exacta que quien busca pueda ver
 */
export async function resolveExpedienteId(fetchFn, referencia) {
  const ref = (referencia ?? "").trim();
  if (!ref) return null;
  // Con el UUID no se gasta una búsqueda: quien lo tenga (un enlace) no se queda fuera.
  if (UUID_RE.test(ref)) return ref;
  try {
    const res = await fetchFn(`/api/v1/expedientes/search?q=${encodeURIComponent(ref)}&size=20`);
    if (!res.ok) return null;
    const cuerpo = await res.json().catch(() => null);
    const hits = Array.isArray(cuerpo?.hits) ? cuerpo.hits : [];
    const exactos = hits.filter((h) => String(h?.code ?? "").trim() === ref);
    return exactos.length === 1 ? String(exactos[0].id) : null;
  } catch {
    return null;
  }
}

/** Lo que se dice cuando el código no lleva a un expediente. */
export const EXPEDIENTE_NO_ENCONTRADO =
  "No se encontró un expediente con ese número. Revise el código (ej. EXP-2026-0020).";
