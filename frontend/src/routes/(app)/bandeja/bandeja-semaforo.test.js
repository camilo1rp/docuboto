// Docuboto — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
// Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
// Contacto: aurigadl@gmail.com
//
// Software libre: este archivo se distribuye bajo la Licencia Pública General
// Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
// conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
// SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.

/**
 * El detalle pinta el semáforo del servidor, y tras corregir el vencimiento muestra el
 * nuevo: el color viejo junto a la fecha nueva sería mentira.
 */
import { afterEach, describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen, waitFor, within } from "@testing-library/svelte";
import { clearSession, initSession } from "$lib/stores/auth.js";
import BandejaPage from "./+page.svelte";

const ID = "r-1";
const doc = (due_date, status, business_days_left) => ({
  id: ID,
  tracking_number: "2026-DEMO-E-000001",
  doc_type: "E",
  subject: "Solicitud",
  status: "distributed",
  registered_at: "2026-07-01T10:00:00Z",
  updated_at: "2026-07-01T10:00:00Z",
  due_date,
  deadline: { status, business_days_left },
  metadata: {},
  anexos: [],
});

const original = globalThis.fetch;
afterEach(() => {
  globalThis.fetch = original;
  clearSession();
});

const json = (cuerpo, status = 200) => new Response(JSON.stringify(cuerpo), { status });

describe("/bandeja — semáforo del detalle", () => {
  it("pinta el del servidor y lo renueva al corregir el vencimiento", async () => {
    let actual = doc("2026-07-15", "green", 9);
    globalThis.fetch = vi.fn(async (url) => {
      const u = String(url);
      if (u.endsWith("/due-date")) {
        actual = doc("2026-07-03", "orange", 1);
        return json({ id: ID, tracking_number: actual.tracking_number, due_date: actual.due_date });
      }
      if (u === `/api/v1/documents/${ID}`) return json(actual);
      if (u.startsWith("/api/v1/documents?")) return json([actual]);
      if (u.endsWith("/actores") || u.endsWith("/respuestas")) return json([]);
      return json([], 404);
    });
    initSession({
      sub: "u-1",
      email: "op@demo.local",
      name: "Operadora",
      preferred_username: "operadora",
      roles: [],
      tenant_slug: "demo",
      permissions: ["PERM_DUE_DATE"],
      permission_levels: { PERM_DUE_DATE: 3 },
    });
    render(BandejaPage, {
      props: {
        data: {
          documents: [actual],
          total: 1,
          loadError: null,
          vista: "lista",
          dependencias: [],
          initialFilters: { docType: "", status: "", page: 1 },
        },
      },
    });
    await fireEvent.click(await screen.findByRole("button", { name: /^Ver detalle de radicado/ }));
    const detalle = await waitFor(() => {
      const d = document.querySelector(".doc-detail");
      expect(d).toBeTruthy();
      return within(/** @type {HTMLElement} */ (d));
    });
    expect(detalle.getByTestId("semaforo")).toHaveTextContent("A tiempo · quedan 9 días hábiles");

    await fireEvent.input(screen.getByLabelText("Nueva fecha"), {
      target: { value: "2026-07-03" },
    });
    await fireEvent.input(screen.getByLabelText("Motivo"), {
      target: { value: "El término contado de más se acorta." },
    });
    await fireEvent.click(screen.getByRole("button", { name: "Guardar vencimiento" }));

    await waitFor(() =>
      expect(screen.getByTestId("semaforo")).toHaveTextContent(
        "Próximo a vencer · queda 1 día hábil",
      ),
    );
    expect(screen.getByText("2026-07-03")).toBeInTheDocument();
  });
});
