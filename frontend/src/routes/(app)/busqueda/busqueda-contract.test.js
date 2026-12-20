// Docuboto — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
// Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
// Contacto: aurigadl@gmail.com
//
// Software libre: este archivo se distribuye bajo la Licencia Pública General
// Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
// conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
// SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.

/**
 * busqueda-contract.test.js — test de contrato de `GET /api/v1/search`.
 *
 * Regresión de un fallo real: tanto el `load` de la pantalla como su paginación
 * normalizaban la respuesta con `data.items ?? data.results`,
 * pero `SearchResponse` (services/document-service/app/schemas/search.py) devuelve
 * `{ query, total, hits, page, size }`. Ninguno de los dos nombres existía, así que
 * la búsqueda caía siempre en `[]` y la pantalla no mostraba NUNCA resultados —
 * incluyendo la búsqueda global del topbar, que navega aquí.
 *
 * Este test fija la forma real del contrato para que el desajuste no vuelva a
 * pasar desapercibido.
 */
import { describe, it, expect, afterEach, vi } from "vitest";
import { render, screen, fireEvent, waitFor } from "@testing-library/svelte";

vi.mock("$app/navigation", () => ({ goto: vi.fn(), invalidateAll: vi.fn() }));
vi.mock("$app/env", () => ({ browser: false, dev: false, building: false }));
vi.mock("$app/state", () => ({
  page: { url: new URL("http://localhost/busqueda") },
  navigating: { to: null },
  updated: { current: false },
}));

const { load: busquedaLoad } = await import("./+page.server.js");
const { default: Busqueda } = await import("./+page.svelte");

const SESSION_LOCALS = {
  accessToken: "tok-abc",
  user: { tenant_slug: "icetex", sub: "33333333-3333-3333-3333-333333333333" },
};

/** Forma REAL de SearchResponse del document-service. */
const SEARCH_RESPONSE = {
  query: "contrato",
  total: 2,
  page: 1,
  size: 20,
  hits: [
    {
      id: "11111111-1111-1111-1111-111111111111",
      tracking_number: "2026-ICETEX-E-000001",
      doc_type: "entrada",
      subject: "Contrato de prestación",
      sender_name: "Juan Pérez",
      sender_entity: null,
      dest_dept: "Jurídica",
      status: "registered",
      registered_at: "2026-01-15T10:30:00Z",
      rank: 0.87,
    },
    {
      id: "22222222-2222-2222-2222-222222222222",
      tracking_number: "2026-ICETEX-S-000002",
      doc_type: "salida",
      subject: "Respuesta a contrato",
      sender_name: null,
      sender_entity: "ICETEX",
      dest_dept: "Financiera",
      status: "closed",
      registered_at: "2026-02-01T08:00:00Z",
      rank: 0.42,
    },
  ],
};

const okResponse = (body) => ({
  ok: true,
  status: 200,
  headers: new Headers(),
  json: async () => body,
});

afterEach(() => {
  vi.restoreAllMocks();
});

/** `data` de la pantalla con una primera página ya cargada y más por pedir. */
function pageData() {
  return {
    tab: "exacta",
    results: [{ ...SEARCH_RESPONSE.hits[0], id: "ya-cargado", tracking_number: "PRIMERA-PAGINA" }],
    total: 40,
    loadError: null,
    dependencias: [],
    initialFilters: {
      q: "contrato",
      docType: "",
      status: "",
      dateFrom: "",
      dateTo: "",
      destDeptCode: "",
      ubicacionDeptCode: "",
      page: 1,
    },
    semanticaResults: null,
    semanticaError: null,
    semanticaInitial: { sq: "", stopk: 5 },
    antecedentesData: null,
    antecedentesError: null,
    antecedentesInitial: { aq: "", atr: "", atopk: 5 },
  };
}

describe("paginación de /busqueda — lee `hits` de GET /api/v1/search", () => {
  it("pide la página al backend por el proxy BFF y pinta sus `hits`", async () => {
    globalThis.fetch = vi.fn(async () => okResponse({ ...SEARCH_RESPONSE, total: 40, page: 2 }));
    render(Busqueda, { data: pageData() });

    await fireEvent.click(screen.getByLabelText("Página siguiente"));

    await waitFor(() => expect(screen.getByText("2026-ICETEX-E-000001")).toBeTruthy());
    expect(screen.queryByText("PRIMERA-PAGINA")).toBeNull();
    const u = new URL(globalThis.fetch.mock.calls[0][0], "http://localhost");
    expect(u.pathname).toBe("/api/v1/search");
    expect(u.searchParams.get("q")).toBe("contrato");
    expect(u.searchParams.get("page")).toBe("2");
  });
});

describe("load de /busqueda — normalización de SearchResponse", () => {
  it("mapea `hits` en la carga SSR inicial", async () => {
    globalThis.fetch = vi.fn(async () => okResponse(SEARCH_RESPONSE));

    // El `load` real lee el token de la cookie httpOnly (D-05) y el usuario del
    // layout padre, no de `locals`.
    const data = await busquedaLoad({
      cookies: { get: () => "tok-abc" },
      parent: async () => ({ user: SESSION_LOCALS.user }),
      url: new URL("http://localhost/busqueda?q=contrato"),
    });

    expect(data.total).toBe(2);
    expect(data.results).toHaveLength(2);
    expect(data.results[0].subject).toBe("Contrato de prestación");
  });
});
