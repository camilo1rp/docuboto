// Docuboto — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
// Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
// Contacto: aurigadl@gmail.com
//
// Software libre: este archivo se distribuye bajo la Licencia Pública General
// Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
// conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
// SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.

/** seals-server.test.js — Proxy de los sellos del expediente (ADR-050). */
import { describe, it, expect, afterEach, vi } from "vitest";
import { GET } from "./+server.js";

const LOCALS = { accessToken: "tok", user: { tenant_slug: "icetex", sub: "u-1" } };
const ID = "11111111-1111-4111-8111-111111111111";
afterEach(() => vi.restoreAllMocks());

describe("GET /expedientes/[id]/api/seals", () => {
  it("id inválido: 400 sin llamar al backend", async () => {
    globalThis.fetch = vi.fn();
    expect((await GET({ locals: LOCALS, params: { id: "../x" } })).status).toBe(400);
    expect(globalThis.fetch).not.toHaveBeenCalled();
  });

  it("reenvía a /expedientes/{id}/seals y propaga el 404 neutro", async () => {
    let url;
    globalThis.fetch = vi.fn(async (input) => {
      url = String(input);
      return new Response('{"detail":{"error":"expediente_not_found"}}', { status: 404 });
    });
    const res = await GET({ locals: LOCALS, params: { id: ID } });
    expect(res.status).toBe(404);
    expect(url).toMatch(new RegExp(`/expedientes/${ID}/seals$`));
  });
});
