// Docuboto — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
// Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
// Contacto: aurigadl@gmail.com
//
// Software libre: este archivo se distribuye bajo la Licencia Pública General
// Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
// conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
// SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.

/**
 * (public)/instrumentos/[kind]/[code] — Una serie de la TRD o una agrupación de la TVD,
 * en su versión vigente (ADR-055). `kind` solo puede ser `trd` o `tvd`: cualquier otro
 * valor es 404 sin llamar a la app. Una serie en borrador o derogada responde 404, igual
 * que un código inventado.
 */
import { error } from "@sveltejs/kit";

import { fetchPublicInstrument } from "$lib/server/publicInstruments.server.js";
import { SERIES_KINDS } from "$lib/utils/publicInstruments.js";

/** @param {import('@sveltejs/kit').ServerLoadEvent} event */
export async function load({ params, fetch }) {
  const kind = /** @type {string} */ (params.kind);
  if (!SERIES_KINDS.includes(/** @type {any} */ (kind))) {
    throw error(404, { message: "No existe ese instrumento" });
  }
  const r = await fetchPublicInstrument(fetch, `/${kind}/${encodeURIComponent(params.code ?? "")}`);
  if (r.status === "ok") return { kind, serie: r.data };
  if (r.status === "error") {
    throw error(503, { message: "El instrumento no se puede consultar en este momento" });
  }
  throw error(404, { message: "La entidad no tiene publicada esa serie" });
}
