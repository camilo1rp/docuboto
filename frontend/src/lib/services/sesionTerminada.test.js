// Docuboto — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
// Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
// Contacto: aurigadl@gmail.com
//
// Software libre: este archivo se distribuye bajo la Licencia Pública General
// Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
// conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
// SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.

import { beforeEach, describe, expect, it, vi } from "vitest";

vi.mock("$app/env", () => ({ dev: false }));

const { clearSessionCookies } = await import("./auth.server.js");
const { huboSesion, marcarSesion } = await import("./sesionTerminada.js");

/** @type {Map<string, { valor: string, opciones: any }>} */
let tarro;
/** @type {any} */
const cookies = {
  get: (k) => tarro.get(k)?.valor,
  set: (k, valor, opciones) => tarro.set(k, { valor, opciones }),
  delete: (k) => tarro.delete(k),
};
beforeEach(() => {
  tarro = new Map();
});

describe("la marca de que hubo sesión", () => {
  it("no lleva datos ni la lee el navegador, y dura más que la sesión", () => {
    marcarSesion(cookies);
    const [{ valor, opciones }] = tarro.values();
    expect(valor).toBe("1");
    expect(opciones).toMatchObject({ httpOnly: true, secure: true, sameSite: "lax" });
    expect(opciones.maxAge).toBeGreaterThan(12 * 60 * 60);
  });

  it("cerrar sesión la quita; que venza la conserva", () => {
    marcarSesion(cookies);
    clearSessionCookies(cookies, { vencida: true });
    expect(huboSesion(cookies)).toBe(true);
    clearSessionCookies(cookies);
    expect(huboSesion(cookies)).toBe(false);
  });
});
