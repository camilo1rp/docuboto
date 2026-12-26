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
 * el-control-se-ve.test.js — El borde de un control se distingue de su fondo.
 *
 * WCAG 2.1 AA 1.4.11 pide 3:1 entre el borde de un campo y lo que lo rodea. El
 * borde general del sistema (`--op-border`) da 1,2:1: sirve para separar
 * tarjetas, no para encontrar dónde se escribe en una pantalla con brillo bajo.
 * Por eso los controles tienen su propio token (CR-001 UI-07) y aquí se calcula
 * su razón, en vez de confiar en que el color «se ve bien».
 */
import { describe, it, expect } from "vitest";
import { readFileSync } from "node:fs";

const TOKENS = readFileSync("src/styles/_tokens.scss", "utf8");

/** Color de una variable SCSS de `_tokens.scss`, siguiendo `$a: $b;` hasta el hex. */
function hex(nombre) {
  const m = TOKENS.match(new RegExp(String.raw`^\$${nombre}:\s*(#[0-9a-fA-F]{6}\b|\$[\w-]+)`, "m"));
  if (!m) throw new Error(`No se encontró $${nombre} en _tokens.scss`);
  return m[1].startsWith("$") ? hex(m[1].slice(1)) : m[1];
}

/** Luminancia relativa (WCAG 2.1). */
function luminancia(color) {
  const [r, g, b] = [1, 3, 5].map((i) => {
    const c = parseInt(color.slice(i, i + 2), 16) / 255;
    return c <= 0.03928 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4;
  });
  return 0.2126 * r + 0.7152 * g + 0.0722 * b;
}

function razon(a, b) {
  const [alta, baja] = [luminancia(a), luminancia(b)].sort((x, y) => y - x);
  return (alta + 0.05) / (baja + 0.05);
}

describe("el control se ve", () => {
  it("la fórmula da los valores conocidos", () => {
    expect(razon("#000000", "#ffffff")).toBeCloseTo(21, 5);
    expect(razon("#767676", "#ffffff")).toBeCloseTo(4.54, 2);
  });

  it("el borde de los controles contrasta 3:1 con la superficie y con el lienzo", () => {
    expect(razon(hex("op-control-border"), hex("op-surface"))).toBeGreaterThanOrEqual(3);
    expect(razon(hex("op-control-border"), hex("op-bg"))).toBeGreaterThanOrEqual(3);
  });

  it("el contorno de foco contrasta 3:1 con la superficie", () => {
    expect(razon(hex("op-primary"), hex("op-surface"))).toBeGreaterThanOrEqual(3);
  });

  it.each([
    ["src/lib/components/ui/FormField.svelte", "&__control"],
    ["src/routes/(public)/radicacion/+page.svelte", "&__input"],
    ["src/routes/(public)/consulta/+page.svelte", "&__input"],
    ["src/routes/(public)/login/+page.svelte", ".login-input"],
  ])("%s usa el token en el borde de sus campos", (archivo, selector) => {
    const fuente = readFileSync(archivo, "utf8");
    const regla = fuente.slice(fuente.indexOf(`${selector} {`)).slice(0, 700);
    expect(regla).toMatch(/border: 1px solid var\(--op-control-border\)/);
    expect(regla).toMatch(/outline: 2px solid var\(--op-primary\)/);
  });
});
