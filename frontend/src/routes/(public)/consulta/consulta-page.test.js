// Docuboto — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
// Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
// Contacto: aurigadl@gmail.com
//
// Software libre: este archivo se distribuye bajo la Licencia Pública General
// Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
// conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
// SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.

/**
 * /consulta — seguimiento ciudadano por código, SIN sesión (ADR-056: por el proxy
 * único, a `/api/v1/public/{entidad}/verify/{código}`).
 *
 * La forma del código y el 404 neutro los decide la app (`tests/document/test_public.py`);
 * aquí se prueba que la pantalla no deshace esa indistinción y que no sale a la red
 * con un código mal tecleado.
 */
import { afterEach, describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen, waitFor } from "@testing-library/svelte";

vi.mock("$lib/utils/config.server.js", () => ({ PUBLIC_TENANT: "demo" }));

const { default: Pagina } = await import("./+page.svelte");
const { load: loadLayout } = await import("../+layout.server.js");

const CODIGO = "bde8e66dbee949b887f904033bb1fc4c";

/** @param {string} codigo */
async function consultar(codigo) {
  await fireEvent.input(screen.getByLabelText("Código de verificación"), {
    target: { value: codigo },
  });
  await fireEvent.submit(document.querySelector("form"));
}

afterEach(() => vi.restoreAllMocks());

describe("/consulta", () => {
  it("la entidad del portal sale de la configuración de despliegue, no de la URL", () => {
    expect(loadLayout()).toEqual({ tenantPortal: "demo" });
  });

  it("consulta la ruta pública de la entidad, sin sesión, y pinta el trámite", async () => {
    const f = vi.fn().mockResolvedValue({
      ok: true,
      status: 200,
      json: async () => ({
        tracking_number: "2026-DEMO-E-000019",
        doc_type: "E",
        status: "registered",
        registered_at: "2026-12-01T10:00:00Z",
      }),
    });
    vi.stubGlobal("fetch", f);
    render(Pagina, { data: { tenantPortal: "demo" } });
    await consultar(`  ${CODIGO}  `);
    await waitFor(() => expect(f).toHaveBeenCalledTimes(1));
    expect(f.mock.calls[0][0]).toBe(`/api/v1/public/demo/verify/${CODIGO}`);
    expect(await screen.findByText("2026-DEMO-E-000019")).toBeTruthy();
  });

  it("un código con forma equivocada no sale a la red", async () => {
    const f = vi.fn();
    vi.stubGlobal("fetch", f);
    render(Pagina, { data: { tenantPortal: "demo" } });
    await consultar("no/es-un-codigo");
    expect(await screen.findByRole("alert")).toHaveTextContent(/32 caracteres/);
    expect(f).not.toHaveBeenCalled();
  });

  it("mantiene NEUTRO el 404: no distingue inexistente de clasificado", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue({
        ok: false,
        status: 404,
        json: async () => ({
          detail: { error: "not_found", detail: "No encontrado", status: 404 },
        }),
      }),
    );
    render(Pagina, { data: { tenantPortal: "demo" } });
    await consultar(CODIGO);
    const aviso = await screen.findByRole("alert");
    expect(aviso).toHaveTextContent(/no encontramos ningún trámite/i);
    expect(aviso.textContent).not.toMatch(/clasificad|reservad|permiso|ventanilla/i);
  });

  it("sin entidad configurada lo dice y no llama a nada", async () => {
    const f = vi.fn();
    vi.stubGlobal("fetch", f);
    render(Pagina, { data: { tenantPortal: null } });
    await consultar(CODIGO);
    expect(await screen.findByRole("alert")).toHaveTextContent(/no tiene habilitada la consulta/i);
    expect(f).not.toHaveBeenCalled();
  });
});
