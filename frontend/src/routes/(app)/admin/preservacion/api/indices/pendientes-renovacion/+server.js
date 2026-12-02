// Docuboto — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
// Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
// Contacto: aurigadl@gmail.com
//
// Software libre: este archivo se distribuye bajo la Licencia Pública General
// Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
// conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
// SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.

/**
 * /admin/preservacion/api/indices/pendientes-renovacion — Proxy SSR de
 * visibilidad operacional de artefactos protegidos bajo WORM (el acta de
 * transferencia y sus firmas; el índice se sella con el cierre, ADR-050) cuya renovación de retención de Conservación Total
 * está agotada o en riesgo (D-05, E10 debt, AGN 001/2024 art. 4.3.2.6) —
 * `GET /expedientes/indices/pendientes-renovacion` (archive-service).
 *
 * Esta es la visibilidad "protección WORM de artefactos" de esta pantalla:
 * NO existe un endpoint público para disparar `proteger-artefacto`
 * manualmente con un `file_id` arbitrario (ver nota en `+page.svelte`). Lo
 * es de hecho desde AREA-08-16: storage exige `X-Internal-Token` en
 * `/proteger-indice` y `/proteger-artefacto`, y el gateway no las
 * enruta. La protección WORM la dispara archive-service (síncrona al cerrar,
 * con la identidad firmada del usuario, o por RECONCILIACIÓN con
 * `SYSTEM_RECONCILER_ID`), y esta lista es el único punto de visibilidad
 * externo sobre su estado.
 */

import { json } from "@sveltejs/kit";
import { API_V1 } from "$lib/utils/config.server.js";

export async function GET({ locals, url }) {
  const token = locals.accessToken ?? "";
  if (!token) {
    return json({ error: "unauthenticated", detail: "Sesión no válida." }, { status: 401 });
  }
  const tenant = locals.user?.tenant_slug ?? "";
  const userId = locals.user?.sub ?? "";

  const page = Math.max(1, Number(url.searchParams.get("page")) || 1);
  const sizeRaw = Number(url.searchParams.get("size")) || 20;
  const size = Math.min(100, Math.max(1, sizeRaw));

  /** @type {Record<string, string>} */
  const headers = {
    Authorization: `Bearer ${token}`,
    "X-Tenant-Slug": tenant,
  };
  if (userId) headers["X-User-Id"] = userId;

  try {
    const res = await fetch(
      `${API_V1}/expedientes/indices/pendientes-renovacion?page=${page}&size=${size}`,
      { headers },
    );
    const data = await res.json().catch(() => ({}));
    const totalCount = res.headers.get("X-Total-Count");
    return json(data, {
      status: res.status,
      headers: totalCount ? { "X-Total-Count": totalCount } : undefined,
    });
  } catch {
    return json(
      {
        error: "connection_error",
        detail: "No se pudo obtener los artefactos WORM pendientes de renovación.",
      },
      { status: 503 },
    );
  }
}
