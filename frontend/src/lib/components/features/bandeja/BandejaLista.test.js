// Docuboto — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
// Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
// Contacto: aurigadl@gmail.com
//
// Software libre: este archivo se distribuye bajo la Licencia Pública General
// Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
// conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
// SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen, waitFor, within } from "@testing-library/svelte";
import BandejaLista from "./BandejaLista.svelte";

const doc = (id, extra) => ({
  id,
  tracking_number: `2026-DEMO-E-${id}`,
  doc_type: "E",
  subject: "Solicitud",
  status: "distributed",
  registered_at: "2026-12-01T15:00:00Z",
  due_date: "2026-12-18",
  deadline: { status: "red", business_days_left: -3 },
  ...extra,
});

const original = globalThis.fetch;
beforeEach(() => {
  globalThis.fetch = vi.fn(async (url) => {
    const u = String(url);
    if (u.includes("/config/params")) {
      return new Response(JSON.stringify({ value: { yellow: 5, orange: 3 } }));
    }
    if (u.includes("/business-days")) {
      return new Response(JSON.stringify({ due_date: "2027-01-05" }));
    }
    const total = u.includes("due_from") ? "2" : u.includes("due_to") ? "1" : "48";
    return new Response("[]", { headers: { "X-Total-Count": total } });
  });
});
afterEach(() => {
  globalThis.fetch = original;
});

describe("BandejaLista — filtros rápidos", () => {
  it("cada uno lleva su conteo, y avisa cuál se pulsó", async () => {
    const vence = vi.fn();
    render(BandejaLista, {
      props: { documents: [doc("1")] },
      events: { vence: (e) => vence(e.detail) },
    });
    const vencidos = await screen.findByRole("button", { name: "Vencidos 1" });
    expect(screen.getByRole("button", { name: "Vencen pronto 2" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Todos 48" })).toHaveAttribute(
      "aria-pressed",
      "true",
    );
    await fireEvent.click(vencidos);
    expect(vence).toHaveBeenCalledWith("vencidos");
  });

  it("si no se puede contar, los filtros siguen sirviendo sin número", async () => {
    globalThis.fetch = vi.fn(async () => new Response("{}", { status: 500 }));
    render(BandejaLista, { props: { documents: [doc("1")] } });
    await waitFor(() => expect(globalThis.fetch).toHaveBeenCalled());
    expect(screen.getByRole("button", { name: "Vencidos" })).toBeEnabled();
  });
});

describe("BandejaLista — lo que cuesta contar", () => {
  it("no vuelve a pedir el total que la página ya trajo", async () => {
    render(BandejaLista, { props: { documents: [doc("1")], total: 7 } });
    await screen.findByRole("button", { name: "Todos 7" });
    const listas = globalThis.fetch.mock.calls.filter(([u]) => String(u).includes("/documents?"));
    expect(listas).toHaveLength(3);
  });
});

describe("BandejaLista — columna «Vence»", () => {
  const fila = (id) =>
    within(/** @type {HTMLElement} */ (screen.getByText(`2026-DEMO-E-${id}`).closest("tr")));

  it("semáforo y fecha; sin plazo lo dice; cerrado no se da por vencido", () => {
    render(BandejaLista, {
      props: {
        documents: [
          doc("1"),
          doc("2", { due_date: null, deadline: { status: "none", business_days_left: null } }),
          doc("3", { status: "closed" }),
        ],
      },
    });
    expect(screen.getByRole("columnheader", { name: "Vence" })).toBeInTheDocument();
    expect(fila("1").getByTestId("semaforo")).toHaveTextContent("Vencido · hace 3 días hábiles");
    expect(fila("1").getByText("18 dic 2026")).toBeInTheDocument();
    expect(fila("2").getByText("Sin plazo")).toBeInTheDocument();
    expect(fila("3").queryByTestId("semaforo")).toBeNull();
    expect(fila("3").getByText("18 dic 2026")).toBeInTheDocument();
  });
});
