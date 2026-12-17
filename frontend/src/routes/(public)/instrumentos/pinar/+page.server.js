// Docuboto — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
// Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
// Contacto: aurigadl@gmail.com
//
// Software libre: este archivo se distribuye bajo la Licencia Pública General
// Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
// conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
// SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.

/**
 * (public)/instrumentos/pinar — El PINAR vigente (Decreto 1080 de 2015,
 * art. 2.8.2.5.8; ADR-055): el que está en ejecución o, si no hay, el último aprobado.
 * Sin publicar, 404; si la app no responde, 503.
 */
import { error } from "@sveltejs/kit";

import { fetchPublicInstrument } from "$lib/server/publicInstruments.server.js";

/** @param {import('@sveltejs/kit').ServerLoadEvent} event */
export async function load({ fetch }) {
  const r = await fetchPublicInstrument(fetch, "/pinar");
  if (r.status === "ok") return { pinar: r.data };
  if (r.status === "error") {
    throw error(503, { message: "El PINAR no se puede consultar en este momento" });
  }
  throw error(404, { message: "La entidad no tiene publicado un PINAR" });
}
