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
 * pestanas-y-avisos-unicos.test.js — Las pestañas salen de `ui/Tabs.svelte` y los
 * avisos de `ui/Aviso.svelte` (CR-001 UI-64, ADR-057 §10).
 *
 * Había 11 listas de pestañas copiadas, cada una con su teclado (tres sin Inicio ni
 * Fin y dos sin flechas), y unas 65 cajas de aviso con su propio color, borde y aire.
 */
import { describe, it, expect } from "vitest";
import { readFileSync } from "node:fs";
import { execSync } from "node:child_process";

const archivos = execSync("find src -name '*.svelte'", { encoding: "utf8" }).trim().split("\n");
const lee = (/** @type {string} */ f) => readFileSync(f, "utf8").replace(/<!--[\s\S]*?-->/g, "");
const TABS = "src/lib/components/ui/Tabs.svelte";
const AVISO = "src/lib/components/ui/Aviso.svelte";

/**
 * Cajas con color de estado que no son un aviso. Solo baja.
 * - AdvertenciasVerificacion y CuadroClasificacion: listas con su
 *   propio título, no una frase.
 * - ArchivoSellado: el color de una cifra del resumen.
 */
const NO_SON_AVISO = [
  "src/lib/components/features/firmas/AdvertenciasVerificacion.svelte",
  "src/lib/components/features/preservacion/ArchivoSellado.svelte",
  "src/lib/components/features/trd/CuadroClasificacion.svelte",
];

/** Clases de aviso o de error que pintan su propia caja con un fondo de estado. */
function cajas(/** @type {string} */ fuente) {
  const css = fuente.slice(fuente.indexOf("<style"));
  return [
    ...css.matchAll(
      /(?:\.|&__)([\w-]*(?:aviso|alert|warning|notice|error|banner)[\w-]*) \{([^{}]*)/g,
    ),
  ]
    .filter(([, , d]) => /background(-color)?:[^;]*--op-(error|warning|info|success)-bg/.test(d))
    .map((m) => m[1]);
}

describe("pestañas y avisos únicos", () => {
  it("el censo ve el proyecto y los componentes se usan (anti-vacuidad)", () => {
    expect(archivos.length).toBeGreaterThan(100);
    expect(archivos.filter((f) => /<Tabs\b/.test(lee(f))).length).toBeGreaterThanOrEqual(11);
    expect(archivos.filter((f) => /<Aviso\b/.test(lee(f))).length).toBeGreaterThanOrEqual(40);
    expect(cajas("<style>.x__error {\n background: var(--op-error-bg);\n}")).toEqual(["x__error"]);
  });

  it('`role="tablist"` solo vive en Tabs.svelte', () => {
    expect(archivos.filter((f) => f !== TABS && /role="tablist"/.test(lee(f)))).toEqual([]);
  });

  it("ninguna pantalla pinta su propia caja de aviso", () => {
    const culpables = archivos
      .filter((f) => f !== AVISO && !NO_SON_AVISO.includes(f))
      .flatMap((f) => cajas(lee(f)).map((c) => `${f}: ${c}`));
    expect(culpables, "Use <Aviso tipo=…>.").toEqual([]);
  });
});
