// Docuboto — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
// Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
// Contacto: aurigadl@gmail.com
//
// Software libre: este archivo se distribuye bajo la Licencia Pública General
// Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
// conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
// SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.

/**
 * (public)/instrumentos — Índice de los instrumentos archivísticos publicados
 * (Ley 1712 de 2014, arts. 9 y 13; Decreto 1080 de 2015, art. 2.8.2.5.8; ADR-055).
 *
 * Sin sesión. Sin `PORTAL_TENANT_SLUG` la página se declara no disponible. Un fallo
 * de la app NO se presenta como «no hay instrumentos»: sería una afirmación falsa
 * sobre la entidad.
 */
import { fetchPublicInstrument } from "$lib/server/publicInstruments.server.js";

/** @param {import('@sveltejs/kit').ServerLoadEvent} event */
export async function load({ fetch }) {
  const r = await fetchPublicInstrument(fetch, "");
  if (r.status === "unavailable") return { disponible: false, indice: null, loadError: null };
  if (r.status === "ok") return { disponible: true, indice: r.data, loadError: null };
  return {
    disponible: true,
    indice: null,
    loadError:
      "Los instrumentos no se pueden consultar en este momento. Intente de nuevo en unos minutos.",
  };
}
