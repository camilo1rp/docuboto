// Docuboto — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
// Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
// Contacto: aurigadl@gmail.com
//
// Software libre: este archivo se distribuye bajo la Licencia Pública General
// Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
// conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
// SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.

/**
 * HojaRuta.test.js — trazabilidad de flujo de un radicado (E05 §Fase 1).
 *
 * Cubre: render del timeline combinado (history+events), estado vacío,
 * y que el fallo de UNO de los tres endpoints (Promise.allSettled) no tumbe
 * el resto ni deje el componente en blanco.
 */
import { describe, it, expect, afterEach, vi } from "vitest";
import { render, screen, waitFor } from "@testing-library/svelte";
import { readable } from "svelte/store";
import { NOMBRES_DEPENDENCIA_KEY } from "$lib/stores/dependencias.js";
import HojaRuta from "./HojaRuta.svelte";

const RAD_ID = "11111111-1111-1111-1111-111111111111";

function jsonResponse(body, status = 200) {
  return new Response(JSON.stringify(body), { status });
}

afterEach(() => {
  vi.restoreAllMocks();
});

describe("HojaRuta", () => {
  it("combina history + events en un timeline y distingue el paso actual (aria-current='step')", async () => {
    const originalFetch = globalThis.fetch;
    globalThis.fetch = vi.fn(async (input) => {
      const path = String(input);
      if (path.endsWith("/history")) {
        return jsonResponse({
          radicado_id: RAD_ID,
          tracking_number: "2026-ICETEX-E-000001",
          steps: [
            {
              id: "step-1",
              action: "assign",
              to_dept: "Recepción",
              from_dept: null,
              status: "completed",
              created_at: "2026-01-01T10:00:00Z",
              notes: null,
            },
            {
              id: "step-2",
              action: "transfer",
              to_dept: "Jurídica",
              from_dept: "Recepción",
              status: "active",
              created_at: "2026-01-02T10:00:00Z",
              notes: "Revisión legal",
            },
          ],
        });
      }
      if (path.endsWith("/events")) {
        return jsonResponse([]);
      }
      if (path.endsWith("/current")) {
        return jsonResponse({ id: "step-2", to_dept: "Jurídica", status: "active" });
      }
      throw new Error(`unexpected fetch: ${path}`);
    });

    try {
      render(HojaRuta, { props: { radicadoId: RAD_ID } });

      await waitFor(() =>
        screen.getByText("Jurídica", { selector: ".op-hoja-ruta__current-dept" }),
      );

      // Timeline: ambos pasos presentes.
      expect(screen.getByText("Asignación")).toBeInTheDocument();
      expect(screen.getByText("Traslado")).toBeInTheDocument();

      // Paso actual marcado por texto/icono, no solo color (A11y).
      expect(screen.getByText("Paso actual")).toBeInTheDocument();
      const currentItem = document.querySelector('[aria-current="step"]');
      expect(currentItem).not.toBeNull();

      // Timeline es una lista semántica <ol>.
      expect(document.querySelector("ol.op-hoja-ruta__timeline")).not.toBeNull();

      // Número de radicado en fuente monoespaciada.
      expect(screen.getByText("2026-ICETEX-E-000001")).toHaveClass("tracking-number");

      // Las tres lecturas van a la app por el proxy BFF único (ADR-056).
      expect(globalThis.fetch.mock.calls.map(([u]) => String(u)).sort()).toEqual([
        `/api/v1/workflows/${RAD_ID}/current`,
        `/api/v1/workflows/${RAD_ID}/events`,
        `/api/v1/workflows/${RAD_ID}/history`,
      ]);
    } finally {
      globalThis.fetch = originalFetch;
    }
  });

  it("estado vacío: sin pasos ni eventos, sin paso activo, muestra EmptyState (no revienta)", async () => {
    const originalFetch = globalThis.fetch;
    globalThis.fetch = vi.fn(async (input) => {
      const path = String(input);
      if (path.endsWith("/history")) {
        return jsonResponse({ radicado_id: RAD_ID, tracking_number: "x", steps: [] });
      }
      if (path.endsWith("/events")) {
        return jsonResponse([]);
      }
      if (path.endsWith("/current")) {
        return jsonResponse({ error: "no_active_step", detail: "...", status: 404 }, 404);
      }
      throw new Error(`unexpected fetch: ${path}`);
    });

    try {
      render(HojaRuta, { props: { radicadoId: RAD_ID } });

      await waitFor(() => screen.getByText("Sin paso activo"));
      expect(screen.getByText("Sin movimientos registrados")).toBeInTheDocument();
    } finally {
      globalThis.fetch = originalFetch;
    }
  });

  it("no_active_step ANIDADO bajo `detail` también es «Sin paso activo», no un fallo", async () => {
    // Esta es la forma REAL que devuelve la API. El formato de error del
    // proyecto es `{error, detail, status}`, pero cuando lo levanta un
    // `HTTPException` de FastAPI llega envuelto una vez más, bajo `detail`.
    //
    // El test de arriba usaba la forma PLANA, que es la que el componente
    // esperaba: mockeaba la suposición en vez de la respuesta, así que pasaba
    // en verde mientras un radicado recién radicado —sin flujo todavía, algo
    // perfectamente normal— mostraba «No se pudo cargar el paso actual» en la
    // bandeja. Encontrado navegando, no aquí.
    const originalFetch = globalThis.fetch;
    globalThis.fetch = vi.fn(async (input) => {
      const path = String(input);
      if (path.endsWith("/history")) {
        return jsonResponse({ radicado_id: RAD_ID, tracking_number: "", steps: [] });
      }
      if (path.endsWith("/events")) {
        return jsonResponse([]);
      }
      if (path.endsWith("/current")) {
        return jsonResponse(
          {
            detail: {
              error: "no_active_step",
              detail: "El radicado no tiene ningún paso de flujo activo",
              status: 404,
            },
          },
          404,
        );
      }
      throw new Error(`unexpected fetch: ${path}`);
    });

    try {
      render(HojaRuta, { props: { radicadoId: RAD_ID } });

      await waitFor(() => screen.getByText("Sin paso activo"));
      // La aserción que discrimina: NO se avisa de un fallo que no hubo.
      expect(screen.queryByText(/No se pudo cargar el paso actual/i)).toBeNull();
    } finally {
      globalThis.fetch = originalFetch;
    }
  });

  it("un endpoint caído (events falla) no tumba el resto: history se muestra igual y se avisa del error", async () => {
    const originalFetch = globalThis.fetch;
    globalThis.fetch = vi.fn(async (input) => {
      const path = String(input);
      if (path.endsWith("/history")) {
        return jsonResponse({
          radicado_id: RAD_ID,
          tracking_number: "2026-ICETEX-E-000001",
          steps: [
            {
              id: "step-1",
              action: "assign",
              to_dept: "Recepción",
              from_dept: null,
              status: "completed",
              created_at: "2026-01-01T10:00:00Z",
              notes: null,
            },
          ],
        });
      }
      if (path.endsWith("/events")) {
        return jsonResponse({ error: "connection_error", detail: "caído" }, 503);
      }
      if (path.endsWith("/current")) {
        return jsonResponse({ error: "no_active_step" }, 404);
      }
      throw new Error(`unexpected fetch: ${path}`);
    });

    try {
      render(HojaRuta, { props: { radicadoId: RAD_ID } });

      // El paso de history sigue visible pese al fallo de events.
      await waitFor(() => screen.getByText("Asignación"));
      // Se avisa explícitamente qué parte falló (no se finge vacío).
      expect(screen.getByText("No se pudieron cargar los eventos de trámite.")).toBeInTheDocument();
    } finally {
      globalThis.fetch = originalFetch;
    }
  });

  it("residuo (revisión UX): si history Y events fallan, NO afirma 'sin trazabilidad' además de los errores", async () => {
    const originalFetch = globalThis.fetch;
    globalThis.fetch = vi.fn(async (input) => {
      const path = String(input);
      if (path.endsWith("/history")) {
        return jsonResponse({ error: "connection_error", detail: "caído" }, 503);
      }
      if (path.endsWith("/events")) {
        return jsonResponse({ error: "connection_error", detail: "caído" }, 503);
      }
      if (path.endsWith("/current")) {
        return jsonResponse({ error: "no_active_step" }, 404);
      }
      throw new Error(`unexpected fetch: ${path}`);
    });

    try {
      render(HojaRuta, { props: { radicadoId: RAD_ID } });

      await waitFor(() =>
        expect(screen.getByText("No se pudo cargar el historial de pasos.")).toBeInTheDocument(),
      );
      expect(screen.getByText("No se pudieron cargar los eventos de trámite.")).toBeInTheDocument();
      // No se finge que "no hay trazabilidad" cuando en realidad no se pudo saber.
      expect(screen.queryByText("Sin movimientos registrados")).toBeNull();
    } finally {
      globalThis.fetch = originalFetch;
    }
  });

  it("mapea tipo_tx del catálogo (no códigos crudos) — A9, revisión UX", async () => {
    const originalFetch = globalThis.fetch;
    globalThis.fetch = vi.fn(async (input) => {
      const path = String(input);
      if (path.endsWith("/history")) {
        return jsonResponse({ radicado_id: RAD_ID, tracking_number: "x", steps: [] });
      }
      if (path.endsWith("/events")) {
        return jsonResponse([
          {
            id: "evt-1",
            tipo_tx: "marcar_leido",
            comentario: null,
            to_dept: "Jurídica",
            from_dept: null,
            ts: "2026-01-03T10:00:00Z",
          },
        ]);
      }
      if (path.endsWith("/current")) {
        return jsonResponse({ error: "no_active_step" }, 404);
      }
      throw new Error(`unexpected fetch: ${path}`);
    });

    try {
      render(HojaRuta, { props: { radicadoId: RAD_ID } });

      await waitFor(() => screen.getByText("Marcar como leído"));
      expect(screen.queryByText("marcar_leido")).toBeNull();
    } finally {
      globalThis.fetch = originalFetch;
    }
  });
});

