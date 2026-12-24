// Docuboto — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
// Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
// Contacto: aurigadl@gmail.com
//
// Software libre: este archivo se distribuye bajo la Licencia Pública General
// Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
// conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
// SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.

/**
 * DisposicionRadicadoDrawer.test.js — disposición final de UN radicado.
 *
 * Eliminar decide sobre patrimonio documental de forma irreversible, y la app
 * exige un fundamento para ese camino (Ley 594/2000 art. 24). El drawer lo pide
 * antes de habilitar el guardado y lo envía; sin él, el acto salía siempre en 422.
 */
import { describe, it, expect, afterEach, vi } from "vitest";
import { render, screen, waitFor, fireEvent, within } from "@testing-library/svelte";
import DisposicionRadicadoDrawer from "./DisposicionRadicadoDrawer.svelte";

const RADICADO = { id: "11111111-1111-1111-1111-111111111111", tracking_number: "2026-ICETEX-S-1" };
const URL_DISP = `/api/v1/documents/${RADICADO.id}/disposition`;

const originalFetch = globalThis.fetch;
afterEach(() => {
  globalThis.fetch = originalFetch;
  vi.restoreAllMocks();
});

function mockApp() {
  return vi.fn(async (_url, opts) => {
    const disposition = opts?.method === "PATCH" ? JSON.parse(opts.body) : {};
    return new Response(JSON.stringify({ radicado_id: RADICADO.id, disposition }), {
      status: 200,
    });
  });
}

describe("DisposicionRadicadoDrawer", () => {
  it("eliminar exige fundamento y confirmación, y envía el fundamento a la app", async () => {
    const fetchMock = mockApp();
    globalThis.fetch = fetchMock;
    render(DisposicionRadicadoDrawer, { props: { open: true, radicado: RADICADO } });

    await waitFor(() => expect(fetchMock).toHaveBeenCalledWith(URL_DISP));
    const accion = await screen.findByLabelText(/Acción de disposición/i);
    await fireEvent.change(accion, { target: { value: "eliminar" } });
    await fireEvent.click(screen.getByRole("button", { name: /Guardar disposición/i }));
    const dialogo = await screen.findByRole("dialog", { name: /Marcar para eliminación/ });
    expect(dialogo.textContent).toContain(RADICADO.tracking_number);

    // Sin fundamento no sale nada hacia el servidor.
    const marcar = within(dialogo).getByRole("button", { name: /Marcar para eliminación/ });
    await fireEvent.click(marcar);
    expect(fetchMock.mock.calls.some(([, o]) => o?.method === "PATCH")).toBe(false);

    await fireEvent.input(within(dialogo).getByLabelText(/Fundamento de la eliminación/i), {
      target: { value: "  Acta 3 del comité de archivo  " },
    });
    await fireEvent.click(marcar);

    await waitFor(() => {
      const patch = fetchMock.mock.calls.find(([, o]) => o?.method === "PATCH");
      expect(patch[0]).toBe(URL_DISP);
      expect(JSON.parse(patch[1].body)).toMatchObject({
        accion: "eliminar",
        fundamento: "Acta 3 del comité de archivo",
      });
    });
  });

  it("conservar no pide fundamento ni lo envía", async () => {
    const fetchMock = mockApp();
    globalThis.fetch = fetchMock;
    render(DisposicionRadicadoDrawer, { props: { open: true, radicado: RADICADO } });

    const accion = await screen.findByLabelText(/Acción de disposición/i);
    await fireEvent.change(accion, { target: { value: "conservar" } });
    expect(screen.queryByLabelText(/Fundamento de la eliminación/i)).toBeNull();
    await fireEvent.click(screen.getByRole("button", { name: /Guardar disposición/i }));

    await waitFor(() => {
      const patch = fetchMock.mock.calls.find(([, o]) => o?.method === "PATCH");
      expect(JSON.parse(patch[1].body)).not.toHaveProperty("fundamento");
    });
  });
});
