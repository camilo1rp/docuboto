// Docuboto — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
// Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
// Contacto: aurigadl@gmail.com
//
// Software libre: este archivo se distribuye bajo la Licencia Pública General
// Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
// conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
// SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.

/**
 * /admin/grupos — el drawer sobre el proxy único (ADR-056).
 *
 * Lo que se comprueba es lo que impide administrar a ciegas: al abrir el
 * detalle se LEEN la membresía (con su cuenta real), los permisos concedidos y
 * la clearance vigente, cada uno de su ruta de la app; y fijar la clearance
 * manda solo `max_level`.
 */
import { describe, it, expect, beforeEach, afterEach, vi } from "vitest";
import { render, screen, fireEvent, waitFor } from "@testing-library/svelte";

vi.mock("$app/navigation", () => ({ goto: vi.fn(), invalidateAll: vi.fn() }));
vi.mock("$app/state", () => ({
  page: { url: new URL("http://localhost/admin/grupos") },
  navigating: { to: null },
  updated: { current: false },
}));

const { default: GruposPage } = await import("./+page.svelte");
const { initSession, clearSession } = await import("$lib/stores/auth.js");

const GRUPO = "0b6d7a54-1111-4c4c-8d8d-555566667777";

function data() {
  return {
    groups: [{ id: GRUPO, name: "RADICADORES", description: null }],
    permissions: [],
    securityLevels: [
      { code: 1, nombre: "Pública" },
      { code: 2, nombre: "Reservada" },
      { code: 3, nombre: "Clasificada" },
    ],
    loadError: null,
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

/** @param {string} url @param {RequestInit} [init] */
function app(url, init) {
  if (init?.method === "PUT") return respuesta(204, null);
  if (url.includes("/members")) {
    return respuesta(200, [{ id: "u-1", username: "OPERADOR" }], { "X-Total-Count": "140" });
  }
  if (url.includes("/clearance")) return respuesta(200, { group_id: GRUPO, max_level: 2 });
  if (url.includes("/pickable")) return respuesta(200, []);
  return respuesta(200, []);
}

beforeEach(() => {
  initSession({
    sub: "u-admin",
    email: "admin@orpyca.com",
    name: "Administradora",
    preferred_username: "administradora",
    roles: [],
    tenant_slug: "icetex",
    permissions: ["USUA_PERM_ADMIN"],
    permission_levels: { USUA_PERM_ADMIN: 3 },
  });
  vi.stubGlobal("fetch", vi.fn(app));
});

afterEach(() => {
  clearSession();
  vi.unstubAllGlobals();
});

describe("/admin/grupos — drawer de detalle", () => {
  it("lee miembros, permisos y clearance de la app al abrir", async () => {
    render(GruposPage, { props: { data: data() } });
    await fireEvent.click(screen.getByRole("button", { name: /ver detalle/i }));

    await waitFor(() => expect(screen.getByText("OPERADOR")).toBeTruthy());
    const urls = globalThis.fetch.mock.calls.map((c) => String(c[0]));
    expect(urls).toContain(`/api/v1/auth/groups/${GRUPO}/members?size=100`);
    expect(urls).toContain(`/api/v1/auth/groups/${GRUPO}/permissions`);
    expect(urls).toContain(`/api/v1/auth/groups/${GRUPO}/clearance`);
    expect(urls).toContain("/api/v1/auth/users/pickable?size=500");
    // La cuenta real, no la de la página traída.
    expect(screen.getByText(/\(140\)/)).toBeTruthy();
    expect(/** @type {HTMLSelectElement} */ (screen.getByLabelText(/nivel máximo/i)).value).toBe(
      "2",
    );
  });

  it("fijar la clearance manda solo max_level como número", async () => {
    render(GruposPage, { props: { data: data() } });
    await fireEvent.click(screen.getByRole("button", { name: /ver detalle/i }));
    await waitFor(() => expect(screen.getByText("OPERADOR")).toBeTruthy());

    await fireEvent.change(screen.getByLabelText(/nivel máximo/i), { target: { value: "3" } });
    await fireEvent.click(screen.getByRole("button", { name: /^guardar$/i }));

    await waitFor(() => {
      const put = globalThis.fetch.mock.calls.find((c) => c[1]?.method === "PUT");
      expect(put?.[0]).toBe(`/api/v1/auth/groups/${GRUPO}/clearance`);
      expect(JSON.parse(put?.[1]?.body)).toEqual({ max_level: 3 });
    });
  });
});
