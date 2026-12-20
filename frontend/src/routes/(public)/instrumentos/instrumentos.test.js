// Docuboto — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
// Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
// Contacto: aurigadl@gmail.com
//
// Software libre: este archivo se distribuye bajo la Licencia Pública General
// Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
// conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
// SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.

/**
 * Instrumentos archivísticos publicados (ADR-055, PR 2): las cuatro páginas de
 * `(public)/instrumentos` y su lectura común. Sin sesión.
 *
 * Lo que se fija:
 * - sin `PORTAL_TENANT_SLUG` no se llama a nada;
 * - «no publicado» (404) y «no se pudo consultar» (503, red) nunca se confunden;
 * - el `kind` de la página de detalle solo es `trd` o `tvd`, sin llamar a la app;
 * - los códigos van codificados en la URL, y las descargas salen por el proxy único.
 *
 * Qué se publica y qué no lo decide la app (`tests/archive/test_public_instruments.py`).
 */
import { describe, it, expect, vi, beforeEach } from "vitest";
import { render, screen, within } from "@testing-library/svelte";

const cfg = vi.hoisted(() => ({ tenant: "demo" }));

vi.mock("$lib/utils/config.server.js", () => ({
  API_V1: "http://gw/api/v1",
  get PUBLIC_TENANT() {
    return cfg.tenant;
  },
}));

const { fetchPublicInstrument } = await import("$lib/server/publicInstruments.server.js");
const { load: loadIndice } = await import("./+page.server.js");
const { load: loadCcd } = await import("./ccd/+page.server.js");
const { load: loadSerie } = await import("./[kind]/[code]/+page.server.js");
const { load: loadPinar } = await import("./pinar/+page.server.js");
const { load: loadTca } = await import("./tca/+page.server.js");
const { default: PaginaIndice } = await import("./+page.svelte");
const { default: PaginaCcd } = await import("./ccd/+page.svelte");
const { default: PaginaSerie } = await import("./[kind]/[code]/+page.svelte");
const { default: PaginaPinar } = await import("./pinar/+page.svelte");
const { default: PaginaTca } = await import("./tca/+page.svelte");
const { termText } = await import("$lib/utils/publicInstruments.js");

const BASE = "http://gw/api/v1/public/archive/instruments/demo";

const resp = (status, cuerpo = {}) => new Response(JSON.stringify(cuerpo), { status });
const responde = (status, cuerpo) => vi.fn(async () => resp(status, cuerpo));
const red = vi.fn(async () => {
  throw new Error("red");
});

beforeEach(() => {
  cfg.tenant = "demo";
});

describe("fetchPublicInstrument", () => {
  it("control positivo: pide la ruta pública del tenant del portal, sin cabeceras de sesión", async () => {
    const f = responde(200, { ok: 1 });
    expect(await fetchPublicInstrument(f, "/ccd")).toEqual({ status: "ok", data: { ok: 1 } });
    expect(f.mock.calls[0]).toEqual([`${BASE}/ccd`]);
  });

  it("sin tenant de portal no llama a nada", async () => {
    cfg.tenant = "";
    const f = responde(200, {});
    expect(await fetchPublicInstrument(f, "")).toEqual({ status: "unavailable" });
    expect(f).not.toHaveBeenCalled();
  });

  it("404 es «no publicado»; 503 y la red caída son «error», nunca «no publicado»", async () => {
    expect((await fetchPublicInstrument(responde(404), "/pinar")).status).toBe("not_published");
    expect((await fetchPublicInstrument(responde(503), "/pinar")).status).toBe("error");
    expect((await fetchPublicInstrument(red, "/pinar")).status).toBe("error");
  });
});

