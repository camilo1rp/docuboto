// Docuboto — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
// Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
// Contacto: aurigadl@gmail.com
//
// Software libre: este archivo se distribuye bajo la Licencia Pública General
// Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
// conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
// SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.

import { describe, expect, it } from "vitest";
import { titularDelJefe } from "./titularDelJefe.js";

const d = (total, porVencer, error = null) => ({
  dependencia: { nombre: "Oficina Jurídica" },
  vencidos: { total, error },
  porVencer,
});

describe("titularDelJefe", () => {
  it.each([
    [d(3, 5), "Tiene 3 vencidos y 5 por vencer en Oficina Jurídica."],
    [d(1, 0), "Tiene 1 vencido y 0 por vencer en Oficina Jurídica."],
    [d(0, 2), "Tiene 2 por vencer en Oficina Jurídica."],
    [d(0, 0), "Nada vencido ni por vencer en Oficina Jurídica."],
    [d(2, null), "Tiene 2 vencidos en Oficina Jurídica."],
  ])("%o", (datos, texto) => {
    expect(titularDelJefe(datos)).toBe(texto);
  });

  it("calla lo que no sabe: un fallo no es «nada vencido»", () => {
    expect(titularDelJefe(d(0, 0, "falló"))).toBe("");
    expect(titularDelJefe(d(0, null))).toBe("");
    expect(titularDelJefe({ ...d(0, 0), dependencia: null })).toBe("");
    expect(titularDelJefe(null)).toBe("");
  });
});
