// Docuboto — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
// Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
// Contacto: aurigadl@gmail.com
//
// Software libre: este archivo se distribuye bajo la Licencia Pública General
// Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
// conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
// SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.

/**
 * Ronda de corrección B5 (ADR-032): la carga masiva habla de dependencias por
 * CÓDIGO. Venía en la batería de los proxies de la bandeja; se queda junto al
 * proxy que prueba.
 */
import { describe, it, expect, afterEach, vi } from "vitest";
import { POST as lotePost } from "./+server.js";

const LOCALS = { accessToken: "t", user: { tenant_slug: "icetex", sub: "u1" } };
const req = (body) => ({ json: async () => body });

afterEach(() => vi.restoreAllMocks());

describe("carga masiva por código", () => {
  it("envía dest_dept_code/origin_dept_code y nunca dest_dept", async () => {
    let sent;
    globalThis.fetch = vi.fn(async (_u, init) => {
      sent = JSON.parse(init.body);
      return new Response("{}", { status: 202 });
    });
    await lotePost({
      locals: LOCALS,
      request: req({
        documents: [
          { doc_type: "E", subject: "a", dest_dept: "Jurídica", dest_dept_code: "7" },
          { doc_type: "S", subject: "b", origin_dept_code: 3 },
        ],
      }),
    });
    expect(sent.documents[0]).toMatchObject({ dest_dept_code: 7 });
    expect(sent.documents[0]).not.toHaveProperty("dest_dept");
    expect(sent.documents[1]).toMatchObject({ origin_dept_code: 3 });
  });
});
