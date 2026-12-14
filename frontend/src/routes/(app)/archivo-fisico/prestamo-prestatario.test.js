// Docuboto — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
// Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
// Contacto: aurigadl@gmail.com
//
// Software libre: este archivo se distribuye bajo la Licencia Pública General
// Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
// conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
// SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.

/**
 * C-5 / C11: el prestatario del préstamo es una unión discriminada
 * (interno por `auth_users.id` | externo con documento) y el cliente NUNCA
 * decide quién entrega (`prestado_por`).
 *
 * Mutaciones que deben ponerlo en rojo:
 *  - reenviar `prestado_por` o `prestado_a` del cuerpo al backend;
 *  - aceptar un externo sin tipo/número de documento;
 *  - aceptar un `user_id` que no es UUID (p. ej. un username);
 *  - copiar campos desconocidos del cuerpo (mass-assignment).
 */

import { describe, it, expect } from "vitest";
import { construirPayloadPrestamo, prestatarioEtiqueta } from "$lib/utils/prestamo.js";

const UID = "7ce8f33d-0dd9-4ecc-9785-423f731032a8";
const FECHA = "2099-01-31";

describe("construirPayloadPrestamo", () => {
  it("interno: solo tipo y user_id (control positivo)", () => {
    const r = construirPayloadPrestamo({ tipo: "interno", user_id: UID, extra: "x" }, FECHA);
    expect(r).toEqual({
      ok: { prestatario: { tipo: "interno", user_id: UID }, fecha_devolucion_esperada: FECHA },
    });
  });

  it("interno con algo que no es UUID se rechaza", () => {
    expect("error" in construirPayloadPrestamo({ tipo: "interno", user_id: "jperez" }, FECHA)).toBe(
      true,
    );
  });

  it("externo exige nombre y documento; los opcionales vacíos no viajan", () => {
    const r = construirPayloadPrestamo(
      {
        tipo: "externo",
        nombre: "Ana Ruiz",
        documento_tipo: "CC",
        documento_numero: " 123 ",
        entidad: "",
        correo: "a@b.co",
      },
      FECHA,
      "  caja 4 ",
    );
    expect(r).toEqual({
      ok: {
        prestatario: {
          tipo: "externo",
          nombre: "Ana Ruiz",
          documento_tipo: "CC",
          documento_numero: "123",
          correo: "a@b.co",
        },
        fecha_devolucion_esperada: FECHA,
        observaciones: "caja 4",
      },
    });
  });

  it.each([
    [{ tipo: "externo", nombre: "Ana", documento_tipo: "CC", documento_numero: "1" }],
    [{ tipo: "externo", nombre: "Ana Ruiz", documento_tipo: "XX", documento_numero: "1" }],
    [{ tipo: "externo", nombre: "Ana Ruiz", documento_tipo: "CC", documento_numero: " " }],
    [{ tipo: "otro" }],
    [null],
  ])("rechaza formas inválidas %#", (p) => {
    expect("error" in construirPayloadPrestamo(p, FECHA)).toBe(true);
  });
});

describe("prestatarioEtiqueta", () => {
  it("nombre + tipo", () => {
    expect(
      prestatarioEtiqueta({ prestatario_nombre: "Ana Ruiz", prestatario_tipo: "externo" }),
    ).toBe("Ana Ruiz (externo)");
  });
});
