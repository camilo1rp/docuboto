// Docuboto — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
// Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
// Contacto: aurigadl@gmail.com
//
// Software libre: este archivo se distribuye bajo la Licencia Pública General
// Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
// conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
// SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.

/**
 * /admin/preservacion/api/sellado/peticiones/reintentar —
 * `POST /api/v1/seals/requests/retry` con `{event, request_id}` y nada más
 * (allowlist: el cuerpo no pasa entero).
 */

import { json } from "@sveltejs/kit";

import { proxySellos, sinSesion } from "$lib/server/sellosProxy.server.js";

/** @type {import('./$types').RequestHandler} */
export async function POST({ locals, request }) {
  if (!locals.accessToken) return sinSesion();
  const cuerpo = await request.json().catch(() => null);
  const event = cuerpo?.event;
  const requestId = cuerpo?.request_id;
  if (typeof event !== "string" || typeof requestId !== "string" || !requestId) {
    return json(
      { error: "validation_error", detail: "Falta el hecho o la clave de la petición." },
      { status: 400 },
    );
  }
  return proxySellos(locals, "/seals/requests/retry", {
    method: "POST",
    body: { event, request_id: requestId },
  });
}
