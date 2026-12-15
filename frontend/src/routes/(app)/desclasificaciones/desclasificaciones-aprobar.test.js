// Docuboto — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
// Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
// Contacto: aurigadl@gmail.com
//
// Software libre: este archivo se distribuye bajo la Licencia Pública General
// Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
// conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
// SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.

/**
 * Aprobar una desclasificación es irreversible: el backend responde 422 si el
 * cuerpo no trae `confirmado: true` (antes lo exigía solo el proxy del
 * frontend). La pantalla lo manda tras su confirmación escalonada.
 */
// `process.getBuiltinModule`: ver la nota de anulaciones-page.test.js.
const { readFileSync } = process.getBuiltinModule("fs");

import { describe, it, expect } from "vitest";

const pagina = readFileSync("src/routes/(app)/desclasificaciones/+page.svelte", "utf-8");

describe("/desclasificaciones — aprobar", () => {
  it("manda confirmado: true en el cuerpo JSON", () => {
    const llamada = pagina.slice(pagina.indexOf("/aprobar`"));
    const cierre = llamada.indexOf("});");
    const opciones = llamada.slice(0, cierre);
    expect(opciones).toContain('"Content-Type": "application/json"');
    expect(opciones).toContain("JSON.stringify({ confirmado: true })");
  });
});
