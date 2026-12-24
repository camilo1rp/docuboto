// Docuboto — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
// Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
// Contacto: aurigadl@gmail.com
//
// Software libre: este archivo se distribuye bajo la Licencia Pública General
// Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
// conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
// SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.

/**
 * /admin/seguridad/claves — revocar la credencial de firma de OTRA persona por
 * el proxy único (ADR-056). La frase tecleada es de la pantalla: sin ella no
 * hay botón ni llamada. A la app solo viaja el `motivo` del vocabulario cerrado;
 * el usuario va en la ruta.
 */
import { describe, it, expect, beforeEach, afterEach, vi } from "vitest";
import { render, screen, fireEvent, waitFor, within } from "@testing-library/svelte";

vi.mock("$app/navigation", () => ({ goto: vi.fn(), invalidateAll: vi.fn() }));
vi.mock("$app/state", () => ({
  page: { url: new URL("http://localhost/admin/seguridad/claves") },
  navigating: { to: null },
  updated: { current: false },
}));

const { default: ClavesPage } = await import("./+page.svelte");
const { initSession, clearSession } = await import("$lib/stores/auth.js");

const USUARIO = "6f1c2c1e-1111-4a4a-9b9b-222233334444";

function data() {
  return {
    users: [{ id: USUARIO, username: "operador", email: null, is_active: true }],
    loadError: null,
  };
}

/** @param {number} status @param {unknown} cuerpo */
function respuesta(status, cuerpo) {
  return Promise.resolve({
    ok: status >= 200 && status < 300,
    status,
    json: async () => cuerpo,
  });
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
});

afterEach(() => {
  clearSession();
  vi.unstubAllGlobals();
});

async function elegirYConfirmar() {
  await fireEvent.click(screen.getByRole("radio"));
  await fireEvent.click(screen.getByRole("button", { name: /revocar credencial/i }));
  const dialogo = await screen.findByRole("dialog");
  await fireEvent.click(within(dialogo).getByRole("button", { name: "Sí, revocar" }));
}

describe("/admin/seguridad/claves", () => {
  it("sin usuario no se puede; con él, un clic solo abre la consecuencia y dice a quién", async () => {
    vi.stubGlobal("fetch", vi.fn());
    render(ClavesPage, { props: { data: data() } });
    const boton = screen.getByRole("button", { name: /revocar credencial/i });
    expect(boton.hasAttribute("disabled")).toBe(true);
    await fireEvent.click(screen.getByRole("radio"));
    await fireEvent.click(boton);
    const dialogo = await screen.findByRole("dialog");
    expect(dialogo.textContent).toContain(data().users[0].username);
    expect(dialogo.textContent).toMatch(/No se puede deshacer/);
    expect(globalThis.fetch).not.toHaveBeenCalled();
  });

  it("revoca por la ruta de la app, con el usuario en la ruta y sin nada de más en el cuerpo", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(() => respuesta(200, { estado: "revocado" })),
    );
    render(ClavesPage, { props: { data: data() } });
    await elegirYConfirmar();

    await waitFor(() => expect(globalThis.fetch).toHaveBeenCalledTimes(1));
    const [url, init] = globalThis.fetch.mock.calls[0];
    expect(url).toBe(`/api/v1/auth/admin/users/${USUARIO}/signing-key/revoke`);
    expect(init.method).toBe("POST");
    expect(JSON.parse(init.body)).toEqual({});
    await waitFor(() => expect(screen.getByText(/se revocó la credencial/i)).toBeTruthy());
  });

  it("el 404 no_signing_key de la app se lee como aviso con su texto", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(() =>
        respuesta(404, {
          detail: {
            error: "no_signing_key",
            detail: "Este usuario no tiene credencial de firma que revocar",
            status: 404,
          },
        }),
      ),
    );
    render(ClavesPage, { props: { data: data() } });
    await elegirYConfirmar();

    await waitFor(() => expect(globalThis.fetch).toHaveBeenCalledTimes(1));
    expect(screen.queryByText(/se revocó la credencial/i)).toBeNull();
  });
});
