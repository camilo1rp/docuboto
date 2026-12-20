// Docuboto — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
// Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
// Contacto: aurigadl@gmail.com
//
// Software libre: este archivo se distribuye bajo la Licencia Pública General
// Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
// conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
// SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.

/**
 * (public)/instrumentos/ccd — El cuadro de clasificación documental publicado (Ley 1712
 * de 2014, art. 13; ADR-055). Sin publicar, 404; si la app no responde, 503.
 */
import { error } from "@sveltejs/kit";

import { fetchPublicInstrument } from "$lib/server/publicInstruments.server.js";

/** @param {import('@sveltejs/kit').ServerLoadEvent} event */
export async function load({ fetch }) {
  const r = await fetchPublicInstrument(fetch, "/ccd");
  if (r.status === "ok") return { cuadro: r.data };
  if (r.status === "error") {
    throw error(503, {
      message: "El cuadro de clasificación no se puede consultar en este momento",
    });
  }
  throw error(404, { message: "La entidad no tiene publicado un cuadro de clasificación" });
}
