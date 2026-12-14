// Docuboto — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
// Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
// Contacto: aurigadl@gmail.com
//
// Software libre: este archivo se distribuye bajo la Licencia Pública General
// Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
// conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
// SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.

/**
 * desclasificacion-server.test.js — historial y solicitud de desclasificación
 * bajo bandeja/api/[id]/desclasificacion (C-2, ADR-039, D-05).
 *
 * Vivía en `desclasificaciones/api/desclasificaciones-server.test.js`, junto a
 * los proxies de la cola de decisión; esos proxies se retiraron con el proxy BFF
 * único (ADR-056) y este bloque se trae junto al proxy que prueba.
 *
 * Cada gate tiene su control positivo: junto al 401 / 400 / 422 que se espera, un
 * caso válido que SÍ llega al gateway con lo que debe.
 */
import { describe, it, expect, afterEach, vi } from "vitest";
import { GET as historialGet, POST as solicitarPost } from "./+server.js";

const ID = "11111111-1111-1111-1111-111111111111";
const LOCALS = {
  accessToken: "tok-abc",
  user: { tenant_slug: "icetex", sub: "33333333-3333-3333-3333-333333333333" },
};
const req = (cuerpo) => ({ json: async () => cuerpo });
const ok = (cuerpo) =>
  new Response(JSON.stringify(cuerpo), {
    status: 200,
    headers: { "Content-Type": "application/json" },
  });

afterEach(() => vi.restoreAllMocks());

/** Ejecuta `fn` con un fetch global que lanza si se invoca. */
async function sinRed(fn) {
  const original = globalThis.fetch;
  globalThis.fetch = vi.fn(() => {
    throw new Error("fetch no debió invocarse");
  });
  try {
    return await fn();
  } finally {
    globalThis.fetch = original;
  }
}

describe("bandeja/api/[id]/desclasificacion", () => {
  const valido = { nivel_seguridad: 2, motivo: "motivo suficiente" };

  it.each([
    ["historial", () => historialGet({ locals: {}, params: { id: ID } })],
    ["solicitar", () => solicitarPost({ locals: {}, params: { id: ID }, request: req({}) })],
  ])("%s sin sesión → 401 antes de tocar el gateway", async (_n, llamar) => {
    const res = await sinRed(llamar);
    expect(res.status).toBe(401);
    expect((await res.json()).error).toBe("unauthenticated");
  });

  it.each([["../../etc"], ["'; DROP"], ["x"]])("id=%s → 400", async (bad) => {
    for (const llamar of [
      () => historialGet({ locals: LOCALS, params: { id: bad } }),
      () => solicitarPost({ locals: LOCALS, params: { id: bad }, request: req({}) }),
    ]) {
      expect((await sinRed(llamar)).status).toBe(400);
    }
  });

  it("GET control positivo: devuelve la lista del historial", async () => {
    const f = vi.fn(async () => ok([{ id: "s1", estado_efectivo: "pendiente" }]));
    globalThis.fetch = f;
    const res = await historialGet({ locals: LOCALS, params: { id: ID } });
    expect(f.mock.calls[0][0]).toContain(`/documents/${ID}/desclasificacion`);
    expect(await res.json()).toEqual([{ id: "s1", estado_efectivo: "pendiente" }]);
  });

  it.each([
    [{ ...valido, nivel_seguridad: 3 }],
    [{ ...valido, nivel_seguridad: 0 }],
    [{ ...valido, motivo: "corto" }],
    [{ ...valido, plazo_reserva_meses: 0 }],
    [{ ...valido, plazo_reserva_meses: 181 }],
    [{ ...valido, plazo_reserva_meses: 1.5 }],
  ])("cuerpo inválido %# → 422 sin gateway", async (cuerpo) => {
    const res = await sinRed(() =>
      solicitarPost({ locals: LOCALS, params: { id: ID }, request: req(cuerpo) }),
    );
    expect(res.status).toBe(422);
  });

  it("control positivo: allowlist, plazo entero y sin campos ajenos", async () => {
    const f = vi.fn(async () => ok({ id: "s1" }));
    globalThis.fetch = f;
    await solicitarPost({
      locals: LOCALS,
      params: { id: ID },
      request: req({
        ...valido,
        causal_reserva: "art19_b_seguridad_publica",
        fundamento_juridico: "Ley X",
        plazo_reserva_meses: "60",
        solicitado_por: "otro",
        estado: "aprobada",
      }),
    });
    expect(JSON.parse(f.mock.calls[0][1].body)).toEqual({
      nivel_seguridad: 2,
      motivo: "motivo suficiente",
      causal_reserva: "art19_b_seguridad_publica",
      fundamento_juridico: "Ley X",
      plazo_reserva_meses: 60,
    });
  });

  it("el 404 es neutro: no distingue inexistente de inalcanzable", async () => {
    globalThis.fetch = vi.fn(async () => new Response("{}", { status: 404 }));
    const res = await solicitarPost({ locals: LOCALS, params: { id: ID }, request: req(valido) });
    expect(res.status).toBe(404);
    expect((await res.json()).error).toBe("not_found");
  });
});
