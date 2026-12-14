// Docuboto — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
// Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
// Contacto: aurigadl@gmail.com
//
// Software libre: este archivo se distribuye bajo la Licencia Pública General
// Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
// conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
// SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.

import { afterEach, describe, expect, it, vi } from "vitest";

import { obtenerExpediente } from "./expedienteReferencia.js";

const UUID = "7ce8f33d-0dd9-4ecc-9785-423f731032a8";
const originalFetch = globalThis.fetch;

/** @param {number} status @param {any} body */
function responder(status, body) {
  globalThis.fetch = vi.fn(async () => new Response(JSON.stringify(body), { status }));
  return /** @type {any} */ (globalThis.fetch);
}

afterEach(() => {
  globalThis.fetch = originalFetch;
});

describe("obtenerExpediente", () => {
  it("lee la ficha por el BFF y devuelve null si no se puede leer", async () => {
    const f = responder(200, { id: UUID, code: "EXP-2026-0020" });
    expect(await obtenerExpediente(UUID)).toEqual({ id: UUID, code: "EXP-2026-0020" });
    expect(f.mock.calls[0][0]).toBe(`/api/v1/expedientes/${UUID}`);
    responder(404, { detail: { error: "not_found" } });
    expect(await obtenerExpediente(UUID)).toBeNull();
  });
});
