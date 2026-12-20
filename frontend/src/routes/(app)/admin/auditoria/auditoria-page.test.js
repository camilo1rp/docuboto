// Docuboto — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
// Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
// Contacto: aurigadl@gmail.com
//
// Software libre: este archivo se distribuye bajo la Licencia Pública General
// Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
// conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
// SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.

/**
 * /admin/auditoria — la pantalla sobre el proxy único (ADR-056).
 *
 * Lo que importa de la re-verificación: un fallo (la app caída, un 504 del
 * proxy) se pinta como «no se pudo verificar», nunca como «íntegra». Antes lo
 * cubrían las pruebas del proxy por endpoint; ahora la página recibe el sobre
 * de error tal como lo da el proxy único o la app.
 */
import { describe, it, expect, beforeEach, afterEach, vi } from "vitest";
import { render, screen, fireEvent, waitFor } from "@testing-library/svelte";

vi.mock("$app/navigation", () => ({ goto: vi.fn(), invalidateAll: vi.fn() }));
vi.mock("$app/state", () => ({
  page: { url: new URL("http://localhost/admin/auditoria") },
  navigating: { to: null },
  updated: { current: false },
}));

const { default: AuditoriaPage } = await import("./+page.svelte");
const { initSession, clearSession } = await import("$lib/stores/auth.js");

function baseData() {
  return {
    entries: [],
    totalCount: 0,
    pageSize: 20,
    loadError: null,
    verifyResult: { ok: true, total: 3, verificados: 3, total_roturas: 0, roturas: [] },
    verifyError: null,
  };
}

/** @param {number} status @param {unknown} cuerpo @param {Record<string,string>} [headers] */
function respuesta(status, cuerpo, headers = {}) {
  return Promise.resolve({
    ok: status >= 200 && status < 300,
    status,
    headers: new Headers(headers),
    json: async () => cuerpo,
  });
}

beforeEach(() => {
  initSession({
    sub: "u-1",
    email: "admin@orpyca.com",
    name: "Administradora",
    preferred_username: "administradora",
    roles: [],
    tenant_slug: "icetex",
    permissions: ["USUA_PERM_ADMIN"],
    permission_levels: { USUA_PERM_ADMIN: 3 },
  });
});

afterEach(() => {
  clearSession();
  vi.unstubAllGlobals();
});

describe("/admin/auditoria — re-verificación de la cadena", () => {
  it("un 504 del proxy se muestra como «no se pudo verificar», no como íntegra", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(() =>
        respuesta(504, {
          error: "app_timeout",
          detail: "El servidor tardó demasiado en responder.",
          status: 504,
        }),
      ),
    );
    render(AuditoriaPage, { props: { data: baseData() } });
    expect(screen.getByText(/cadena de auditoría íntegra/i)).toBeTruthy();

    await fireEvent.click(screen.getByRole("button", { name: /reverificar cadena/i }));

    await waitFor(() => expect(screen.getByText(/no se pudo verificar la cadena/i)).toBeTruthy());
    expect(screen.getByText(/tardó demasiado en responder/i)).toBeTruthy();
    expect(screen.queryByText(/cadena de auditoría íntegra/i)).toBeNull();
    expect(globalThis.fetch.mock.calls[0][0]).toBe("/api/v1/audit/verify");
  });

  it("una cadena rota que llega de la app se muestra como comprometida", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(() =>
        respuesta(200, {
          ok: false,
          broken_id: 7,
          total: 10,
          verificados: 9,
          total_roturas: 1,
          roturas: [{ id: 7, motivo: "hash" }],
          roturas_omitidas: 0,
        }),
      ),
    );
    render(AuditoriaPage, { props: { data: baseData() } });

    await fireEvent.click(screen.getByRole("button", { name: /reverificar cadena/i }));

    await waitFor(() => expect(screen.getByText(/cadena de auditoría comprometida/i)).toBeTruthy());
  });
});

describe("/admin/auditoria — listado", () => {
  it("filtra contra GET /api/v1/audit y lee X-Total-Count", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(() => respuesta(200, [], { "X-Total-Count": "0" })),
    );
    render(AuditoriaPage, { props: { data: baseData() } });

    await fireEvent.input(screen.getByLabelText(/^acción$/i), {
      target: { value: "  rbac.grupo_creado " },
    });
    await fireEvent.click(screen.getByRole("button", { name: /filtrar|aplicar|buscar/i }));

    await waitFor(() => expect(globalThis.fetch).toHaveBeenCalled());
    const url = new URL(String(globalThis.fetch.mock.calls[0][0]), "http://x");
    expect(url.pathname).toBe("/api/v1/audit");
    expect(url.searchParams.get("action")).toBe("rbac.grupo_creado");
    expect(url.searchParams.get("page")).toBe("1");
  });
});
