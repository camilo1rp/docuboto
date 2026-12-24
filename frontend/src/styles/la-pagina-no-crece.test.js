// Docuboto — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
// Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
// Contacto: aurigadl@gmail.com
//
// Software libre: este archivo se distribuye bajo la Licencia Pública General
// Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
// conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
// SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.

/**
 * la-pagina-no-crece.test.js — una pantalla partida no vuelve a engordar
 * (CR-001 UI-20, UI-41).
 *
 * Radicar llegó a 2.553 líneas en un solo `+page.svelte`: estado, lectura del
 * documento, cinco pasos, la confirmación, la pantalla de éxito y 690 líneas de
 * estilos. Cualquier cambio obligaba a leerlo entero, y no se podía probar una
 * parte sin montar las demás. PR-20 la partió en bloques
 * (`$lib/components/features/radicar/`) y un store del formulario.
 *
 * Este guardián fija dos cosas:
 *
 * - **Ningún archivo de una pantalla partida pasa de 1.500 líneas** (la
 *   métrica de UI-20), ni la página ni sus bloques.
 * - **Cada página partida tiene su tope**, el tamaño con el que quedó. Es una
 *   lista que solo baja: si una página necesita crecer, lo que crece va a un
 *   bloque, no al tope.
 *
 * PR-31 hizo lo mismo con Bandeja, que iba por 3.487 líneas: lista, detalle, barra
 * de acciones y un archivo por modal (`$lib/components/features/bandeja/`).
 */
import { describe, it, expect } from "vitest";
import { readFileSync, readdirSync } from "node:fs";
import { dirname, join, relative, resolve } from "node:path";
import { fileURLToPath } from "node:url";

const SRC = resolve(dirname(fileURLToPath(import.meta.url)), "..");
const MAXIMO = 1500;

/** Página partida → su tope de líneas. Solo baja. */
const TOPES = new Map([
  ["routes/(app)/radicar/+page.svelte", 1307],
  ["routes/(app)/bandeja/+page.svelte", 1229],
]);

/** Carpetas de cada pantalla partida: la ruta y sus bloques. */
const CARPETAS = [
  "routes/(app)/radicar",
  "lib/components/features/radicar",
  "routes/(app)/bandeja",
  "lib/components/features/bandeja",
];

/** @param {string} ruta */
const lineas = (ruta) => readFileSync(join(SRC, ruta), "utf8").split("\n").length - 1;

/** @param {string} dir @returns {string[]} */
function archivos(dir) {
  return readdirSync(join(SRC, dir), { withFileTypes: true }).flatMap((e) => {
    const ruta = join(dir, e.name);
    if (e.isDirectory()) return archivos(ruta);
    return /\.(svelte|js)$/.test(e.name) ? [ruta] : [];
  });
}

describe("la-pagina-no-crece", () => {
  it.each([...TOPES])("%s no pasa de su tope (%i líneas)", (ruta, tope) => {
    expect(lineas(ruta), `${ruta}: lo nuevo va a un bloque, no a la página`).toBeLessThanOrEqual(
      tope,
    );
  });

  it("ningún archivo de una pantalla partida pasa de 1.500 líneas", () => {
    const largos = CARPETAS.flatMap(archivos)
      .map((ruta) => [relative(".", ruta), lineas(ruta)])
      .filter(([, n]) => Number(n) > MAXIMO);
    expect(largos).toEqual([]);
  });

  it("cada tope está por debajo del máximo, o no sirve de nada", () => {
    for (const [ruta, tope] of TOPES) expect(tope, ruta).toBeLessThanOrEqual(MAXIMO);
  });
});
