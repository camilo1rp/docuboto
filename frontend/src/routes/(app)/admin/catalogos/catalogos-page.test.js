// Docuboto — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
// Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
// Contacto: aurigadl@gmail.com
//
// Software libre: este archivo se distribuye bajo la Licencia Pública General
// Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
// conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
// SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.

/**
 * catalogos-page.test.js — /admin/catalogos llama a la app por el proxy único
 * (ADR-056) con el nombre del catálogo como segmento, y el `ambito` de una
 * causal llega a la app (el proxy anterior lo descartaba en el alta y en la
 * edición: la causal quedaba siempre «general»).
 */
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen, waitFor } from "@testing-library/svelte";

vi.mock("$app/navigation", () => ({ goto: vi.fn(), invalidateAll: vi.fn() }));

const { default: CatalogosPage } = await import("./+page.svelte");
const { initSession, clearSession } = await import("$lib/stores/auth.js");

const ITEM = { id: "11111111-1111-4111-8111-111111111111", codigo: "C1", nombre: "Causal" };

function sesionAdmin() {
  return {
    sub: "u-1",
    roles: [],
    tenant_slug: "demo",
    permissions: ["USUA_PERM_ADMIN"],
    permission_levels: { USUA_PERM_ADMIN: 3 },
  };
}

const originalFetch = globalThis.fetch;

beforeEach(() => {
  clearSession();
  initSession(sesionAdmin());
});
afterEach(() => {
  globalThis.fetch = originalFetch;
  vi.restoreAllMocks();
});

/** @param {any[]} items */
function backend(items) {
  const f = vi.fn(async (url, init) => {
    if (!init?.method) return new Response(JSON.stringify(items), { status: 200 });
    const body = JSON.parse(init.body);
    return new Response(JSON.stringify({ ...ITEM, activo: true, ...body }), {
      status: init.method === "POST" ? 201 : 200,
    });
  });
  globalThis.fetch = f;
  return f;
}

async function abrirCausales() {
  render(CatalogosPage, { props: { data: { catalogos: ["causales"], loadError: null } } });
  await fireEvent.click(screen.getByRole("button", { name: /causales/i }));
}

describe("/admin/catalogos — proxy único", () => {
  it("lista y crea en /api/v1/catalogos/{catalogo}, con el ámbito elegido", async () => {
    const f = backend([]);
    await abrirCausales();
    expect(f.mock.calls[0][0]).toBe("/api/v1/catalogos/causales");

    await fireEvent.click(await screen.findByRole("button", { name: "Nuevo item" }));
    await fireEvent.input(screen.getByLabelText(/Código/), { target: { value: " C1 " } });
    await fireEvent.input(screen.getByLabelText(/^Nombre/), { target: { value: "Causal" } });
    await fireEvent.change(screen.getByLabelText(/Ámbito/), { target: { value: "anulacion" } });
    await fireEvent.click(screen.getByRole("button", { name: "Crear item" }));

    await waitFor(() => expect(f).toHaveBeenCalledTimes(2));
    const [url, init] = f.mock.calls[1];
    expect(url).toBe("/api/v1/catalogos/causales");
    expect(init.method).toBe("POST");
    expect(JSON.parse(init.body)).toEqual({
      codigo: "C1",
      nombre: "Causal",
      activo: true,
      ambito: "anulacion",
    });
  });

  it("edita en /api/v1/catalogos/{catalogo}/{id} y envía el ámbito", async () => {
    const f = backend([{ ...ITEM, activo: true, ambito: "general" }]);
    await abrirCausales();
    await fireEvent.click(await screen.findByRole("button", { name: "Editar" }));
    await fireEvent.change(screen.getByLabelText(/Ámbito/), { target: { value: "devolucion" } });
    await fireEvent.click(screen.getByRole("button", { name: /Guardar/ }));

    await waitFor(() => expect(f).toHaveBeenCalledTimes(2));
    const [url, init] = f.mock.calls[1];
    expect(url).toBe(`/api/v1/catalogos/causales/${ITEM.id}`);
    expect(init.method).toBe("PATCH");
    expect(JSON.parse(init.body)).toMatchObject({ nombre: "Causal", ambito: "devolucion" });
  });
});
