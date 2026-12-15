// Docuboto — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
// Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
// Contacto: aurigadl@gmail.com
//
// Software libre: este archivo se distribuye bajo la Licencia Pública General
// Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
// conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
// SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.

/**
 * ValoracionTvdModal.test.js — La valoración de la TVD va por el proxy BFF único
 * (ADR-056) y lee la selección pendiente como la devuelve la app: la página como
 * lista y el total en `X-Total-Count`.
 */
import { describe, it, expect, afterEach, vi } from "vitest";
import { render, screen, waitFor } from "@testing-library/svelte";
import ValoracionTvdModal from "./ValoracionTvdModal.svelte";

const ITEM = { id: "tvd-1", code: "TVD-001", estado: "aprobada", disposition: "S" };

const ESTADO = {
  trd_serie_id: "tvd-1",
  valoracion: {
    valoracion_id: "v-1",
    trd_serie_id: "tvd-1",
    disposicion: "S",
    acta_comite: "Acta 3",
    fecha_acta: "2026-05-01",
    fundamento: "Valor histórico del fondo para la memoria institucional",
    metodo_muestreo: "Aleatorio simple del 10 %",
    decidida_por: "u-1",
    decidida_at: "2026-05-02T10:00:00Z",
  },
  pendientes: 0,
  aplicadas: 0,
  agotadas: 0,
  seleccion_pendiente: 3,
};

afterEach(() => vi.restoreAllMocks());

describe("ValoracionTvdModal", () => {
  it("consulta la app y pinta la página de selección con el total de la cabecera", async () => {
    globalThis.fetch = vi.fn(async (url) =>
      String(url).includes("seleccion-pendiente")
        ? new Response(
            JSON.stringify([
              { expediente_id: "e-1", expediente_code: "EXP-1" },
              { expediente_id: "e-2", expediente_code: "EXP-2" },
            ]),
            { status: 200, headers: { "X-Total-Count": "3" } },
          )
        : new Response(JSON.stringify(ESTADO), { status: 200 }),
    );
    render(ValoracionTvdModal, { props: { open: true, item: ITEM, canWrite: true } });

    expect(await screen.findByText("EXP-2")).toBeInTheDocument();
    expect(screen.getByText(/Se muestran 2 de 3/)).toBeInTheDocument();
    const urls = globalThis.fetch.mock.calls.map(([u]) => String(u));
    expect(urls).toEqual([
      "/api/v1/tvd/tvd-1/valoracion",
      "/api/v1/tvd/tvd-1/valoracion/seleccion-pendiente?size=50",
    ]);
  });

  it("sin nivel de escritura no pide la cola de selección", async () => {
    globalThis.fetch = vi.fn(async () => new Response(JSON.stringify(ESTADO), { status: 200 }));
    render(ValoracionTvdModal, { props: { open: true, item: ITEM, canWrite: false } });
    await waitFor(() => expect(globalThis.fetch).toHaveBeenCalledTimes(1));
    expect(await screen.findByText(/Acta 3/)).toBeInTheDocument();
    expect(globalThis.fetch.mock.calls[0][0]).toBe("/api/v1/tvd/tvd-1/valoracion");
  });
});
