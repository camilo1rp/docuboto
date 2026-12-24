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
 * los-tokens-se-derivan.test.js — una sola fuente de color, letra y medida
 * (CR-001 UI-60 y UI-65, ADR-057 §2 y §10).
 *
 * `--db-*` lleva los valores; `--op-*`, el nombre que usan las pantallas, solo
 * apunta. Un `--op-*` con valor propio se queda atrás cuando cambia la paleta, y
 * nadie lo nota hasta que una pantalla se ve de otro color.
 *
 * Se mira el CSS COMPILADO y no el fuente: es lo que recibe el navegador.
 */
import { describe, it, expect } from "vitest";
import { execSync } from "node:child_process";
import { readFileSync } from "node:fs";
import { compile, compileString } from "sass";

const CSS = compile("src/styles/_tokens.scss").css;
const RAIZ = CSS.slice(0, CSS.indexOf("@media"));
/** @type {Map<string, string>} */
const TOKENS = new Map(
  [...RAIZ.matchAll(/(--(?:db|op)-[\w-]+):\s*([^;]+);/g)].map((m) => [m[1], m[2].trim()]),
);
const de = (/** @type {string} */ capa) => [...TOKENS].filter(([n]) => n.startsWith(capa));

/**
 * `--op-*` con valor propio, y por qué. Solo baja.
 * `--op-scrim`: `el-velo-sale-del-token.test.js` fija su color y cómo se escribe.
 */
const SIN_ALIAS = ["--op-scrim"];

/** Luminancia relativa y razón de contraste (WCAG 2.1). @param {string} color */
function luminancia(color) {
  const n = color.length === 4 ? color.replace(/[^#]/g, "$&$&") : color;
  const [r, g, b] = [1, 3, 5].map((i) => {
    const c = parseInt(n.slice(i, i + 2), 16) / 255;
    return c <= 0.03928 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4;
  });
  return 0.2126 * r + 0.7152 * g + 0.0722 * b;
}
const razon = (/** @type {string} */ a, /** @type {string} */ b) => {
  const [alta, baja] = [luminancia(a), luminancia(b)].sort((x, y) => y - x);
  return (alta + 0.05) / (baja + 0.05);
};

describe("los tokens se derivan de una sola fuente", () => {
  it("se leyeron los tokens (anti-vacuidad)", () => {
    expect(de("--op-").length).toBeGreaterThanOrEqual(84);
    expect(de("--db-").length).toBeGreaterThan(80);
  });

  it("todo `--op-*` es un alias de un `--db-*`", () => {
    const propios = de("--op-")
      .filter(([, v]) => v.replace(/var\(--db-[\w-]+\)/g, "").trim() !== "")
      .map(([n]) => n);
    expect(propios).toEqual(SIN_ALIAS);
  });

  it("todo `var(--db-*)` apunta a un token que existe", () => {
    const fuentes = execSync(String.raw`find src \( -name '*.svelte' -o -name '*.scss' \)`, {
      encoding: "utf8",
    })
      .trim()
      .split("\n");
    expect(fuentes.length).toBeGreaterThan(80);
    const rotos = fuentes.flatMap((f) =>
      [...readFileSync(f, "utf8").matchAll(/var\(\s*(--db-[\w-]+)/g)]
        .filter((m) => !TOKENS.has(m[1]))
        .map((m) => `${f}: ${m[1]}`),
    );
    expect(rotos).toEqual([]);
  });

  it("Bulma no copia colores: los toma de los tokens", () => {
    const bulma = readFileSync("src/styles/custom-bulma.scss", "utf8");
    expect(bulma).toContain('@use "tokens" as *;');
    expect(bulma.match(/^\$[\w-]+:\s*#[0-9a-f]{3,8}/gim)).toBeNull();
  });

  it("el color de la barra del navegador es el de la marca", () => {
    const html = readFileSync("src/app.html", "utf8");
    expect(html).toContain(`name="theme-color" content="${TOKENS.get("--db-brand-ink")}"`);
  });
});

describe("el texto se lee", () => {
  const css = compileString(
    `@use "src/styles/tokens" as t;
     @each $p in t.$pares-de-texto { par { color: nth($p, 1); background: nth($p, 2); } }`,
    { loadPaths: ["."], silenceDeprecations: ["global-builtin"] },
  ).css;
  const pares = [...css.matchAll(/par \{\s*color: ([^;]+);\s*background: ([^;]+);/g)].map(
    (m) => /** @type {[string, string]} */ ([m[1], m[2]]),
  );

  it("se leyeron los pares, y cubren cada estado (anti-vacuidad)", () => {
    expect(pares.length).toBeGreaterThan(25);
    for (const n of ["ok", "warn", "danger", "info", "ai"]) {
      const texto = TOKENS.get(`--db-${n}-ink`) ?? TOKENS.get(`--db-${n}`);
      expect(pares, n).toContainEqual([texto, TOKENS.get(`--db-${n}-soft`)]);
    }
  });

  it.each(pares)("%s sobre %s mide al menos 4,5:1", (texto, fondo) => {
    expect(razon(texto, fondo)).toBeGreaterThanOrEqual(4.5);
  });
});

describe("ninguna letra baja de 12 px", () => {
  it("en los tokens de tamaño", () => {
    const letra = de("--db-text-");
    expect(letra.length).toBeGreaterThan(8);
    for (const [n, v] of letra) {
      expect(v, n).toMatch(/^[\d.]+px$/);
      expect(parseFloat(v), n).toBeGreaterThanOrEqual(12);
    }
  });
});
