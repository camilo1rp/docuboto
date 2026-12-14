// Docuboto — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
// Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
// Contacto: aurigadl@gmail.com
//
// Software libre: este archivo se distribuye bajo la Licencia Pública General
// Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
// conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
// SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.

/**
 * /admin/preservacion/api/sellado/peticiones — Peticiones de sello que archive
 * aún no registró: `GET /api/v1/seals/requests[?exhausted=true]`.
 */

import { paginacion, proxySellos } from "$lib/server/sellosProxy.server.js";

/** @type {import('./$types').RequestHandler} */
export async function GET({ locals, url }) {
  const qs = paginacion(url);
  if (url.searchParams.get("exhausted") === "true") qs.set("exhausted", "true");
  return proxySellos(locals, `/seals/requests?${qs}`);
}
