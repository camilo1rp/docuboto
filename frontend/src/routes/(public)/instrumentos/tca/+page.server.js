// Docuboto — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
// Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
// Contacto: aurigadl@gmail.com
//
// Software libre: este archivo se distribuye bajo la Licencia Pública General
// Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
// conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
// SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.

/**
 * (public)/instrumentos/tca — La tabla de control de acceso de lo que rige (ADR-055 §2):
 * qué series son de información pública, clasificada o reservada (Ley 1712 de 2014,
 * arts. 18 y 19), con su fundamento. Sin publicar, 404; si la app no responde, 503.
 */
import { error } from "@sveltejs/kit";

import { fetchPublicInstrument } from "$lib/server/publicInstruments.server.js";

/** @param {import('@sveltejs/kit').ServerLoadEvent} event */
export async function load({ fetch }) {
  const r = await fetchPublicInstrument(fetch, "/tca");
  if (r.status === "ok") return { tca: r.data };
  if (r.status === "error") {
    throw error(503, {
      message: "La tabla de control de acceso no se puede consultar en este momento",
    });
  }
  throw error(404, { message: "La entidad no tiene publicada una tabla de control de acceso" });
}
