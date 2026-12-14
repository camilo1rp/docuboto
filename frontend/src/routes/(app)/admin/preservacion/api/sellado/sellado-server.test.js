// Docuboto — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
// Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
// Contacto: aurigadl@gmail.com
//
// Software libre: este archivo se distribuye bajo la Licencia Pública General
// Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
// conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
// SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.

/**
 * sellado-server.test.js — Proxies BFF del archivo sellado (ADR-050 PR 2b-3):
 * 401 sin sesión, estado y paginación acotados, X-Total-Count reenviado, el cuerpo
 * del reintento recortado y el id del sello validado.
 */
import { describe, it, expect, afterEach, vi } from "vitest";
import { GET as getSellos } from "./+server.js";
import { GET as getResumen } from "./resumen/+server.js";
import { GET as getPeticiones } from "./peticiones/+server.js";
import { POST as reintentarPeticion } from "./peticiones/reintentar/+server.js";
import { POST as reintentarSello } from "./[sealId]/reintentar/+server.js";

const LOCALS = {
  accessToken: "tok-abc",
  user: { tenant_slug: "icetex", sub: "77777777-7777-7777-7777-777777777777" },
};
const SEAL_ID = "5e1a0000-0000-4000-8000-000000000001";
afterEach(() => vi.restoreAllMocks());

/** @returns {{url?: string, init?: any}} */
function capturar(respuesta = new Response("[]", { status: 200 })) {
  const visto = {};
  globalThis.fetch = vi.fn(async (input, init) => {
    visto.url = String(input);
    visto.init = init;
    return respuesta;
  });
  return visto;
}

describe("proxies de /admin/preservacion/api/sellado", () => {
  it("401 sin sesión, sin llamar al backend", async () => {
    globalThis.fetch = vi.fn(() => {
      throw new Error("no debió invocarse");
    });
    const url = new URL("http://x/");
    expect((await getSellos({ locals: {}, url })).status).toBe(401);
    expect((await getResumen({ locals: {} })).status).toBe(401);
    expect((await getPeticiones({ locals: {}, url })).status).toBe(401);
    expect((await reintentarSello({ locals: {}, params: { sealId: SEAL_ID } })).status).toBe(401);
  });

  it("sellos: reenvía estado, página, tamaño acotado y X-Total-Count", async () => {
    const visto = capturar(new Response("[]", { status: 200, headers: { "X-Total-Count": "12" } }));
    const res = await getSellos({
      locals: LOCALS,
      url: new URL("http://x/?status=all&page=3&size=500"),
    });
    expect(res.status).toBe(200);
    expect(res.headers.get("X-Total-Count")).toBe("12");
    expect(visto.url).toMatch(/\/seals\?/);
    expect(visto.url).toContain("status=all");
    expect(visto.url).toContain("page=3");
    expect(visto.url).toContain("size=100");
    expect(visto.init.headers.Authorization).toBe("Bearer tok-abc");
    expect(visto.init.headers["X-Tenant-Slug"]).toBe("icetex");
  });

  it("sellos: un estado fuera de contrato cae a pendientes", async () => {
    const visto = capturar();
    await getSellos({ locals: LOCALS, url: new URL("http://x/?status=borrado") });
    expect(visto.url).toContain("status=pending");
  });

  it("peticiones: solo `exhausted=true` pasa", async () => {
    const visto = capturar();
    await getPeticiones({ locals: LOCALS, url: new URL("http://x/?exhausted=true") });
    expect(visto.url).toContain("/seals/requests?");
    expect(visto.url).toContain("exhausted=true");
    await getPeticiones({ locals: LOCALS, url: new URL("http://x/?exhausted=1") });
    expect(visto.url).not.toContain("exhausted");
  });

  it("reintentar una petición manda solo event y request_id", async () => {
    const visto = capturar(new Response('{"result":"pedido"}', { status: 200 }));
    const request = new Request("http://x/", {
      method: "POST",
      body: JSON.stringify({ event: "transfer_signature", request_id: "t:rol", extra: 1 }),
    });
    const res = await reintentarPeticion({ locals: LOCALS, request });
    expect(res.status).toBe(200);
    expect(visto.url).toMatch(/\/seals\/requests\/retry$/);
    expect(visto.init.method).toBe("POST");
    expect(JSON.parse(visto.init.body)).toEqual({
      event: "transfer_signature",
      request_id: "t:rol",
    });
  });

  it("reintentar una petición sin clave es 400 sin llamar al backend", async () => {
    globalThis.fetch = vi.fn();
    const request = new Request("http://x/", { method: "POST", body: '{"event":"x"}' });
    expect((await reintentarPeticion({ locals: LOCALS, request })).status).toBe(400);
    expect(globalThis.fetch).not.toHaveBeenCalled();
  });

  it("reintentar un sello valida el id y propaga el 404", async () => {
    globalThis.fetch = vi.fn();
    expect((await reintentarSello({ locals: LOCALS, params: { sealId: "../x" } })).status).toBe(
      400,
    );
    expect(globalThis.fetch).not.toHaveBeenCalled();

    const visto = capturar(
      new Response('{"detail":{"error":"seal_not_pending"}}', { status: 404 }),
    );
    const res = await reintentarSello({ locals: LOCALS, params: { sealId: SEAL_ID } });
    expect(res.status).toBe(404);
    expect(visto.url).toMatch(new RegExp(`/seals/${SEAL_ID}/retry$`));
  });

  it("backend caído: 503 con mensaje en español", async () => {
    globalThis.fetch = vi.fn(async () => {
      throw new Error("ECONNREFUSED");
    });
    const res = await getResumen({ locals: LOCALS });
    expect(res.status).toBe(503);
    expect((await res.json()).detail).toMatch(/archivo sellado/);
  });
});
