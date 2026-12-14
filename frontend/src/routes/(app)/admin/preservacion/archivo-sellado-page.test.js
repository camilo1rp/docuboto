// Docuboto — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
// Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
// Contacto: aurigadl@gmail.com
//
// Software libre: este archivo se distribuye bajo la Licencia Pública General
// Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
// conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
// SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.

/**
 * archivo-sellado-page.test.js — faceta «Archivo sellado» (ADR-050 PR 2b-3):
 * solo con USUA_PERM_ADMIN >= 3; el expediente reservado se ve sin nombre; 403 =
 * «Sin permiso»; los reintentos llaman al BFF y dicen cómo salió.
 */
import { describe, it, expect, beforeEach, afterEach, vi } from "vitest";
import { render, screen, fireEvent, waitFor } from "@testing-library/svelte";

vi.mock("$app/navigation", () => ({ goto: vi.fn(), invalidateAll: vi.fn() }));
vi.mock("$app/state", () => ({
  page: { url: new URL("http://localhost/admin/preservacion") },
  navigating: { to: null },
  updated: { current: false },
}));

const { default: PreservacionPage } = await import("./+page.svelte");
const { initSession, clearSession } = await import("$lib/stores/auth.js");

const sesion = (adminNivel) =>
  initSession({
    sub: "u-1",
    email: "a@orpyca.com",
    name: "A",
    preferred_username: "a",
    roles: [],
    tenant_slug: "icetex",
    permissions: ["USUA_PERM_EXPEDIENTE", "USUA_PERM_ADMIN"],
    permission_levels: { USUA_PERM_EXPEDIENTE: 1, USUA_PERM_ADMIN: adminNivel },
  });

const PETICION_AGOTADA = {
  event: "expediente_closed",
  request_id: "i-1",
  owner_id: "e-1",
  expediente_id: "e-1",
  expediente_code: "EXP-2026-0007",
  transferencia_id: null,
  lote_codigo: null,
  reserved: false,
  attempts: 8,
  last_error: "trd_sin_retencion",
  next_attempt_at: null,
  exhausted: true,
};
const PETICION_RESERVADA = {
  ...PETICION_AGOTADA,
  request_id: "i-2",
  owner_id: null,
  expediente_id: null,
  expediente_code: null,
  reserved: true,
  exhausted: false,
  attempts: 1,
  next_attempt_at: "2026-12-14T10:00:00Z",
};
const SELLO = {
  id: "5e1a0000-0000-4000-8000-000000000001",
  event: "transfer_received",
  owner_type: "transferencia",
  owner_id: "t-1",
  expediente_id: "e-9",
  expediente_code: "EXP-2026-0009",
  reserved: false,
  status: "pending",
  retain_until: "2036-12-01T00:00:00Z",
  deferred_reason: null,
  legal_hold: true,
  attempts: 2,
  next_attempt_at: "2026-12-14T11:00:00Z",
  last_error: "S3Error",
  created_at: "2026-12-10T00:00:00Z",
  sealed_at: null,
  renewed_at: null,
  objects_total: 2,
  objects_sealed: 1,
};

const sellado = (extra = {}) => ({
  resumen: {
    data: {
      pending: 1,
      pending_failing: 1,
      sealed: 4,
      legal_hold: 1,
      oldest_pending_at: "2026-12-10T00:00:00Z",
      requests_waiting: 2,
      requests_exhausted: 1,
    },
    error: null,
  },
  peticiones: { data: { items: [PETICION_AGOTADA, PETICION_RESERVADA], total: 2 }, error: null },
  sellos: { data: { items: [SELLO], total: 1 }, error: null },
  ...extra,
});
const data = (s) => ({
  plan: { data: null, error: { status: 404 } },
  versions: { data: [], error: null },
  pendientesFirma: { data: [], error: null },
  sellos: null,
  archivoSellado: s,
});

const abrir = () => fireEvent.click(screen.getByRole("tab", { name: /Archivo sellado/ }));

beforeEach(() => clearSession());
afterEach(() => {
  clearSession();
  vi.restoreAllMocks();
});