describe("índice", () => {
  const indice = {
    entity: { name: "Alcaldía de Prueba", acronym: "ADP" },
    generated_at: "2026-12-17T10:00:00Z",
    instruments: [
      { kind: "ccd", code: null, name: "Cuadro", path: "x" },
      {
        kind: "trd",
        code: "100.2",
        name: "Actas",
        version: 2,
        administrative_act: "Acuerdo 3",
        adopted_on: "2026-03-01",
        path: "x",
      },
      {
        kind: "tvd",
        code: "T 1",
        name: "Fondo 1990",
        version: 1,
        administrative_act: null,
        adopted_on: null,
        path: "x",
      },
    ],
  };

  it("load: sin tenant no disponible; un fallo es error explícito, no un índice vacío", async () => {
    cfg.tenant = "";
    expect(await loadIndice({ fetch: responde(200, indice) })).toMatchObject({ disponible: false });
    cfg.tenant = "demo";
    const caido = await loadIndice({ fetch: responde(503) });
    expect(caido.disponible).toBe(true);
    expect(caido.indice).toBeNull();
    expect(caido.loadError).toMatch(/no se pueden consultar/i);
    expect((await loadIndice({ fetch: responde(200, indice) })).indice).toEqual(indice);
  });

  it("enlaza cada serie por su código codificado y descarga el CCD por el proxy único", () => {
    render(PaginaIndice, {
      data: { tenantPortal: "demo", disponible: true, loadError: null, indice },
    });
    expect(screen.getByText(/Alcaldía de Prueba/)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "100.2" })).toHaveAttribute(
      "href",
      "/instrumentos/trd/100.2",
    );
    expect(screen.getByRole("link", { name: "T 1" })).toHaveAttribute(
      "href",
      "/instrumentos/tvd/T%201",
    );
    expect(screen.getByRole("link", { name: /Descargar en CSV/ })).toHaveAttribute(
      "href",
      "/api/v1/public/archive/instruments/demo/ccd.csv",
    );
    expect(screen.getByRole("link", { name: /Descargar en XML/ })).toHaveAttribute(
      "href",
      "/api/v1/public/archive/instruments/demo/ccd.xml",
    );
    expect(screen.getByText(/no tiene, por ahora, un PINAR aprobado/)).toBeInTheDocument();
    expect(screen.queryByRole("link", { name: /Ver el PINAR/ })).toBeNull();
  });

  it("sin instrumentos lo dice; con error lo anuncia y no dice que no haya", () => {
    const vacio = { ...indice, instruments: [] };
    render(PaginaIndice, {
      data: { tenantPortal: "demo", disponible: true, loadError: null, indice: vacio },
    });
    expect(screen.getByText("No hay instrumentos publicados")).toBeInTheDocument();
    document.body.innerHTML = "";
    render(PaginaIndice, {
      data: {
        tenantPortal: "demo",
        disponible: true,
        loadError: "No se pueden consultar",
        indice: null,
      },
    });
    expect(screen.getByRole("alert")).toHaveTextContent("No se pueden consultar");
    expect(screen.queryByText("No hay instrumentos publicados")).toBeNull();
  });
});

describe("cuadro de clasificación", () => {
  const cuadro = {
    fondo: { nombre: "Alcaldía de Prueba", sigla: "ADP" },
    generado_at: "2026-12-17T10:00:00Z",
    avisos: [],
    sin_seccion: [
      {
        code: "900",
        name: "Huérfana",
        version: 1,
        estado: "convalidada",
        motivo: "productora_desconocida",
      },
    ],
    secciones: [
      {
        codigo: 100,
        sigla: "SG",
        nombre: "Secretaría General",
        activo: true,
        nivel: "seccion",
        series: [
          {
            code: "100.2",
            name: "Actas",
            version: 2,
            estado: "convalidada",
            disposition: "CT",
            archivo_gestion_years: 2,
            archivo_central_years: 8,
            subseries: [
              {
                code: "100.2.1",
                name: "Actas de comité",
                version: 1,
                estado: "convalidada",
                disposition: "S",
                archivo_gestion_years: 1,
                archivo_central_years: 4,
              },
            ],
          },
        ],
        subsecciones: [],
      },
    ],
  };

  it("load: 404 si no está publicado, 503 si no se pudo consultar", async () => {
    await expect(loadCcd({ fetch: responde(404) })).rejects.toMatchObject({ status: 404 });
    await expect(loadCcd({ fetch: red })).rejects.toMatchObject({ status: 503 });
    expect(await loadCcd({ fetch: responde(200, cuadro) })).toEqual({ cuadro });
  });

  it("pinta sección, serie y subserie con su retención y disposición en palabras", () => {
    render(PaginaCcd, { data: { tenantPortal: "demo", cuadro } });
    const tabla = screen.getByRole("region", { name: "Cuadro de clasificación documental" });
    const filas = within(tabla).getAllByRole("row").slice(1);
    expect(filas.map((f) => f.cells[0].textContent)).toEqual(["Sección", "Serie", "Subserie"]);
    expect(filas[1]).toHaveTextContent("Conservación total");
    expect(filas[1]).toHaveTextContent("2 años");
    expect(filas[2]).toHaveTextContent("Selección");
    expect(filas[2]).toHaveTextContent("1 año");
    expect(screen.getByText("Huérfana")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: /Descargar en CSV/ })).toHaveAttribute(
      "href",
      "/api/v1/public/archive/instruments/demo/ccd.csv",
    );
  });
});

