// Docuboto — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
// Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
// Contacto: aurigadl@gmail.com
//
// Software libre: este archivo se distribuye bajo la Licencia Pública General
// Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
// conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
// SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.

/** El único proxy BFF (ADR-056): la lógica y la lista blanca están en `bff.server.js`. */

import { reenviar } from "$lib/server/bff.server.js";

export const GET = reenviar;
export const POST = reenviar;
export const PUT = reenviar;
export const PATCH = reenviar;
export const DELETE = reenviar;

// La app distingue `/x` de `/x/` (`redirect_slashes=False`) y la tabla también:
// sin esto, SvelteKit redirigiría la variante con barra antes de llegar aquí.
export const trailingSlash = "ignore";
