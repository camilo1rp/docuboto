// Docuboto — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
// Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
// Contacto: aurigadl@gmail.com
//
// Software libre: este archivo se distribuye bajo la Licencia Pública General
// Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
// conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
// SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.

/**
 * radicacion-errores.test.js — El formulario vacío se corrige solo con teclado
 * (CR-001 UI-06): cada obligatorio se anuncia, cada error vive junto a su campo
 * y el foco va al primero.
 */
import { afterEach, describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen } from "@testing-library/svelte";
import Pagina from "./+page.svelte";

vi.mock("altcha/altcha.css", () => ({}));
vi.mock("altcha/external", () => ({}));
vi.mock("altcha/i18n/es-419", () => ({}));
vi.mock("altcha/worker?worker", () => ({ default: class {} }));

const datos = {
  tenantPortal: "demo",
  tipos: [{ code: "DP-GEN", nombre: "Derecho de petición" }],
  habilitada: true,
  politica: { publicada: true, verificable: true, version: "2026-03", url: "" },
};
const enviar = () => fireEvent.submit(document.querySelector("form"));
const campo = (id) => document.getElementById(id);

afterEach(() => vi.restoreAllMocks());

describe("/radicacion — errores por campo", () => {
  it("marca los obligatorios con `required` y con texto", () => {
    render(Pagina, { data: datos });
    for (const id of ["tipo", "asunto", "descripcion", "nombre"]) {
      expect(campo(id).required, id).toBe(true);
      expect(campo(id).previousElementSibling, id).toHaveTextContent("(obligatorio)");
    }
    expect(campo("email").required).toBe(false);
  });

  it("vacío: un error junto a cada campo, enlazado, y foco en el primero", async () => {
    const f = vi.fn();
    vi.stubGlobal("fetch", f);
    render(Pagina, { data: datos });
    await enviar();

    for (const id of ["asunto", "descripcion", "nombre", "acepta-tratamiento"]) {
      expect(campo(id), id).toHaveAttribute("aria-invalid", "true");
      expect(campo(id).getAttribute("aria-describedby").split(" "), id).toContain(`${id}-error`);
      expect(campo(`${id}-error`).textContent.trim(), id).not.toBe("");
    }
    expect(campo("tipo")).toHaveAttribute("aria-invalid", "false");
    await vi.waitFor(() => expect(document.activeElement).toBe(campo("asunto")));
    expect(screen.getByRole("alert")).toHaveTextContent("Hay 4 campos por corregir");
    expect(f).not.toHaveBeenCalled();
  });

  it("al corregir un campo se quita solo su error", async () => {
    render(Pagina, { data: datos });
    await enviar();
    await fireEvent.input(campo("asunto"), { target: { value: "Solicitud" } });
    expect(campo("asunto")).toHaveAttribute("aria-invalid", "false");
    expect(campo("asunto-error")).toBeNull();
    expect(campo("nombre")).toHaveAttribute("aria-invalid", "true");
  });

  it("identificarse sin medio de respuesta marca el correo; un teléfono lo resuelve", async () => {
    render(Pagina, { data: datos });
    await fireEvent.input(campo("identificacion"), { target: { value: "123" } });
    await enviar();
    expect(campo("email-error")).toHaveTextContent(/al menos un medio/i);
    await fireEvent.input(campo("telefono"), { target: { value: "3001234567" } });
    expect(campo("email-error")).toBeNull();
  });

  it("un correo con otra forma se dice en la página", async () => {
    render(Pagina, { data: datos });
    await fireEvent.input(campo("email"), { target: { value: "ana" } });
    await enviar();
    expect(campo("email-error")).toHaveTextContent(/nombre@dominio/);
  });

  it("autocompleta los datos de contacto y tiene un contenido principal al que saltar", () => {
    render(Pagina, { data: datos });
    expect(campo("nombre").autocomplete).toBe("name");
    expect(campo("email").autocomplete).toBe("email");
    expect(campo("telefono").autocomplete).toBe("tel");
    expect(campo("direccion").autocomplete).toBe("street-address");
    expect(screen.getByRole("main").id).toBe("contenido");
    expect(screen.getByRole("link", { name: /saltar al contenido/i })).toHaveAttribute(
      "href",
      "#contenido",
    );
  });

  it("el texto de la autorización conserva los espacios entre sus partes", () => {
    render(Pagina, {
      data: { ...datos, politica: { ...datos.politica, url: "https://entidad.example/p" } },
    });
    const texto = campo("acepta-tratamiento").closest("label").textContent.replace(/\s+/g, " ");
    expect(texto).toContain("de 2012 y a su política de tratamiento de datos (versión 2026-03).");
  });
});
