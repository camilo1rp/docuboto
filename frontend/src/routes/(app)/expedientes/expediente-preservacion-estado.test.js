// Docuboto — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
// Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
// Contacto: aurigadl@gmail.com
//
// Software libre: este archivo se distribuye bajo la Licencia Pública General
// Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
// conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
// SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.

/**
 * expediente-preservacion-estado.test.js — AREA-12-04.
 *
 * La pestaña Preservación tiene que decir que la preservación está APAGADA en la
 * instalación (`PRESERVATION_ENABLED=false`) en vez de hacer pasar por normal que
 * nada se sella. Consulta el estado de INSTANCIA:
 *  - `{enabled:false}` → «desactivada»;
 *  - `{enabled:true}` → sin aviso;
 *  - estado caído → no se inventa «desactivada».
 * El paquete de preservación (AIP) se retiró (ADR-050): nada pide `/api/aip`.
 */
import { describe, it, expect, afterEach, vi } from "vitest";
import { render, screen, fireEvent, waitFor } from "@testing-library/svelte";

vi.mock("$app/navigation", () => ({ invalidateAll: vi.fn() }));

const { default: ExpedientePage } = await import("./[id]/+page.svelte");
const { GET: estadoGet } = await import("./api/preservacion-estado/+server.js");
const { initSession, clearSession } = await import("$lib/stores/auth.js");

const EXPEDIENTE = {
  id: "11111111-1111-1111-1111-111111111111",
  code: "2026-ICETEX-EXP-000001",
  name: "Expediente de prueba",
  description: null,
  status: "open",
  radicados: [],
};

const data = () => ({
  expediente: EXPEDIENTE,
  facetas: {
    indice: { data: null, error: null },
    eventos: { data: [], error: null },
    ubicacion: { data: [], error: null },
  },
  trdSeries: [],
});

const resp = (body, status = 200) => ({
  ok: status >= 200 && status < 300,
  status,
  json: async () => body,
});

function montar(estado) {
  initSession({
    sub: "u-1",
    email: "op@orpyca.com",
    name: "Operador",
    preferred_username: "operador",
    roles: [],
    tenant_slug: "icetex",
    permissions: [],
  });
  const llamadas = [];
  globalThis.fetch = vi.fn(async (url) => {
    const u = String(url);
    llamadas.push(u);
    if (u.includes("/preservacion-estado")) return estado();
    if (u.includes("/api/preservacion-eventos")) return resp([]);
    return resp({});
  });
  render(ExpedientePage, { props: { data: data() } });
  return llamadas;
}

afterEach(() => {
  clearSession();
  vi.restoreAllMocks();
});

describe("pestaña Preservación — estado de instancia", () => {
  it("enabled=false: dice «desactivada»", async () => {
    const llamadas = montar(() => resp({ enabled: false }));
    await fireEvent.click(screen.getByRole("tab", { name: /preservación/i }));

    await waitFor(() => {
      expect(screen.getByText(/preservación desactivada/i)).toBeInTheDocument();
    });
    expect(screen.getByText(/PRESERVATION_ENABLED/)).toBeInTheDocument();
    expect(llamadas.some((u) => u.includes("/api/aip"))).toBe(false);
  });

  it("enabled=true: sin aviso y con los eventos", async () => {
    const llamadas = montar(() => resp({ enabled: true }));
    await fireEvent.click(screen.getByRole("tab", { name: /preservación/i }));

    await waitFor(() => {
      expect(screen.getByText(/sin eventos de preservación/i)).toBeInTheDocument();
    });
    expect(screen.queryByText(/preservación desactivada/i)).not.toBeInTheDocument();
    expect(llamadas.some((u) => u.includes("/api/preservacion-eventos"))).toBe(true);
    expect(llamadas.some((u) => u.includes("/api/aip"))).toBe(false);
  });

  it("estado caído (503): no se inventa «desactivada»", async () => {
    montar(() => resp({ error: "connection_error" }, 503));
    await fireEvent.click(screen.getByRole("tab", { name: /preservación/i }));

    await waitFor(() => {
      expect(screen.getByText(/sin eventos de preservación/i)).toBeInTheDocument();
    });
    expect(screen.queryByText(/preservación desactivada/i)).not.toBeInTheDocument();
  });
});

describe("GET /expedientes/api/preservacion-estado", () => {
  it("sin sesión → 401 sin tocar la red", async () => {
    const res = await estadoGet({ locals: {} });
    expect(res.status).toBe(401);
  });

  it("con sesión reenvía al gateway con Bearer y tenant", async () => {
    const f = vi.fn(async () => new Response(JSON.stringify({ enabled: false }), { status: 200 }));
    vi.stubGlobal("fetch", f);
    const res = await estadoGet({ locals: { accessToken: "t", user: { tenant_slug: "demo" } } });
    expect(await res.json()).toEqual({ enabled: false });
    const [url, init] = f.mock.calls[0];
    expect(url).toMatch(/\/preservacion\/estado$/);
    expect(init.headers.Authorization).toBe("Bearer t");
    expect(init.headers["X-Tenant-Slug"]).toBe("demo");
    vi.unstubAllGlobals();
  });
});
