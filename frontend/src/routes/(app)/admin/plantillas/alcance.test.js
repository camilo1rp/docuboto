// Docuboto — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
// Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
// Contacto: aurigadl@gmail.com
//
// Software libre: este archivo se distribuye bajo la Licencia Pública General
// Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
// conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
// SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.
// @vitest-environment node

/**
 * Alcance de plantillas por dependencia (E23 Inc.5, T-14/T-15, RF-PRO-06).
 */
import { describe, it, expect } from "vitest";
import { readFileSync } from "node:fs";

// Que «global manda» (poner global borra la asignación) lo prueba la app:
// `test_poner_global_borra_las_dependencias` en `test_borradores.py`. Lo hacía
// también el proxy de esta pantalla, que ya no existe (ADR-056).

const LOAD = readFileSync("src/routes/(app)/admin/plantillas/+page.server.js", "utf-8");
const PAGINA = readFileSync("src/routes/(app)/admin/plantillas/+page.svelte", "utf-8");

describe("la pantalla de administración", () => {
  it("pide TODAS las plantillas, no solo las de su dependencia", () => {
    // Es el defecto que este test existe para impedir: sin `?todas=true` el
    // listado se recorta por la dependencia del llamante, y la pantalla cuyo
    // trabajo es gestionar las plantillas de TODA la entidad dejaría fuera
    // precisamente las que hay que asignar.
    const linea = LOAD.slice(LOAD.indexOf("API_V1}/plantillas"), LOAD.indexOf("headers }"));
    expect(linea).not.toBe("");
    expect(linea).toContain("todas=true");
  });

  it("carga el organigrama para poder asignar", () => {
    expect(LOAD).toContain("/dependencias?activo=true");
  });

  it("degrada sin organigrama en vez de quedarse inservible", () => {
    // Un fallo del catálogo impide restringir, no crear ni editar.
    expect(LOAD).toContain("dependencias = []");
    expect(PAGINA).toContain("No se pudo cargar el organigrama");
  });

  it("nombra el estado «ninguna dependencia» en vez de enseñar un cero", () => {
    // «0 dependencias» se leería como un dato que falta, y es un estado
    // deliberado.
    expect(PAGINA).toContain("Ninguna (retirada de circulación)");
  });

  it("guarda el alcance en la app, por el proxy único", () => {
    expect(PAGINA).toContain(
      "`/api/v1/plantillas/${encodeURIComponent(editandoAlcance.id)}/alcance`",
    );
  });

  it("avisa antes de dejar una plantilla sin dependencias", () => {
    expect(PAGINA).toContain("deja de ofrecerse a");
  });
});
