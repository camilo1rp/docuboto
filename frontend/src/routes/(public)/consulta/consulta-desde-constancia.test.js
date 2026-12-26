// Docuboto — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
// Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
// Contacto: aurigadl@gmail.com
//
// Software libre: este archivo se distribuye bajo la Licencia Pública General
// Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
// conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
// SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.

/** Desde la constancia se llega con el código en la dirección y la consulta ya hecha. */
import { afterEach, expect, it, vi } from "vitest";
import { render, screen } from "@testing-library/svelte";
import ConsultaPage from "./+page.svelte";

const CODIGO = "bde8e66dbee949b887f904033bb1fc4c";
const original = globalThis.fetch;
afterEach(() => {
  globalThis.fetch = original;
  window.location.hash = "";
});

it("consulta sola con el código del enlace", async () => {
  window.location.hash = `#codigo=${CODIGO}`;
  globalThis.fetch = vi.fn(
    async () =>
      new Response(
        JSON.stringify({
          tracking_number: "2026-DEMO-E-000019",
          doc_type: "E",
          status: "registered",
          registered_at: "2026-12-24T15:30:00Z",
        }),
      ),
  );
  render(ConsultaPage, { props: { data: { tenantPortal: "demo" } } });
  expect(await screen.findByText("2026-DEMO-E-000019")).toBeInTheDocument();
  expect(globalThis.fetch).toHaveBeenCalledWith(`/api/v1/public/demo/verify/${CODIGO}`);
  expect(screen.getByLabelText("Código de verificación")).toHaveValue(CODIGO);
});

it("sin código en la dirección espera a que lo escriban", () => {
  globalThis.fetch = vi.fn();
  render(ConsultaPage, { props: { data: { tenantPortal: "demo" } } });
  expect(globalThis.fetch).not.toHaveBeenCalled();
  expect(screen.queryByRole("alert")).toBeNull();
});
