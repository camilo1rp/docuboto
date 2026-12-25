// Docuboto — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
// Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
// Contacto: aurigadl@gmail.com
//
// Software libre: este archivo se distribuye bajo la Licencia Pública General
// Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
// conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
// SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.

import { describe, it, expect } from "vitest";
import { render, screen } from "@testing-library/svelte";
import SemaforoChip from "./SemaforoChip.svelte";
import { SEMAFORO } from "$lib/utils/semaforo.js";

const chip = () => screen.getByTestId("semaforo");

describe("SemaforoChip — los seis estados del ADR-057 §4", () => {
  it.each([
    ["green", 8, "A tiempo · quedan 8 días hábiles", "verde"],
    ["yellow", 4, "Por vencer · quedan 4 días hábiles", "amarillo"],
    ["orange", 1, "Próximo a vencer · queda 1 día hábil", "naranja"],
    ["orange", 0, "Próximo a vencer · quedan 0 días hábiles", "naranja"],
    ["red", -3, "Vencido · hace 3 días hábiles", "rojo"],
    ["red", -1, "Vencido · hace 1 día hábil", "rojo"],
    ["red", 0, "Vencido", "rojo"],
    ["paused", null, "Plazo suspendido", "neutro"],
    ["none", null, "Sin plazo", "neutro"],
  ])("%s con %s días dice «%s»", (status, business_days_left, texto, tono) => {
    render(SemaforoChip, { props: { deadline: { status, business_days_left } } });
    expect(chip().textContent.trim()).toBe(texto);
    expect(chip()).toHaveClass(`semaforo--${tono}`);
    expect(chip().querySelector("i[aria-hidden='true']")).toBeTruthy();
  });

  it("los cuatro colores tienen nombre, icono y tono distintos", () => {
    const colores = ["green", "yellow", "orange", "red"].map((c) => SEMAFORO[c]);
    for (const campo of ["nombre", "icono", "tono"]) {
      expect(new Set(colores.map((c) => c[campo])).size).toBe(4);
    }
  });

  it.each([[null], [undefined], [{ status: "morado", business_days_left: 1 }]])(
    "sin un estado conocido no pinta nada (%o)",
    (deadline) => {
      render(SemaforoChip, { props: { deadline } });
      expect(screen.queryByTestId("semaforo")).toBeNull();
    },
  );
});
