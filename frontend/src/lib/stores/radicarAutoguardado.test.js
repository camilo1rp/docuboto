// Docuboto — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
// Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
// Contacto: aurigadl@gmail.com
//
// Software libre: este archivo se distribuye bajo la Licencia Pública General
// Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
// conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
// SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { valoresIniciales } from "$lib/stores/radicarForm.js";
import { ESPERA_MS, crearAutoguardado, tieneContenido } from "./radicarAutoguardado.js";

/** @returns {any} */
const form = (f = {}) => ({ ...valoresIniciales(), docType: "E", ...f });
const CLAVE = "radicar:u-1:silvania";
const crear = (extra = {}) => crearAutoguardado({ usuario: "u-1", entidad: "silvania", ...extra });

beforeEach(() => {
  vi.useFakeTimers();
  sessionStorage.clear();
});
afterEach(() => vi.useRealTimers());

describe("autoguardado de Radicar (UI-28)", () => {
  it("guarda tras dos segundos sin cambios, no antes", () => {
    const g = crear();
    g.programar({ form: form({ subject: "Pet" }), anexos: [] });
    vi.advanceTimersByTime(ESPERA_MS - 1);
    g.programar({ form: form({ subject: "Petición" }), anexos: ["oficio.pdf"] });
    vi.advanceTimersByTime(ESPERA_MS - 1);
    expect(sessionStorage.getItem(CLAVE)).toBeNull();
    vi.advanceTimersByTime(1);
    expect(crear().leer()).toEqual({ form: form({ subject: "Petición" }), anexos: ["oficio.pdf"] });
  });

  it("borrar cancela lo programado: al radicar no queda nada", () => {
    const g = crear();
    g.programar({ form: form({ subject: "Petición" }), anexos: [] });
    g.borrar();
    vi.advanceTimersByTime(ESPERA_MS * 2);
    expect(crear().leer()).toBeNull();
  });

  it("un formulario vacío no pisa lo que dejó la visita anterior", () => {
    const antes = crear();
    antes.programar({ form: form({ subject: "Petición" }), anexos: [] });
    antes.guardarYa();
    const g = crear();
    g.programar({ form: form(), anexos: [] });
    vi.advanceTimersByTime(ESPERA_MS);
    expect(crear().leer()?.form.subject).toBe("Petición");
  });

  it("no ofrece lo de otra persona, y lo quita de la pestaña", () => {
    sessionStorage.setItem(
      "radicar:u-2:silvania",
      JSON.stringify({ form: form({ subject: "x" }) }),
    );
    sessionStorage.setItem("otra-cosa", "1");
    expect(crear().leer()).toBeNull();
    expect(sessionStorage.getItem("radicar:u-2:silvania")).toBeNull();
    expect(sessionStorage.getItem("otra-cosa")).toBe("1");
  });

  it("un guardado dañado o un almacenamiento prohibido no rompen la página", () => {
    sessionStorage.setItem(CLAVE, "{no es json");
    expect(crear().leer()).toBeNull();
    const prohibido = /** @type {any} */ ({
      setItem() {
        throw new Error("QuotaExceededError");
      },
    });
    const g = crear({ almacen: prohibido });
    g.programar({ form: form({ subject: "x" }), anexos: [] });
    expect(() => g.guardarYa()).not.toThrow();
  });

  it("el tipo y el destino solos no son contenido; el editor vacío tampoco", () => {
    expect(tieneContenido(form({ destDeptCode: "100", observations: "<p></p>" }))).toBe(false);
    expect(tieneContenido(form({ senderName: "Ana" }))).toBe(true);
  });
});
