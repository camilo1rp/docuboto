// Docuboto — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
// Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
// Contacto: aurigadl@gmail.com
//
// Software libre: este archivo se distribuye bajo la Licencia Pública General
// Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
// conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
// SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.

/** consulta-errores.test.js — Error enlazado al código y foco de vuelta (CR-001 UI-06). */
import { describe, expect, it } from "vitest";
import { fireEvent, render, screen } from "@testing-library/svelte";
import Pagina from "./+page.svelte";

describe("/consulta — error en el código", () => {
  it.each(["", "abc"])("con «%s» marca el campo, enlaza el error y enfoca", async (valor) => {
    render(Pagina, { data: { tenantPortal: "demo" } });
    const codigo = screen.getByLabelText("Código de verificación");
    expect(codigo.required).toBe(true);
    await fireEvent.input(codigo, { target: { value: valor } });
    await fireEvent.submit(document.querySelector("form"));
    expect(codigo).toHaveAttribute("aria-invalid", "true");
    expect(codigo.getAttribute("aria-describedby")).toContain(screen.getByRole("alert").id);
    expect(document.activeElement).toBe(codigo);
  });

  it("tiene un contenido principal al que saltar", () => {
    render(Pagina, { data: { tenantPortal: "demo" } });
    expect(screen.getByRole("main").id).toBe("contenido");
  });
});
