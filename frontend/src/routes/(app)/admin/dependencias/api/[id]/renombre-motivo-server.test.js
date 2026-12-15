// Docuboto — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
// Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
// Contacto: aurigadl@gmail.com
//
// Software libre: este archivo se distribuye bajo la Licencia Pública General
// Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
// conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
// SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.

/**
 * Ronda de corrección B5 (ADR-032): renombrar una dependencia exige un motivo,
 * que el proxy recorta antes de reenviar. Venía en la batería de los proxies de
 * la bandeja; se queda junto al proxy que prueba.
 */
import { describe, it, expect, afterEach, vi } from "vitest";
import { PATCH as depPatch } from "./+server.js";

const LOCALS = { accessToken: "t", user: { tenant_slug: "icetex", sub: "u1" } };
const UUID = "11111111-1111-1111-1111-111111111111";
const req = (body) => ({ json: async () => body });

afterEach(() => vi.restoreAllMocks());

describe("renombre con motivo", () => {
  const call = (body) => depPatch({ locals: LOCALS, params: { id: UUID }, request: req(body) });
  it("reenvía el motivo recortado", async () => {
    let sent;
    globalThis.fetch = vi.fn(async (_u, init) => {
      sent = JSON.parse(init.body);
      return new Response("{}", { status: 200 });
    });
    await call({ nombre: "Nueva", motivo: "  Acuerdo 12 de 2026 de reestructuración " });
    expect(sent.motivo).toBe("Acuerdo 12 de 2026 de reestructuración");
  });
  it("rechaza un motivo demasiado corto sin llamar al gateway", async () => {
    globalThis.fetch = vi.fn();
    const res = await call({ nombre: "Nueva", motivo: "corto" });
    expect(res.status).toBe(400);
    expect(globalThis.fetch).not.toHaveBeenCalled();
  });
});
