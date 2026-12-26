// Docuboto — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
// Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
// Contacto: aurigadl@gmail.com
//
// Software libre: este archivo se distribuye bajo la Licencia Pública General
// Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
// conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
// SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.

import { describe, expect, it } from "vitest";
import { render, screen } from "@testing-library/svelte";
import PorDecidir from "./PorDecidir.svelte";

const grupo = (items = [], total = items.length, error = null) => ({ items, total, error });
const firma = (id, rol) => ({
  solicitud_id: id,
  rol,
  titulo: `Oficio ${id}`,
  created_at: "2026-12-20T15:00:00Z",
});
const vencido = {
  id: "r-1",
  tracking_number: "2026-DEMO-E-000004",
  subject: "Petición",
  due_date: "2026-12-18",
  deadline: { status: "red", business_days_left: -4 },
};
const pintar = (cambios) =>
  render(PorDecidir, {
    props: {
      datos: {
        dependencia: { codigo: 902, nombre: "Oficina Jurídica" },
        firmas: grupo(),
        vencidos: grupo(),
        porVencer: 0,
        ...cambios,
      },
    },
  });

describe("PorDecidir", () => {
  it("cada fila lleva a donde se resuelve y dice qué acto pide", () => {
    pintar({
      firmas: grupo([firma("a", "firma"), firma("b", "visto_bueno")]),
      vencidos: grupo([vencido]),
    });
    expect(screen.getByRole("link", { name: /Oficio a\s+Firma/ })).toHaveAttribute(
      "href",
      "/firmas?solicitud=a",
    );
    expect(screen.getByRole("link", { name: /Oficio b\s+Visto bueno/ })).toBeInTheDocument();
    expect(screen.getByRole("link", { name: /2026-DEMO-E-000004/ })).toHaveAttribute(
      "href",
      "/bandeja?radicado=r-1",
    );
    expect(screen.getByText("Vencido · hace 4 días hábiles")).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "Vencidos en Oficina Jurídica" })).toBeTruthy();
  });

  it("sin nada por decidir no deja un bloque vacío", () => {
    pintar();
    expect(screen.queryByText("Por decidir")).toBeNull();
  });

  it("un grupo vacío no se pinta junto al que sí tiene", () => {
    pintar({ vencidos: grupo([vencido]) });
    expect(screen.queryByText("Firmas y vistos buenos")).toBeNull();
  });

  it("dice cuántos hay cuando no caben todos", () => {
    pintar({ firmas: grupo([firma("a", "firma")], 12), vencidos: grupo([vencido], 9) });
    expect(screen.getByRole("link", { name: "Ver las 12 firmas" })).toHaveAttribute(
      "href",
      "/firmas",
    );
    expect(screen.getByText("Se muestran los 1 más antiguos de 9.")).toBeInTheDocument();
  });

  it("un fallo se dice: no se confunde con no tener nada", () => {
    pintar({ firmas: grupo([], 0, "Intente de nuevo.") });
    expect(screen.getByText(/No se pudieron cargar sus firmas/)).toBeInTheDocument();
  });
});
