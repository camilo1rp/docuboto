// Docuboto — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
// Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
// Contacto: aurigadl@gmail.com
//
// Software libre: este archivo se distribuye bajo la Licencia Pública General
// Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
// conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
// SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.

/**
 * /admin/preservacion/api/sellado/[sealId]/reintentar —
 * `POST /api/v1/seals/{seal_id}/retry`: el sello pendiente pasa al frente de la
 * cola y el bucle `seal-pending` lo toma en su próxima pasada.
 */

import { json } from "@sveltejs/kit";

import { UUID_RE, proxySellos, sinSesion } from "$lib/server/sellosProxy.server.js";

/** @type {import('./$types').RequestHandler} */
export async function POST({ locals, params }) {
  if (!locals.accessToken) return sinSesion();
  if (!UUID_RE.test(params.sealId ?? "")) {
    return json(
      { error: "validation_error", detail: "Identificador de sello inválido." },
      { status: 400 },
    );
  }
  return proxySellos(locals, `/seals/${params.sealId}/retry`, { method: "POST" });
}
