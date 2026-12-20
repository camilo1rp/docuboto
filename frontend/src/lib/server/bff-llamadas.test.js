// Docuboto — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
// Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
// Contacto: aurigadl@gmail.com
//
// Software libre: este archivo se distribuye bajo la Licencia Pública General
// Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
// conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
// SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.

/**
 * bff-llamadas.test.js — Toda llamada del frontend a `/api/v1/…` está en la lista
 * blanca (ADR-056 §2).
 *
 * Es el error que de verdad se comete: una pantalla que llama a una ruta que el API
 * no tiene (o que cambió de nombre) solo se descubría en producción como un 404.
 * Aquí se descubre en CI: se recorre `src/`, se toma cada literal que empieza por
 * `/api/v1/`, se cambia cada `${…}` por un segmento y se exige que alguna ruta de
 * la tabla la acepte. Un literal que no se pueda leer así (una ruta armada a
 * trozos) también falla: escríbelo entero para que este guardián pueda verlo.
 */
import { describe, it, expect } from "vitest";
import { readdirSync, readFileSync, statSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

import { resolverRuta } from "./bff.server.js";

const SRC = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "../..");
const METODOS = ["GET", "POST", "PUT", "PATCH", "DELETE"];
const LITERAL = /(["'`])(\/api\/v1\/[^"'`\s]*)\1/g;

/** Los comentarios citan rutas en prosa (`{grupo}`, prefijos): no son llamadas. */
/** @param {string} fuente */
function sinComentarios(fuente) {
  return fuente
    .replace(/\/\*[\s\S]*?\*\//g, "")
    .replace(/<!--[\s\S]*?-->/g, "")
    .replace(/(^|\s)\/\/.*$/gm, "$1");
}

/** @param {string} dir @returns {string[]} */
function archivos(dir) {
  return readdirSync(dir).flatMap((nombre) => {
    const ruta = path.join(dir, nombre);
    if (statSync(ruta).isDirectory()) return archivos(ruta);
    if (!/\.(svelte|js)$/.test(nombre) || /\.test\.js$/.test(nombre)) return [];
    if (nombre === "rutasBff.generated.js" || nombre === "bff.server.js") return [];
    return [ruta];
  });
}

/** @param {string} literal @returns {string} */
function aRuta(literal) {
  return literal
    .replace(/\$\{[^}]*\}/g, "x1")
    .split("?")[0]
    .split("#")[0];
}

describe("llamadas del frontend al BFF", () => {
  const llamadas = archivos(SRC).flatMap((archivo) =>
    [...sinComentarios(readFileSync(archivo, "utf8")).matchAll(LITERAL)].map((m) => ({
      donde: path.relative(SRC, archivo),
      literal: m[2],
    })),
  );

  it("hay llamadas que revisar (control positivo)", () => {
    expect(llamadas.length).toBeGreaterThan(0);
  });

  it("cada `/api/v1/…` del frontend está en la lista blanca", () => {
    const fuera = llamadas
      .filter(({ literal }) => !METODOS.some((m) => resolverRuta(m, aRuta(literal))))
      .map(({ donde, literal }) => `${donde}: ${literal}`);
    expect(fuera).toEqual([]);
  });
});
