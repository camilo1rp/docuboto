// Docuboto — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
// Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
// Contacto: aurigadl@gmail.com
//
// Software libre: este archivo se distribuye bajo la Licencia Pública General
// Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
// conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
// SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.

/**
 * La entidad del portal público, para las páginas de `(public)`.
 *
 * Desde ADR-056 esas páginas llaman `/api/v1/public/{tenant}/…` por el proxy BFF
 * único, así que el navegador necesita el slug. Sale de la configuración de
 * despliegue (`PORTAL_TENANT_SLUG`), nunca de la URL. `null` si no está puesta:
 * cada página se declara entonces no habilitada, sin llamar a nada.
 */
import { PUBLIC_TENANT } from "$lib/utils/config.server.js";

export function load() {
  return { tenantPortal: PUBLIC_TENANT || null };
}
