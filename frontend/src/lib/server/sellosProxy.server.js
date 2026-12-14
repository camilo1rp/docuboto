// Docuboto — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
// Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
// Contacto: aurigadl@gmail.com
//
// Software libre: este archivo se distribuye bajo la Licencia Pública General
// Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
// conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
// SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.

/**
 * sellosProxy.server.js — El proxy SSR (D-05) de la pantalla de sellos
 * (`/api/v1/seals`, ADR-050 PR 2b-3). Cinco rutas finas lo usan; la sesión, las
 * cabeceras, `X-Total-Count` y el 503 de conexión viven aquí una sola vez.
 *
 * USUA_PERM_ADMIN ≥3 en el backend: un 403 se propaga tal cual y la UI lo dice
 * «Sin permiso», nunca «no hay sellos».
 */

import { json } from "@sveltejs/kit";

import { API_V1 } from "$lib/utils/config.server.js";
import { headersFor } from "$lib/server/trdCircuitoProxy.server.js";

export const UUID_RE = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

/** 401: sin sesión no se valida ni se llama a nada (D-05). */
export function sinSesion() {
  return json({ error: "unauthenticated", detail: "Sesión no válida." }, { status: 401 });
}

/**
 * @param {any} locals
 * @param {string} path ruta bajo `/api/v1`, con su query ya armada
 * @param {{method?: string, body?: unknown}} [init]
 */
export async function proxySellos(locals, path, init = {}) {
  if (!locals.accessToken) return sinSesion();
  const conCuerpo = init.body !== undefined;
  try {
    const res = await fetch(`${API_V1}${path}`, {
      method: init.method ?? "GET",
      headers: headersFor(locals, conCuerpo),
      body: conCuerpo ? JSON.stringify(init.body) : undefined,
    });
    const data = await res.json().catch(() => ({}));
    const total = res.headers.get("X-Total-Count");
    return json(data, {
      status: res.status,
      headers: total ? { "X-Total-Count": total } : undefined,
    });
  } catch {
    return json(
      { error: "connection_error", detail: "No se pudo consultar el archivo sellado." },
      { status: 503 },
    );
  }
}

/**
 * `page` y `size` acotados (tope 100: el backend responde 422 por encima).
 * @param {URL} url
 */
export function paginacion(url) {
  const page = Math.max(1, Math.trunc(Number(url.searchParams.get("page"))) || 1);
  const size = Math.min(100, Math.max(1, Math.trunc(Number(url.searchParams.get("size"))) || 20));
  return new URLSearchParams({ page: String(page), size: String(size) });
}
