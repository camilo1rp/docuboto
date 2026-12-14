// Docuboto — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
// Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
// Contacto: aurigadl@gmail.com
//
// Software libre: este archivo se distribuye bajo la Licencia Pública General
// Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
// conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
// SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.

// @vitest-environment node

import { describe, it, expect } from "vitest";
import { circuitRequestBody } from "./circuitRequest.js";

describe("circuitRequestBody", () => {
  it("manda firmantes y roles PARALELOS, en el orden de los turnos", () => {
    const cuerpo = circuitRequestBody("b1", "Oficio", [
      { firmante_id: "u1", rol: "visto_bueno" },
      { firmante_id: "u2", rol: "visto_bueno" },
      { firmante_id: "u3", rol: "firma" },
    ]);
    expect(cuerpo).toEqual({
      objeto_tipo: "borrador",
      objeto_id: "b1",
      titulo: "Oficio",
      firmantes: ["u1", "u2", "u3"],
      roles: ["visto_bueno", "visto_bueno", "firma"],
    });
  });

  it("no lleva huella: la resuelve el servidor", () => {
    const cuerpo = circuitRequestBody("b1", "", [{ firmante_id: "u1", rol: "firma" }]);
    expect(cuerpo).not.toHaveProperty("payload_sha256");
    expect(cuerpo.titulo).toBeNull();
  });
});
