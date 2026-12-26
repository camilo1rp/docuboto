// Docuboto — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
// Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
// Contacto: aurigadl@gmail.com
//
// Software libre: este archivo se distribuye bajo la Licencia Pública General
// Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
// conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
// SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.

import { describe, expect, it } from "vitest";
import { motivosDeOmision } from "./firmaLote.js";
import { MENSAJES_FIRMA } from "./apiError.js";

describe("motivosDeOmision", () => {
  it("dice el mensaje, no el código, y no lo repite", () => {
    const texto = motivosDeOmision([
      { detalle: "firma_xades_requerida" },
      { detalle: "firma_xades_requerida" },
    ]);
    expect(texto).toBe(MENSAJES_FIRMA.firma_xades_requerida);
  });

  it.each([["2fa_requerido"], ["totp_requerido"], ["un_codigo_nuevo"]])(
    "%s no llega crudo a la pantalla",
    (detalle) => {
      const texto = motivosDeOmision([{ detalle }]);
      expect(texto).not.toBe("");
      expect(texto).not.toContain(detalle);
    },
  );

  it("sin motivo no inventa ninguno", () => {
    expect(motivosDeOmision([{ detalle: null }, {}])).toBe("");
  });
});
