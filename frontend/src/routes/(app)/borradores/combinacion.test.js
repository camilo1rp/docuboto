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
 * combinacion.test.js — combinación de campos de plantilla (E23, Inc.1).
 *
 * El punto que hacía inútil todo el incremento: que la pantalla PIDA el cuerpo
 * combinado en vez de precargar la plantilla cruda desde el navegador. Que ese
 * cuerpo llegue saneado lo prueba la app (`test_cuerpo_rico_saneado.py`), y que
 * la previsualización mande `X-Faltantes`, `test_borradores.py`.
 */
import { describe, it, expect } from "vitest";
import { readFileSync } from "node:fs";

const PAGINA = readFileSync("src/routes/(app)/borradores/+page.svelte", "utf-8");

describe("la pantalla de borradores no combina en el navegador", () => {
  it("pide el cuerpo combinado al servidor al elegir plantilla", () => {
    // Este es EL test del incremento. Mientras la página sembrara el editor con
    // `found.cuerpo_html` y enviara ese texto al crear, el `cuerpo` llegaba
    // lleno al backend y la rama que combina no se ejecutaba nunca: el
    // `*NOM_R*` acababa impreso en el oficio del ciudadano.
    expect(PAGINA).toMatch(/fetch\(`\/api\/v1\/plantillas\/\$\{fPlantillaId\}\/combinar`/);
  });

  it("enseña los campos que quedaron sin resolver", () => {
    // Un campo vacío en silencio es peor que un marcador crudo: nadie lo ve
    // hasta que el documento ya salió.
    expect(PAGINA).toContain("combinacionFaltantes");
    expect(PAGINA).toMatch(/combinacionFaltantes\.length > 0/);
  });

  it("avisa cuando la combinación falla en vez de fingir que resolvió", () => {
    expect(PAGINA).toContain("combinacionError");
    expect(PAGINA).toContain("SIN resolver");
  });
});

describe("previsualización del documento (E23, RF-PRO-05)", () => {
  it("la pantalla ofrece ver el documento antes de gastar el número", () => {
    expect(PAGINA).toContain("/previsualizar");
    expect(PAGINA).toContain("Previsualizar documento");
  });

  it("enseña los campos que el documento saca vacíos", () => {
    // Sin esta lista la persona ve un hueco sin saber que es un hueco, y el
    // oficio sale así al ciudadano.
    expect(PAGINA).toContain("X-Faltantes");
    expect(PAGINA).toContain("previsualizacionFaltantes");
  });
});
