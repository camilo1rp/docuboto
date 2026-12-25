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
 * semaforo-unico.test.js — el semáforo tiene una sola fuente (ADR-057 §4 y §10).
 *
 * Hubo tres: el mapa del Tablero, unas clases que nadie usaba y la cuenta del panel, y
 * daban colores distintos para el mismo radicado.
 */
import { describe, it, expect } from "vitest";
import { readFileSync } from "node:fs";
import { execSync } from "node:child_process";

const FUENTE = "src/lib/utils/semaforo.js";
const CHIP = "src/lib/components/ui/SemaforoChip.svelte";

const archivos = execSync(
  "find src \\( -name '*.svelte' -o -name '*.js' -o -name '*.scss' \\) -not -name '*.test.js'",
  { encoding: "utf8" },
)
  .trim()
  .split("\n");

/** Dos colores o más como claves de objeto: un mapa de semáforo. @param {string} fuente */
function esMapaDeSemaforo(fuente) {
  const claves = fuente.matchAll(
    /[{,\n]\s*["']?(verde|amarillo|naranja|rojo|green|yellow|orange|red)["']?\s*:/g,
  );
  return new Set([...claves].map((m) => m[1])).size >= 2;
}

describe("un solo semáforo", () => {
  it("reconoce un mapa (anti-vacuidad)", () => {
    expect(archivos.length).toBeGreaterThan(300);
    expect(esMapaDeSemaforo(readFileSync(FUENTE, "utf8"))).toBe(true);
    expect(esMapaDeSemaforo('const C = { verde: "success", rojo: "error" };')).toBe(true);
    expect(esMapaDeSemaforo('const S = { vigente: "Vigente", vencido: "Vencido" };')).toBe(false);
  });

  it("ningún otro archivo declara un mapa de colores de semáforo", () => {
    const culpables = archivos.filter(
      (f) => f !== FUENTE && esMapaDeSemaforo(readFileSync(f, "utf8")),
    );
    expect(culpables).toEqual([]);
  });

  it("solo SemaforoChip pinta sus clases", () => {
    const culpables = archivos.filter(
      (f) => f !== CHIP && /\bsemaforo--?(\w+|\{)/.test(readFileSync(f, "utf8")),
    );
    expect(culpables).toEqual([]);
  });
});
