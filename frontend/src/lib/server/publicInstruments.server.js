// Docuboto — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
// Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
// Contacto: aurigadl@gmail.com
//
// Software libre: este archivo se distribuye bajo la Licencia Pública General
// Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
// conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
// SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.

/**
 * Lectura de los instrumentos publicados para las páginas de `(public)/instrumentos`
 * (ADR-055 §1 y PR 2). Sin sesión: la app los sirve sin autenticar.
 *
 * Tres respuestas que las páginas no deben confundir:
 *
 * - `unavailable`: el despliegue no tiene `PORTAL_TENANT_SLUG`; no se llama a nada.
 * - `not_published`: la app responde 404 (la entidad no lo ha publicado, o no existe:
 *   la app no distingue los dos casos, y aquí tampoco).
 * - `error`: cualquier otro fallo (503 incluido). «No se pudo consultar» y «no está
 *   publicado» son afirmaciones distintas, y presentar la primera como la segunda
 *   diría algo falso sobre la entidad.
 */
import { API_V1, PUBLIC_TENANT } from "$lib/utils/config.server.js";

/**
 * @typedef {{status: "ok", data: any} | {status: "unavailable" | "not_published" | "error"}} InstrumentResult
 */

/**
 * @param {typeof fetch} fetch
 * @param {string} subpath ruta bajo el tenant, ya codificada (`""`, `/ccd`, `/trd/100`…)
 * @returns {Promise<InstrumentResult>}
 */
export async function fetchPublicInstrument(fetch, subpath) {
  if (!PUBLIC_TENANT) return { status: "unavailable" };
  try {
    const res = await fetch(
      `${API_V1}/public/archive/instruments/${encodeURIComponent(PUBLIC_TENANT)}${subpath}`,
    );
    if (res.status === 404) return { status: "not_published" };
    if (!res.ok) return { status: "error" };
    return { status: "ok", data: await res.json() };
  } catch {
    return { status: "error" };
  }
}
