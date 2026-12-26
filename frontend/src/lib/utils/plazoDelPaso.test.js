// Docuboto — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
// Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
// Contacto: aurigadl@gmail.com
//
// Software libre: este archivo se distribuye bajo la Licencia Pública General
// Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
// conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
// SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.

import { describe, it, expect } from "vitest";
import { pistaDelPlazo } from "./plazoDelPaso.js";

describe("pistaDelPlazo", () => {
  it.each([
    ["2027-01-08", "2027-01-08", "Es la fecha en que vence el radicado."],
    ["2027-01-05", "2027-01-08", "El radicado vence el 8 ene 2027."],
    ["2027-01-20", "2027-01-08", "Es posterior al vencimiento del radicado, el 8 ene 2027."],
    ["2027-01-20", null, ""],
    ["", "", ""],
  ])("elegida %s y vence %s", (elegida, vence, texto) => {
    expect(pistaDelPlazo(elegida, vence)).toBe(texto);
  });

  it("borrar la fecha dice qué se pierde", () => {
    expect(pistaDelPlazo("", "2027-01-08")).toMatch(/sin semáforo ni aviso.*vence el 8 ene 2027/);
  });
});
