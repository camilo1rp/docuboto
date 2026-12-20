// Docuboto — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
// Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
// Contacto: aurigadl@gmail.com
//
// Software libre: este archivo se distribuye bajo la Licencia Pública General
// Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
// conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
// SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.

/**
 * Identificar el radicado al que se manda un envío postal.
 *
 * El backend crea el envío en `POST /documents/{uuid}/envios`: necesita el UUID.
 * La persona tiene delante el NÚMERO de radicado. Antes el formulario pedía el
 * UUID «disponible en el detalle del radicado en la Bandeja», y ese detalle no lo
 * muestra ni deja copiarlo: registrar un envío desde la interfaz era imposible.
 *
 * Esta resolución vivía en el proxy `/envios/api/crear`; con el proxy BFF único
 * (ADR-056) la hace la página con la consulta exacta por número.
 */

export const UUID_RE = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

/**
 * UUID del radicado a partir de lo que escribió la persona: el UUID tal cual, o
 * el número de radicado resuelto con `GET /documents/by-tracking/{número}`, que
 * busca la coincidencia EXACTA (y responde el mismo 404 si no existe o no se puede
 * ver). Devuelve `null` si no hay radicado: no se elige uno aproximado para mandar
 * correo físico.
 *
 * @param {typeof globalThis.fetch} fetchFn
 * @param {string} entrada número de radicado o UUID
 * @returns {Promise<string|null>}
 */
export async function resolverRadicado(fetchFn, entrada) {
  const valor = entrada.trim();
  if (!valor) return null;
  // Con un UUID no se gasta una consulta: quien lo tenga (una integración, un
  // enlace) no se queda fuera.
  if (UUID_RE.test(valor)) return valor;
  try {
    // Los números se emiten en mayúsculas; quien los teclea no siempre.
    const numero = valor.toUpperCase();
    const res = await fetchFn(`/api/v1/documents/by-tracking/${encodeURIComponent(numero)}`);
    if (!res.ok) return null;
    const data = await res.json().catch(() => null);
    return typeof data?.id === "string" ? data.id : null;
  } catch {
    return null;
  }
}
