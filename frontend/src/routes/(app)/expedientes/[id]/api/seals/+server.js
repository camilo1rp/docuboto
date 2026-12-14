// Docuboto — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
// Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
// Contacto: aurigadl@gmail.com
//
// Software libre: este archivo se distribuye bajo la Licencia Pública General
// Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
// conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
// SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.

/**
 * /expedientes/[id]/api/seals — Proxy SSR: los sellos del expediente (ADR-050).
 *
 * GET /api/v1/expedientes/{id}/seals → `SealResponse[]` (archive media hacia
 * storage con el clearance VIGENTE; 404 neutro si el expediente no es visible).
 * Una lista vacía es legítima: un expediente abierto aún no tiene sello.
 */

import { json } from "@sveltejs/kit";

import { UUID_RE, proxySellos, sinSesion } from "$lib/server/sellosProxy.server.js";

/** @type {import('./$types').RequestHandler} */
export async function GET({ locals, params }) {
  if (!locals.accessToken) return sinSesion();
  if (!UUID_RE.test(params.id ?? "")) {
    return json(
      { error: "validation_error", detail: "Identificador de expediente inválido." },
      { status: 400 },
    );
  }
  return proxySellos(locals, `/expedientes/${params.id}/seals`);
}
