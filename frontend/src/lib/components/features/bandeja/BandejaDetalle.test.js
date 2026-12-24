// Docuboto — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
// Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
// Contacto: aurigadl@gmail.com
//
// Software libre: este archivo se distribuye bajo la Licencia Pública General
// Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
// conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
// SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.

import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { render, screen, cleanup, fireEvent } from "@testing-library/svelte";
import BandejaDetalle from "./BandejaDetalle.svelte";

const doc = (/** @type {string} */ id) => ({
  id,
  tracking_number: `RAD-${id}`,
  doc_type: "E",
  status: "registered",
  subject: "Asunto",
  registered_at: "2026-12-01T10:00:00Z",
  pages: 1,
  anexos: [],
});

describe("BandejaDetalle: formulario de vencimiento", () => {
  beforeEach(() => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async () => new Response(JSON.stringify({ steps: [] }), { status: 200 })),
    );
  });
  afterEach(() => {
    cleanup();
    vi.unstubAllGlobals();
  });

  const motivo = () => /** @type {HTMLInputElement} */ (screen.getByLabelText("Motivo"));

  it("se vacía al pasar a otro radicado con el cajón abierto", async () => {
    const { rerender } = render(BandejaDetalle, { doc: doc("1"), canCorregirPlazo: true });
    await fireEvent.input(motivo(), { target: { value: "Prórroga del primero" } });
    await rerender({ doc: doc("2") });
    expect(motivo().value).toBe("");
  });

  it("no se vacía cuando llega el detalle completo del mismo radicado", async () => {
    const { rerender } = render(BandejaDetalle, { doc: doc("1"), canCorregirPlazo: true });
    await fireEvent.input(motivo(), { target: { value: "Prórroga del primero" } });
    await rerender({ doc: { ...doc("1"), due_date: "2026-12-31" } });
    expect(motivo().value).toBe("Prórroga del primero");
  });
});
