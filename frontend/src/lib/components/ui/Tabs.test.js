// Docuboto — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
// Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
// Contacto: aurigadl@gmail.com
//
// Software libre: este archivo se distribuye bajo la Licencia Pública General
// Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
// conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
// SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.

import { describe, it, expect, vi } from "vitest";
import { render, screen, fireEvent } from "@testing-library/svelte";
import Tabs from "./Tabs.svelte";
import Aviso from "./Aviso.svelte";

const TRES = [
  { id: "a", label: "Uno", icon: "fa-list" },
  { id: "b", label: "Dos" },
  { id: "c", label: "Tres" },
];
const tab = (/** @type {string} */ name) => screen.getByRole("tab", { name });
const activa = () => screen.getByRole("tab", { selected: true }).textContent?.trim();

describe("Tabs", () => {
  it("enlaza cada pestaña con su panel y solo la activa entra en el orden de Tab", () => {
    render(Tabs, { props: { label: "Secciones", tabs: TRES, activa: "a", prefijo: "x-" } });
    expect(screen.getByRole("tablist", { name: "Secciones" })).toBeTruthy();
    expect(tab("Uno").id).toBe("x-tab-a");
    expect(tab("Uno")).toHaveAttribute("aria-controls", "x-panel-a");
    expect(screen.getAllByRole("tab").map((t) => t.tabIndex)).toEqual([0, -1, -1]);
  });

  it("flechas, Inicio y Fin activan y llevan el foco; dan la vuelta", async () => {
    const cambio = vi.fn();
    render(Tabs, {
      props: { tabs: TRES, activa: "a" },
      events: { cambio: (/** @type {CustomEvent} */ e) => cambio(e.detail) },
    });
    for (const [desde, key, hasta] of [
      ["Uno", "ArrowLeft", "Tres"],
      ["Tres", "ArrowRight", "Uno"],
      ["Uno", "End", "Tres"],
      ["Tres", "Home", "Uno"],
    ]) {
      await fireEvent.keyDown(tab(desde), { key });
      expect(activa()).toBe(hasta);
      expect(document.activeElement).toBe(tab(hasta));
    }
    expect(cambio.mock.calls.flat()).toEqual(["c", "a", "c", "a"]);
  });

  it("como enlaces, las flechas mueven el foco sin navegar", async () => {
    const enlaces = TRES.map((t) => ({ ...t, href: `?tab=${t.id}` }));
    render(Tabs, { props: { tabs: enlaces, activa: "a" } });
    expect(tab("Dos")).toHaveAttribute("href", "?tab=b");
    await fireEvent.keyDown(tab("Uno"), { key: "ArrowRight" });
    expect(document.activeElement).toBe(tab("Dos"));
    expect(activa()).toBe("Uno");
  });
});

describe("Aviso", () => {
  it("un error se anuncia; los demás, solo si se pide", () => {
    render(Aviso, { props: { tipo: "error", id: "e" } });
    expect(screen.getByRole("alert").id).toBe("e");
    render(Aviso, { props: { tipo: "advertencia" } });
    expect(screen.queryByRole("status")).toBeNull();
    render(Aviso, { props: { tipo: "exito", role: "status" } });
    expect(screen.getByRole("status")).toBeTruthy();
  });
});
