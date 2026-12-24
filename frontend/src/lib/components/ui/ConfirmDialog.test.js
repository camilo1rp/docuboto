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
import ConfirmDialog from "./ConfirmDialog.svelte";

/** @param {object} props */
function abrir(props) {
  const confirmar = vi.fn();
  const cerrar = vi.fn();
  render(ConfirmDialog, {
    props: { open: true, titulo: "Título", accion: "Hacerlo", ...props },
    events: {
      confirmar: (/** @type {CustomEvent} */ e) => confirmar(e.detail),
      close: cerrar,
    },
  });
  return { confirmar, cerrar };
}
const boton = () => screen.getByRole("button", { name: "Hacerlo" });

describe("ConfirmDialog", () => {
  it("nivel 2: pide un motivo de 10 caracteres y lleva el foco a él", async () => {
    const { confirmar } = abrir({ nivel: 2 });
    expect(boton().className).toContain("op-btn--primary");
    const motivo = screen.getByLabelText(/^Motivo/);
    await fireEvent.input(motivo, { target: { value: "  corto   " } });
    await fireEvent.click(boton());
    expect(confirmar).not.toHaveBeenCalled();
    expect(screen.getByText("Escriba el motivo (mínimo 10 caracteres).")).toBeTruthy();
    await vi.waitFor(() => expect(document.activeElement).toBe(motivo));
    await fireEvent.input(motivo, { target: { value: "  Motivo suficiente  " } });
    await fireEvent.click(boton());
    expect(confirmar).toHaveBeenCalledWith({ motivo: "Motivo suficiente", identificador: "" });
  });

  it("nivel 3: sin motivo si el acto no lo guarda, y dice que es definitivo", async () => {
    const { confirmar } = abrir({ nivel: 3, definitivo: true });
    expect(screen.queryByRole("textbox")).toBeNull();
    expect(screen.queryByRole("checkbox")).toBeNull();
    expect(screen.getByText("Definitivo.")).toBeTruthy();
    expect(boton().className).toContain("op-btn--danger");
    await fireEvent.click(boton());
    expect(confirmar).toHaveBeenCalledTimes(1);
  });

  it("nivel 4: solo el identificador exacto lo habilita", async () => {
    const { confirmar } = abrir({ nivel: 4, identificador: "LOTE-1" });
    const campo = screen.getByLabelText(/Escriba LOTE-1 para confirmar/);
    expect(boton()).toBeDisabled();
    await fireEvent.input(campo, { target: { value: "lote-1" } });
    expect(boton()).toBeDisabled();
    await fireEvent.input(campo, { target: { value: " LOTE-1 " } });
    await fireEvent.click(boton());
    expect(confirmar).toHaveBeenCalledWith({ motivo: "", identificador: "LOTE-1" });
  });

  it("nivel 4 sin identificador no se puede confirmar con el campo vacío", () => {
    abrir({ nivel: 4, identificador: "" });
    expect(boton()).toBeDisabled();
  });

  it("con el acto en curso no se cierra ni se repite", async () => {
    const { confirmar, cerrar } = abrir({ cargando: true });
    await fireEvent.keyDown(document, { key: "Escape" });
    await fireEvent.click(screen.getByRole("button", { name: "Cancelar" }));
    expect(cerrar).not.toHaveBeenCalled();
    expect(confirmar).not.toHaveBeenCalled();
  });

  it("dice lo que respondió el servidor y se vacía al reabrir", async () => {
    const { rerender } = render(ConfirmDialog, {
      props: { open: true, titulo: "T", accion: "Hacerlo", nivel: 2, error: "No se pudo." },
    });
    expect(screen.getByRole("alert").textContent).toBe("No se pudo.");
    await fireEvent.input(screen.getByLabelText(/^Motivo/), { target: { value: "algo" } });
    await rerender({ open: false });
    await rerender({ open: true });
    expect(/** @type {HTMLTextAreaElement} */ (screen.getByLabelText(/^Motivo/)).value).toBe("");
  });
});
