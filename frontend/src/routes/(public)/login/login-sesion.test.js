// Docuboto — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
// Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
// Contacto: aurigadl@gmail.com
//
// Software libre: este archivo se distribuye bajo la Licencia Pública General
// Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
// conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
// SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.

/** /login: sesión vencida y cuenta bloqueada (CR-001 UI-13 y UI-15). */
import { afterEach, describe, expect, it, vi } from "vitest";
import { render, screen } from "@testing-library/svelte";
import LoginPage from "./+page.svelte";

vi.mock("$app/env", () => ({ dev: true }));
vi.mock("$app/env/private", () => ({
  INTERNAL_API_URL: "http://app:8000",
  PORTAL_TENANT_SLUG: "demo",
}));
const { actions, load } = await import("./+page.server.js");

afterEach(() => vi.unstubAllGlobals());

/** @param {string} url @param {Record<string, string>} [tarro] */
const cargar = (url, tarro = {}) =>
  load(
    /** @type {any} */ ({
      cookies: { get: (k) => tarro[k] },
      url: new URL(url, "http://localhost"),
      fetch: vi.fn(),
    }),
  );

describe("/login — sesión vencida", () => {
  it("con `next` y la marca, dice que terminó", async () => {
    const marca = { op_hubo_sesion: "1" };
    expect((await cargar("/login?next=%2Fbandeja", marca)).sesionTerminada).toBe(true);
  });

  it("a quien nunca entró, o vino por su cuenta, no se lo dice", async () => {
    expect((await cargar("/login?next=%2Fbandeja")).sesionTerminada).toBe(false);
    expect((await cargar("/login", { op_hubo_sesion: "1" })).sesionTerminada).toBe(false);
  });

  it("el aviso cede el lugar al error del intento", () => {
    const { unmount } = render(LoginPage, { data: { sesionTerminada: true }, form: null });
    expect(screen.getByRole("status")).toHaveTextContent(
      "Su sesión terminó. Ingrese de nuevo para continuar donde estaba.",
    );
    unmount();
    render(LoginPage, { data: { sesionTerminada: true }, form: { error: "Mal", username: "u" } });
    expect(screen.queryByRole("status")).toBeNull();
    expect(screen.getByLabelText("Contraseña")).toHaveAccessibleDescription(/Mal/);
  });
});

describe("/login — cuenta bloqueada", () => {
  /** @param {object} cuerpo */
  async function intentar(cuerpo) {
    vi.stubGlobal(
      "fetch",
      vi.fn(async () => new Response(JSON.stringify(cuerpo), { status: 423 })),
    );
    const fd = new FormData();
    fd.set("username", "u");
    fd.set("password", "p");
    const r = await actions.default(
      /** @type {any} */ ({
        request: { formData: async () => fd },
        cookies: {},
        url: new URL("http://localhost/login"),
      }),
    );
    return /** @type {any} */ (r).data.error;
  }

  it("sin hora del servidor no inventa ninguna, y dice a quién acudir", async () => {
    const error = await intentar({ detail: { error: "account_locked" } });
    expect(error).toMatch(/en unos minutos\. Si es urgente, pida al administrador/);
    expect(error).not.toMatch(/\d/);
  });

  it("con `locked_until`, la hora de Colombia aunque el servidor esté en UTC", async () => {
    const error = await intentar({
      detail: { error: "account_locked", locked_until: "2026-12-26T20:45:00Z" },
    });
    expect(error).toMatch(/hasta las 3:45/);
  });

  it("una fecha ilegible se trata como si no viniera", async () => {
    const error = await intentar({ detail: { error: "account_locked", locked_until: "x" } });
    expect(error).toMatch(/en unos minutos/);
  });
});
