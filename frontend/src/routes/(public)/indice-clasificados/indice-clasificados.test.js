// Docuboto — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
// Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
// Contacto: aurigadl@gmail.com
//
// Software libre: este archivo se distribuye bajo la Licencia Pública General
// Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
// conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
// SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.

/**
 * Índice público de información clasificada (C-2, ADR-039): carga SSR y descarga
 * CSV, sin sesión. Un 503 NO se presenta como índice vacío.
 */
import { describe, it, expect, vi } from "vitest";
import { render } from "@testing-library/svelte";

vi.mock("$lib/utils/config.server.js", () => ({
  API_V1: "http://gw/api/v1",
  PUBLIC_TENANT: "demo",
}));

const { load } = await import("./+page.server.js");
const { default: Pagina } = await import("./+page.svelte");

const resp = (status, cuerpo) =>
  new Response(typeof cuerpo === "string" ? cuerpo : JSON.stringify(cuerpo), { status });

describe("load", () => {
  it("control positivo: pide el índice del tenant público sin cabeceras de sesión", async () => {
    const f = vi.fn(async () => resp(200, [{ serie_codigo: null, serie_nombre: "x" }]));
    const r = await load({ fetch: f });
    expect(f.mock.calls[0][0]).toBe("http://gw/api/v1/public/archive/indice-clasificados/demo");
    expect(f.mock.calls[0][1]).toBeUndefined();
    expect(r.filas).toHaveLength(1);
    expect(r.loadError).toBeNull();
  });
  it("503 → error explícito, nunca lista vacía presentada como completa", async () => {
    const r = await load({
      fetch: async () => resp(503, { detail: { error: "indice_no_disponible" } }),
    });
    expect(r.loadError).toMatch(/no se puede componer/i);
    expect(r.disponible).toBe(true);
  });
  it("404 → no disponible; fallo de red → error", async () => {
    expect((await load({ fetch: async () => resp(404, {}) })).disponible).toBe(false);
    const r = await load({
      fetch: async () => {
        throw new Error("red");
      },
    });
    expect(r.loadError).toBeTruthy();
  });
});

describe("descarga CSV", () => {
  it("enlaza la ruta pública de la app por el proxy único (ADR-056)", () => {
    // Las cabeceras del adjunto, el `no-store` y el 503 sin CSV vacío los pone la app
    // (`tests/archive/test_public_indice.py`); el plazo largo, `bff.test.js`.
    render(Pagina, {
      data: {
        tenantPortal: "demo",
        disponible: true,
        loadError: null,
        filas: [{ serie_codigo: "CON-100", serie_nombre: "Contratos" }],
      },
    });
    expect(document.querySelector("a.indice__csv").getAttribute("href")).toBe(
      "/api/v1/public/archive/indice-clasificados/demo.csv",
    );
  });
});