describe("HojaRuta — la dependencia se muestra por nombre actual (ADR-032)", () => {
  it("la instantánea del paso se conserva y, si la dependencia se renombró, añade «(hoy: …)»", async () => {
    const originalFetch = globalThis.fetch;
    const context = new Map([
      [NOMBRES_DEPENDENCIA_KEY, readable(new Map([[7, "Gestión Jurídica"]]))],
    ]);
    globalThis.fetch = vi.fn(async (input) => {
      const path = String(input);
      if (path.endsWith("/history")) {
        return jsonResponse({
          radicado_id: RAD_ID,
          tracking_number: "2026-ICETEX-E-000001",
          steps: [
            {
              id: "step-1",
              action: "assign",
              to_dept: "Jurídica",
              to_dept_code: 7,
              from_dept: null,
              status: "completed",
              created_at: "2026-01-01T10:00:00Z",
              notes: null,
            },
          ],
        });
      }
      if (path.endsWith("/events")) return jsonResponse([]);
      if (path.endsWith("/current")) {
        return jsonResponse({
          id: "step-9",
          to_dept: "Jurídica",
          to_dept_code: 7,
          status: "pending",
        });
      }
      throw new Error(`unexpected fetch: ${path}`);
    });
    try {
      render(HojaRuta, { props: { radicadoId: RAD_ID }, context });
      // Ubicación actual: nombre vigente.
      await waitFor(() =>
        screen.getByText("Gestión Jurídica", { selector: ".op-hoja-ruta__current-dept" }),
      );
      // Historial: instantánea intacta + nombre de hoy.
      expect(screen.getByText("Jurídica", { selector: ".op-hoja-ruta__meta span" })).toBeTruthy();
      expect(screen.getByText("(hoy: Gestión Jurídica)")).toBeTruthy();
    } finally {
      globalThis.fetch = originalFetch;
    }
  });

  it("instantánea nula pero con código: se pinta el nombre actual del catálogo", async () => {
    const originalFetch = globalThis.fetch;
    const context = new Map([
      [NOMBRES_DEPENDENCIA_KEY, readable(new Map([[7, "Gestión Jurídica"]]))],
    ]);
    globalThis.fetch = vi.fn(async (input) => {
      const path = String(input);
      if (path.endsWith("/history")) {
        return jsonResponse({
          radicado_id: RAD_ID,
          tracking_number: "2026-ICETEX-E-000001",
          steps: [
            {
              id: "step-1",
              action: "assign",
              to_dept: null,
              to_dept_code: 7,
              from_dept: null,
              from_dept_code: 7,
              status: "completed",
              created_at: "2026-01-01T10:00:00Z",
              notes: null,
            },
          ],
        });
      }
      if (path.endsWith("/events")) return jsonResponse([]);
      if (path.endsWith("/current")) return jsonResponse(null, 404);
      throw new Error(`unexpected fetch: ${path}`);
    });
    try {
      render(HojaRuta, { props: { radicadoId: RAD_ID }, context });
      await waitFor(() =>
        expect(
          screen.getAllByText("Gestión Jurídica", { selector: ".op-hoja-ruta__meta span" }).length,
        ).toBe(2),
      );
    } finally {
      globalThis.fetch = originalFetch;
    }
  });
});
