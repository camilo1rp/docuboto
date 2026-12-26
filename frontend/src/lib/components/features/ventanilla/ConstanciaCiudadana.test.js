// Docuboto — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
// Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
// Contacto: aurigadl@gmail.com
//
// Software libre: este archivo se distribuye bajo la Licencia Pública General
// Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
// conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
// SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen, waitFor } from "@testing-library/svelte";
import ConstanciaCiudadana from "./ConstanciaCiudadana.svelte";

const CODIGO = "bde8e66dbee949b887f904033bb1fc4c";
const acuse = {
  tracking_number: "2026-DEMO-E-000019",
  verification_code: CODIGO,
  dependencia_destino: "Ventanilla Única",
};
const pintar = () =>
  render(ConstanciaCiudadana, {
    props: { acuse, tenant: "demo", asunto: "Poda de árboles", nombre: "Ana Ruiz", anexos: 2 },
  });
const json = (cuerpo, status = 200) => new Response(JSON.stringify(cuerpo), { status });

const original = { fetch: globalThis.fetch, print: window.print };
beforeEach(() => {
  window.print = vi.fn();
});
afterEach(() => {
  globalThis.fetch = original.fetch;
  window.print = original.print;
  vi.unstubAllGlobals();
});

describe("ConstanciaCiudadana (CR-001 UI-18)", () => {
  it("anuncia el resultado y enlaza a la consulta con el código puesto", () => {
    pintar();
    const titulo = screen.getByRole("heading", { level: 1 });
    expect(titulo).toHaveTextContent("Su documento quedó radicado");
    expect(document.activeElement).toBe(titulo);
    expect(screen.getByRole("link", { name: "Consultar mi trámite" })).toHaveAttribute(
      "href",
      `/consulta#codigo=${CODIGO}`,
    );
  });

  it("no promete un correo que la ventanilla no envía", () => {
    pintar();
    expect(screen.getByText(/no se envía por correo/)).toBeInTheDocument();
  });

  it("copia el código y lo dice", async () => {
    const writeText = vi.fn(async () => {});
    vi.stubGlobal("navigator", { clipboard: { writeText } });
    pintar();
    await fireEvent.click(screen.getByRole("button", { name: "Copiar código" }));
    expect(writeText).toHaveBeenCalledWith(CODIGO);
    expect(await screen.findByText("Código copiado.")).toHaveAttribute("role", "status");
  });

  it("sin portapapeles deja el código seleccionado", async () => {
    vi.stubGlobal("navigator", {});
    pintar();
    await fireEvent.click(screen.getByRole("button", { name: "Copiar código" }));
    expect(await screen.findByText(/cópielo a mano/)).toBeInTheDocument();
    expect(String(window.getSelection())).toBe(CODIGO);
  });

  it("imprime con la fecha oficial del servidor, que pide una sola vez", async () => {
    globalThis.fetch = vi.fn(async () =>
      json({ tracking_number: acuse.tracking_number, registered_at: "2026-12-24T15:30:00Z" }),
    );
    pintar();
    expect(globalThis.fetch).not.toHaveBeenCalled();
    const boton = screen.getByRole("button", { name: "Imprimir constancia" });
    await fireEvent.click(boton);
    await waitFor(() => expect(window.print).toHaveBeenCalledOnce());
    expect(screen.getByText("Fecha y hora de radicación")).toBeInTheDocument();
    await fireEvent.click(boton);
    await waitFor(() => expect(window.print).toHaveBeenCalledTimes(2));
    expect(globalThis.fetch).toHaveBeenCalledOnce();
  });

  it.each([
    ["falla la red", () => Promise.reject(new TypeError("red"))],
    ["responde error", async () => json({}, 503)],
    ["es de otro radicado", async () => json({ tracking_number: "otro", registered_at: "2020" })],
  ])("si %s, imprime sin fecha en vez de inventarla", async (_caso, respuesta) => {
    globalThis.fetch = vi.fn(respuesta);
    pintar();
    await fireEvent.click(screen.getByRole("button", { name: "Imprimir constancia" }));
    await waitFor(() => expect(window.print).toHaveBeenCalledOnce());
    expect(screen.queryByText("Fecha y hora de radicación")).toBeNull();
  });

  it("la hoja lleva lo que la persona presentó", () => {
    pintar();
    for (const t of ["Poda de árboles", "Ana Ruiz", "2"]) {
      expect(screen.getByText(t).closest(".constancia__impresa")).toBeTruthy();
    }
  });
});