describe("serie o agrupación", () => {
  const serie = {
    instrument_type: "TVD",
    code: "T 1",
    name: "Fondo 1990",
    description: null,
    version: 1,
    status: "convalidada",
    valid_from: "2026-03-01",
    administrative_act: "Acuerdo 9",
    convalidated_on: "2026-03-01",
    convalidating_body: "Consejo Departamental",
    published_on: null,
    management_years: null,
    central_years: 10,
    disposition: "E",
    fonds_name: "Fondo acumulado 1990",
    earliest_date: "1990-01-01",
    latest_date: "1999-12-31",
    producers: [],
    document_types: [],
    subseries: [],
  };

  it("load: un kind que no es trd ni tvd es 404 sin llamar a la app", async () => {
    const f = responde(200, serie);
    await expect(
      loadSerie({ params: { kind: "pinar", code: "1" }, fetch: f }),
    ).rejects.toMatchObject({ status: 404 });
    await expect(loadSerie({ params: { kind: "ccd", code: "1" }, fetch: f })).rejects.toMatchObject(
      { status: 404 },
    );
    expect(f).not.toHaveBeenCalled();
  });

  it("load: codifica el código, y separa «no publicada» de «no se pudo consultar»", async () => {
    const f = responde(200, serie);
    expect(await loadSerie({ params: { kind: "tvd", code: "T 1/x" }, fetch: f })).toEqual({
      kind: "tvd",
      serie,
    });
    expect(f.mock.calls[0][0]).toBe(`${BASE}/tvd/T%201%2Fx`);
    await expect(
      loadSerie({ params: { kind: "trd", code: "1" }, fetch: responde(404) }),
    ).rejects.toMatchObject({ status: 404 });
    await expect(
      loadSerie({ params: { kind: "trd", code: "1" }, fetch: responde(503) }),
    ).rejects.toMatchObject({ status: 503 });
  });

  it("una TVD muestra su fondo y sus fechas extremas", () => {
    render(PaginaSerie, { data: { kind: "tvd", serie } });
    expect(screen.getByRole("heading", { level: 1 })).toHaveTextContent("T 1 — Fondo 1990");
    expect(screen.getByText("Tabla de valoración documental (TVD)")).toBeInTheDocument();
    expect(screen.getByText("Fondo acumulado 1990")).toBeInTheDocument();
    expect(screen.getByText("01/01/1990 a 31/12/1999")).toBeInTheDocument();
    expect(screen.getByText("Eliminación")).toBeInTheDocument();
    expect(screen.getByText(/no tiene subseries vigentes/)).toBeInTheDocument();
  });
});

describe("PINAR", () => {
  const pinar = {
    version: 2,
    valid_from: "2026-01-01",
    valid_to: "2029-12-31",
    vision: "Archivo al día",
    administrative_act: "Resolución 12 de 2026",
    status: "en_ejecucion",
    approved_at: "2026-01-15T15:00:00Z",
    objectives: [
      { description: "Segundo", order: 2 },
      { description: "Primero", order: 1 },
    ],
    projects: [
      {
        name: "Inventario",
        goal: "100 %",
        indicator: "cajas",
        start_date: "2026-02-01",
        end_date: null,
        status: "en_curso",
        progress_pct: 40,
        objective: "Primero",
      },
    ],
    instruments: [{ kind: "trd", ref: "TRD 2026", description: null }],
  };

  it("load: 404 si no hay PINAR publicado, 503 si no se pudo consultar", async () => {
    await expect(loadPinar({ fetch: responde(404) })).rejects.toMatchObject({ status: 404 });
    await expect(loadPinar({ fetch: responde(503) })).rejects.toMatchObject({ status: 503 });
  });

  it("pinta el estado en palabras, los objetivos en su orden y los proyectos", () => {
    render(PaginaPinar, { data: { pinar } });
    expect(screen.getByText("En ejecución")).toBeInTheDocument();
    const objetivos = screen.getAllByRole("listitem").map((li) => li.textContent?.trim());
    expect(objetivos.slice(0, 2)).toEqual(["Primero", "Segundo"]);
    const tabla = screen.getByRole("region", { name: "Planes y proyectos del PINAR" });
    expect(within(tabla).getByText("Inventario")).toBeInTheDocument();
    expect(within(tabla).getByText("En curso")).toBeInTheDocument();
    expect(within(tabla).getByText("40 %")).toBeInTheDocument();
    expect(screen.getByText(/Tabla de retención documental:/)).toBeInTheDocument();
  });
});

