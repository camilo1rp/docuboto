// Docuboto — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
// Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
// Contacto: aurigadl@gmail.com
//
// Software libre: este archivo se distribuye bajo la Licencia Pública General
// Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
// conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
// SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.

/**
 * TcaEditor.test.js — La TCA de una versión de serie (ADR-055 §2): se edita solo en
 * borrador y con nivel 3 (la UI no ofrece lo que el backend negaría), las causales se
 * filtran por nivel sin «por clasificar», y el cuerpo del PUT no lleva lo que no aplica.
 * La validación de verdad es del backend (`tests/archive/test_tca.py`).
 */
import { describe, it, expect, afterEach, vi } from "vitest";
import { fireEvent, render, screen, within } from "@testing-library/svelte";
import TcaEditor from "./TcaEditor.svelte";

const BORRADOR = { id: "s-1", code: "100.2", version: 2, estado: "borrador" };

const CATALOGO = {
  nivel_doble_firma: 3,
  plazo_max_meses: 180,
  causales: [
    {
      codigo: "art18_a_intimidad",
      articulo: "Ley 1712/2014 art. 18",
      literal: "a",
      descripcion: "Intimidad",
      nivel: 3,
      categoria: "clasificada",
      plazo_max_meses: null,
    },
    {
      codigo: "art19_e_debido_proceso",
      articulo: "Ley 1712/2014 art. 19",
      literal: "e",
      descripcion: "Debido proceso",
      nivel: 2,
      categoria: "reservada",
      plazo_max_meses: 180,
    },
    {
      codigo: "por_clasificar",
      articulo: "—",
      literal: "—",
      descripcion: "Pendiente",
      nivel: 3,
      categoria: "clasificada",
      plazo_max_meses: null,
    },
  ],
};

const CLASIFICADA = {
  serie_id: "s-1",
  access_level: 3,
  access_category: "clasificada",
  reserve_cause: {
    code: "art18_a_intimidad",
    article: "Ley 1712/2014 art. 18",
    literal: "a",
    description: "Intimidad",
  },
  legal_norm: "Ley 1581 de 2012 art. 5",
  reserve_term_months: null,
  updated_at: "2026-12-17T10:00:00Z",
};

const json = (body, status = 200) => new Response(JSON.stringify(body), { status });

/** fetch simulado: GET de la TCA devuelve `tca`, el catálogo es CATALOGO, PUT/DELETE ok. */
function servidor(tca) {
  return vi.fn(async (url, init) => {
    const u = String(url);
    if (u.endsWith("/causales-reserva")) return json(CATALOGO);
    if (init?.method === "PUT") return json({ ...CLASIFICADA, ...JSON.parse(init.body) });
    if (init?.method === "DELETE") return new Response(null, { status: 204 });
    return json(tca);
  });
}

async function abrir() {
  await fireEvent.click(screen.getByRole("button", { name: "Acceso" }));
  return screen.findByRole("dialog");
}

afterEach(() => vi.restoreAllMocks());

describe("TcaEditor", () => {
  it("fuera de borrador muestra la TCA y no ofrece guardar ni quitar", async () => {
    globalThis.fetch = servidor(CLASIFICADA);
    render(TcaEditor, { props: { item: { ...BORRADOR, estado: "convalidada" }, canWrite: true } });
    const dialogo = await abrir();
    expect(await within(dialogo).findByText("Clasificada")).toBeInTheDocument();
    expect(within(dialogo).getByText(/abra una nueva versión/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Guardar" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Quitar" })).toBeNull();
    expect(globalThis.fetch.mock.calls[0][0]).toBe("/api/v1/trd/s-1/tca");
  });

  it("sin nivel 3, ni en borrador se edita", async () => {
    globalThis.fetch = servidor(null);
    render(TcaEditor, { props: { item: BORRADOR, canWrite: false } });
    const dialogo = await abrir();
    expect(await within(dialogo).findByText(/no declara control de acceso/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Guardar" })).toBeNull();
  });

  it("en borrador: causales del nivel sin «por clasificar», y la pública no lleva fundamento", async () => {
    globalThis.fetch = servidor(CLASIFICADA);
    render(TcaEditor, { props: { item: BORRADOR, canWrite: true } });
    await abrir();
    const causal = await screen.findByLabelText(/^Causal/);
    const opciones = [...causal.querySelectorAll("option")].map((o) => o.value).filter(Boolean);
    expect(opciones).toEqual(["art18_a_intimidad"]);

    await fireEvent.change(screen.getByLabelText(/^Categoría de acceso/), {
      target: { value: "1" },
    });
    expect(screen.queryByLabelText(/^Causal/)).toBeNull();
    await fireEvent.click(screen.getByRole("button", { name: "Guardar" }));
    const put = globalThis.fetch.mock.calls.find(([, i]) => i?.method === "PUT");
    expect(put[0]).toBe("/api/v1/trd/s-1/tca");
    expect(JSON.parse(put[1].body)).toEqual({
      access_level: 1,
      reserve_cause: null,
      legal_norm: null,
      reserve_term_months: null,
    });
  });

  it("una reservada exige el plazo antes de guardar y lo envía en meses", async () => {
    globalThis.fetch = servidor(null);
    render(TcaEditor, { props: { item: BORRADOR, canWrite: true } });
    await abrir();
    await fireEvent.change(await screen.findByLabelText(/^Categoría de acceso/), {
      target: { value: "2" },
    });
    await fireEvent.change(screen.getByLabelText(/^Causal/), {
      target: { value: "art19_e_debido_proceso" },
    });
    await fireEvent.input(screen.getByLabelText(/^Norma que la sustenta/), {
      target: { value: "Ley 1712 de 2014" },
    });
    expect(screen.getByRole("button", { name: "Guardar" })).toBeDisabled();
    await fireEvent.input(screen.getByLabelText(/^Plazo de reserva/), { target: { value: "18" } });
    await fireEvent.click(screen.getByRole("button", { name: "Guardar" }));
    const put = globalThis.fetch.mock.calls.find(([, i]) => i?.method === "PUT");
    expect(JSON.parse(put[1].body)).toEqual({
      access_level: 2,
      reserve_cause: "art19_e_debido_proceso",
      legal_norm: "Ley 1712 de 2014",
      reserve_term_months: 18,
    });
  });

  it("quitar solo se ofrece si hay TCA, y borra la de esa versión", async () => {
    globalThis.fetch = servidor(CLASIFICADA);
    render(TcaEditor, { props: { item: BORRADOR, canWrite: true } });
    await abrir();
    await fireEvent.click(await screen.findByRole("button", { name: "Quitar" }));
    const del = globalThis.fetch.mock.calls.find(([, i]) => i?.method === "DELETE");
    expect(del[0]).toBe("/api/v1/trd/s-1/tca");
  });
});
