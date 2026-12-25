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
import { clearSession, initSession } from "$lib/stores/auth.js";
import BarraAcciones from "./BarraAcciones.svelte";

const YO = "11111111-1111-1111-1111-111111111111";
const doc = { id: "r-1", doc_type: "E", status: "distributed", registered_by: "otro" };
const paso = { id: "p-1", radicado_id: "r-1", status: "pending", assigned_to: YO };

const pintar = (props, events = {}) =>
  render(BarraAcciones, {
    props: {
      doc,
      currentStep: paso,
      hasActiveStep: true,
      umbralDobleFirma: 2,
      canReclasificar: true,
      ...props,
    },
    events,
  });

const principales = () =>
  [...document.querySelectorAll(".op-btn--primary")].map((b) => b.textContent.trim());
const enMas = () => [...document.querySelectorAll(".mas__accion")].map((b) => b.textContent.trim());

beforeEach(() => {
  initSession({
    sub: "s-1",
    user_id: YO,
    email: "op@demo.local",
    name: "Operadora",
    preferred_username: "operadora",
    roles: [],
    tenant_slug: "demo",
    permissions: ["PERM_RADI", "PERM_TRAMITAR", "PERM_SOL_ANULAR"],
    permission_levels: { PERM_RADI: 3, PERM_TRAMITAR: 3 },
  });
});
afterEach(clearSession);

describe("BarraAcciones — una principal y el resto en «Más» (UI-43)", () => {
  it("paso sin recibir: la principal es recibirlo", () => {
    pintar();
    expect(principales()).toEqual(["Marcar en trámite"]);
    expect(enMas()).toEqual(
      expect.arrayContaining(["Finalizar trámite", "Trasladar", "Devolver", "Reclasificar nivel"]),
    );
  });

  it("entrada en trámite a cargo: la principal es responder", () => {
    pintar({ currentStep: { ...paso, status: "in_progress" } });
    expect(principales()).toEqual(["Responder"]);
  });

  it("un interno en trámite: la principal es finalizar", () => {
    pintar({ doc: { ...doc, doc_type: "I" }, currentStep: { ...paso, status: "in_progress" } });
    expect(principales()).toEqual(["Finalizar trámite"]);
  });

  it("a cargo de otra persona: ninguna principal, y «Responder» sin destacar", () => {
    pintar({ currentStep: { ...paso, assigned_to: "otro" } });
    expect(principales()).toEqual([]);
    expect(screen.getByRole("button", { name: "Responder" })).toBeInTheDocument();
    expect(enMas()).not.toContain("Trasladar");
  });

  it("nunca hay más de tres botones a la vista, sin contar «Más»", () => {
    pintar({ doc: { ...doc, status: "in_progress" }, canAnular: true });
    expect(document.querySelectorAll(".op-btn").length).toBeLessThanOrEqual(3);
  });

  it("elegir en «Más» lo cierra y avisa a la página", async () => {
    const devolver = vi.fn();
    pintar({}, { devolver });
    const menu = /** @type {HTMLDetailsElement} */ (document.querySelector("details"));
    menu.open = true;
    await fireEvent.click(screen.getByRole("button", { name: "Devolver" }));
    expect(devolver).toHaveBeenCalledOnce();
    expect(menu.open).toBe(false);
  });

  it("«Trasladar» abre su ventana con las dependencias, y al trasladar avisa a la página", async () => {
    const original = globalThis.fetch;
    globalThis.fetch = vi.fn(async (_url, opciones) =>
      opciones?.method ? new Response("{}") : new Response("[]"),
    );
    const trasladado = vi.fn();
    pintar({ dependencias: [{ value: "7", label: "Jurídica" }] }, { trasladado });
    await fireEvent.click(screen.getByRole("button", { name: "Trasladar" }));
    const destino = await waitFor(() => {
      const el = document.getElementById("traslado-to-dept");
      expect(el).toBeTruthy();
      return /** @type {HTMLSelectElement} */ (el);
    });
    await fireEvent.change(destino, { target: { value: "7" } });
    const ventana = within(/** @type {HTMLElement} */ (destino.closest('[role="dialog"]')));
    await fireEvent.click(ventana.getByRole("button", { name: /^Trasladar/ }));
    await waitFor(() => expect(trasladado).toHaveBeenCalledOnce());
    globalThis.fetch = original;
  });

  it("Escape cierra el menú y no llega al cajón", async () => {
    pintar();
    const menu = /** @type {HTMLDetailsElement} */ (document.querySelector("details"));
    menu.open = true;
    const alDocumento = vi.fn();
    document.addEventListener("keydown", alDocumento);
    await fireEvent.keyDown(screen.getByRole("button", { name: "Devolver" }), { key: "Escape" });
    document.removeEventListener("keydown", alDocumento);
    expect(menu.open).toBe(false);
    expect(alDocumento).not.toHaveBeenCalled();
    expect(document.activeElement).toBe(menu.querySelector("summary"));
  });
});