describe("tabla de control de acceso", () => {
  const tca = {
    entity: { name: "Alcaldía de Prueba", acronym: null },
    generated_at: "2026-12-17T10:00:00Z",
    entries: [
      {
        instrument_type: "TRD",
        code: "100.2",
        name: "Historias laborales",
        version: 3,
        parent_code: null,
        access_category: "clasificada",
        cause: {
          code: "art18_a_intimidad",
          article: "Ley 1712/2014 art. 18",
          literal: "a",
          description: "El derecho de toda persona a la intimidad",
        },
        legal_norm: "Ley 1581 de 2012 art. 5",
        reserve_term_months: null,
      },
      {
        instrument_type: "TRD",
        code: "100.3",
        name: "Defensa judicial",
        version: 1,
        parent_code: "100",
        access_category: "reservada",
        cause: {
          code: "art19_e_debido_proceso",
          article: "Ley 1712/2014 art. 19",
          literal: "e",
          description: "El debido proceso",
        },
        legal_norm: "Ley 1712 de 2014",
        reserve_term_months: 18,
      },
    ],
  };

  it("load: pide /tca; 404 si no está publicada, 503 si no se pudo consultar", async () => {
    const f = responde(200, tca);
    expect(await loadTca({ fetch: f })).toEqual({ tca });
    expect(f.mock.calls[0]).toEqual([`${BASE}/tca`]);
    await expect(loadTca({ fetch: responde(404) })).rejects.toMatchObject({ status: 404 });
    await expect(loadTca({ fetch: red })).rejects.toMatchObject({ status: 503 });
  });

  it("pinta la categoría, la causal con su literal, la norma y el plazo en palabras", () => {
    render(PaginaTca, { data: { tca } });
    const tabla = screen.getByRole("region", { name: "Tabla de control de acceso" });
    const [, clasificada, reservada] = within(tabla).getAllByRole("row");
    expect(within(clasificada).getByText("Clasificada")).toBeInTheDocument();
    expect(
      within(clasificada).getByText(/Ley 1712\/2014 art\. 18, literal a: El derecho/),
    ).toBeInTheDocument();
    expect(within(clasificada).getByText("—")).toBeInTheDocument();
    expect(within(reservada).getByText("Reservada")).toBeInTheDocument();
    expect(within(reservada).getByText("Subserie de 100")).toBeInTheDocument();
    expect(within(reservada).getByText("1 año y 6 meses")).toBeInTheDocument();
  });

  it("el índice enlaza la TCA solo si rige una", () => {
    const base = { entity: { name: "E", acronym: null }, generated_at: "x" };
    const { unmount } = render(PaginaIndice, {
      data: {
        disponible: true,
        indice: { ...base, instruments: [{ kind: "tca", code: null, name: "TCA", path: "x" }] },
      },
    });
    expect(screen.getByRole("link", { name: "Ver la tabla de control de acceso" })).toHaveAttribute(
      "href",
      "/instrumentos/tca",
    );
    unmount();
    render(PaginaIndice, {
      data: {
        disponible: true,
        indice: { ...base, instruments: [{ kind: "ccd", code: null, name: "C", path: "x" }] },
      },
    });
    expect(screen.queryByRole("link", { name: /tabla de control de acceso/ })).toBeNull();
    expect(
      screen.getByText(/no tiene, por ahora, una tabla de control de acceso/),
    ).toBeInTheDocument();
  });

  it("termText: meses en años y meses, sin plazo es —", () => {
    expect([termText(null), termText(1), termText(12), termText(18), termText(180)]).toEqual([
      "—",
      "1 mes",
      "1 año",
      "1 año y 6 meses",
      "15 años",
    ]);
  });
});