describe("/admin/preservacion — pestaña Archivo sellado", () => {
  it("nivel 3 de administración: la pestaña existe (control positivo)", () => {
    sesion(3);
    render(PreservacionPage, { props: { data: data(sellado()) } });
    expect(screen.getByRole("tab", { name: /Archivo sellado/ })).toBeInTheDocument();
  });

  it("nivel 1: NO existe, aunque el loader trajera datos", () => {
    sesion(1);
    render(PreservacionPage, { props: { data: data(sellado()) } });
    expect(screen.queryByRole("tab", { name: /Archivo sellado/ })).not.toBeInTheDocument();
  });

  it("muestra el resumen, la agotada primero y el reservado sin nombre", async () => {
    sesion(3);
    render(PreservacionPage, { props: { data: data(sellado()) } });
    await abrir();
    expect(screen.getByText("Peticiones agotadas")).toBeInTheDocument();
    expect(screen.getByText("Expediente EXP-2026-0007")).toBeInTheDocument();
    expect(screen.getByText("Agotada: requiere intervención")).toBeInTheDocument();
    expect(screen.getByText("Expediente reservado")).toBeInTheDocument();
    expect(screen.getByText("Acta de transferencia")).toBeInTheDocument();
    expect(screen.getByText("1 de 2")).toBeInTheDocument();
    expect(screen.getByText(/2 intentos fallidos/)).toBeInTheDocument();
  });

  it("403: «Sin permiso», no «Sin peticiones pendientes»", async () => {
    sesion(3);
    const e403 = { data: null, error: { status: 403, detail: "x" } };
    render(PreservacionPage, {
      props: { data: data(sellado({ resumen: e403, peticiones: e403, sellos: e403 })) },
    });
    await abrir();
    expect(screen.getAllByText("Sin permiso").length).toBeGreaterThan(0);
    expect(screen.queryByText("Sin peticiones pendientes")).not.toBeInTheDocument();
  });

  it("reintentar una petición manda solo el hecho y la clave, y dice el resultado", async () => {
    sesion(3);
    const llamadas = [];
    globalThis.fetch = vi.fn(async (url, init) => {
      llamadas.push([String(url), init]);
      if (String(url).endsWith("/peticiones/reintentar")) {
        return new Response(
          JSON.stringify({ event: "expediente_closed", request_id: "i-1", result: "pedido" }),
          { status: 200 },
        );
      }
      if (String(url).includes("/resumen")) return new Response("{}", { status: 200 });
      return new Response("[]", { status: 200, headers: { "X-Total-Count": "0" } });
    });
    render(PreservacionPage, { props: { data: data(sellado()) } });
    await abrir();
    await fireEvent.click(screen.getAllByRole("button", { name: "Reintentar" })[0]);
    await waitFor(() => expect(llamadas.length).toBeGreaterThan(1));
    const [url, init] = llamadas[0];
    expect(url).toBe("/admin/preservacion/api/sellado/peticiones/reintentar");
    expect(JSON.parse(init.body)).toEqual({ event: "expediente_closed", request_id: "i-1" });
    await waitFor(() => expect(screen.getByText("Sin peticiones pendientes")).toBeInTheDocument());
  });

  it("reintentar un sello pendiente llama a su ruta", async () => {
    sesion(3);
    globalThis.fetch = vi.fn(async (url) =>
      String(url).includes("/reintentar")
        ? new Response(JSON.stringify({ id: SELLO.id, scheduled: true }), { status: 200 })
        : new Response(JSON.stringify([SELLO]), { status: 200, headers: { "X-Total-Count": "1" } }),
    );
    render(PreservacionPage, { props: { data: data(sellado()) } });
    await abrir();
    await fireEvent.click(screen.getByRole("button", { name: "Reintentar ahora" }));
    await waitFor(() => expect(globalThis.fetch).toHaveBeenCalled());
    expect(String(globalThis.fetch.mock.calls[0][0])).toBe(
      `/admin/preservacion/api/sellado/${SELLO.id}/reintentar`,
    );
    expect(globalThis.fetch.mock.calls[0][1].method).toBe("POST");
  });

  it("filtrar sellos pide el estado elegido desde la página 1", async () => {
    sesion(3);
    globalThis.fetch = vi.fn(
      async () => new Response("[]", { status: 200, headers: { "X-Total-Count": "0" } }),
    );
    render(PreservacionPage, { props: { data: data(sellado()) } });
    await abrir();
    await fireEvent.click(screen.getByRole("button", { name: "Sellados" }));
    await waitFor(() => expect(globalThis.fetch).toHaveBeenCalled());
    const url = String(globalThis.fetch.mock.calls[0][0]);
    expect(url).toContain("/admin/preservacion/api/sellado?");
    expect(url).toContain("status=sealed");
    expect(url).toContain("page=1");
  });
});
