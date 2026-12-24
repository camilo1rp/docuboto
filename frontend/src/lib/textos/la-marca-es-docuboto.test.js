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
 * la-marca-es-docuboto.test.js — «Orpyca» no se ve en ninguna pantalla (ADR-057 §8).
 *
 * Se queda donde la licencia lo exige: los avisos de autoría de las cabeceras, que son
 * comentarios. Aquí se mira lo demás: marcado, mensajes, direcciones de imágenes.
 */
import { describe, it, expect } from "vitest";
import { existsSync, readFileSync } from "node:fs";
import { execSync } from "node:child_process";

const archivos = execSync(
  "find src \\( -name '*.svelte' -o -name '*.html' -o -name '*.js' \\) -not -name '*.test.js'",
  { encoding: "utf8" },
)
  .trim()
  .split("\n");

const sinComentarios = (/** @type {string} */ s) =>
  s
    .replace(/<!--[\s\S]*?-->/g, "")
    .replace(/\/\*[\s\S]*?\*\//g, "")
    .replace(/^\s*\/\/.*$/gm, "");

describe("la marca es Docuboto", () => {
  it("el censo ve el proyecto y la autoría sigue en las cabeceras (anti-vacuidad)", () => {
    expect(archivos.length).toBeGreaterThan(300);
    const conAutoria = archivos.filter((f) =>
      readFileSync(f, "utf8").includes("Desarrollo original de Orpyca"),
    );
    expect(conAutoria.length).toBeGreaterThan(200);
  });

  it("ningún texto, imagen ni mensaje dice Orpyca", () => {
    const culpables = archivos.flatMap((f) =>
      sinComentarios(readFileSync(f, "utf8"))
        .split("\n")
        .filter((l) => /orpyca/i.test(l))
        .map((l) => `${f}: ${l.trim().slice(0, 100)}`),
    );
    expect(culpables).toEqual([]);
  });

  it("toda imagen de marca que se pide existe", () => {
    const pedidas = new Set(
      archivos.flatMap((f) => readFileSync(f, "utf8").match(/\/brand\/[\w.-]+/g) ?? []),
    );
    expect(pedidas.size).toBeGreaterThanOrEqual(3);
    for (const p of pedidas) expect(existsSync(`static${p}`), p).toBe(true);
  });
});
