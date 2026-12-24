// Docuboto — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
// Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
// Contacto: aurigadl@gmail.com
//
// Software libre: este archivo se distribuye bajo la Licencia Pública General
// Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
// conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
// SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.

/**
 * Pantalla de inicio de quien acaba de entrar. Los permisos no vienen en el token:
 * se leen de `/auth/me`, igual que en `(app)/+layout.server.js`.
 */
import { decodeJwt } from "$lib/services/auth.server.js";
import { API_V1 } from "$lib/utils/config.server.js";
import { inicioPorPerfil } from "$lib/utils/inicioPorPerfil.js";

/**
 * @param {typeof fetch|undefined} fetchFn
 * @param {string|undefined} accessToken
 * @returns {Promise<string>}
 */
export async function pantallaDeInicio(fetchFn, accessToken) {
  if (!fetchFn || !accessToken) return inicioPorPerfil(null);
  try {
    const res = await fetchFn(`${API_V1}/auth/me`, {
      headers: {
        Authorization: `Bearer ${accessToken}`,
        "X-Tenant-Slug": decodeJwt(accessToken)?.tenant_slug ?? "",
      },
    });
    const me = res.ok ? await res.json() : null;
    return inicioPorPerfil(Array.isArray(me?.permissions) ? me.permissions : null);
  } catch {
    // Entrar no depende de esto.
    return inicioPorPerfil(null);
  }
}
