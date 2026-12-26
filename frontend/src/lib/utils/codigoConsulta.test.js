// Docuboto — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
// Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
// Contacto: aurigadl@gmail.com
//
// Software libre: este archivo se distribuye bajo la Licencia Pública General
// Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
// conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
// SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.

import { describe, expect, it } from "vitest";
import { codigoDelEnlace, enlaceConsulta } from "./codigoConsulta.js";

const CODIGO = "bde8e66dbee949b887f904033bb1fc4c";

describe("el código en la dirección de la consulta", () => {
  it("va tras `#`: no viaja al servidor", () => {
    const url = new URL(enlaceConsulta(CODIGO), "https://alcaldia.example");
    expect(url.pathname + url.search).toBe("/consulta");
    expect(codigoDelEnlace(url.hash)).toBe(CODIGO);
  });

  it.each([[""], ["#"], ["#contenido"], ["#codigo=corto"], [`#codigo=${CODIGO}/../x`]])(
    "«%s» no es un código",
    (hash) => expect(codigoDelEnlace(hash)).toBe(""),
  );
});
