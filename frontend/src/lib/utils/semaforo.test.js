// Docuboto — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
// Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
// Contacto: aurigadl@gmail.com
//
// Software libre: este archivo se distribuye bajo la Licencia Pública General
// Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
// conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
// SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.

import { describe, it, expect } from "vitest";
import { plazoVigente, porVencimiento } from "./semaforo.js";

const d = (status, business_days_left) => ({ deadline: { status, business_days_left } });

describe("porVencimiento", () => {
  it("lo vencido primero, luego lo que antes vence, y sin plazo al final", () => {
    const pasos = [
      { id: "sin", ...d("none", null) },
      { id: "verde", ...d("green", 9) },
      { id: "suspendido", ...d("paused", null) },
      { id: "hoy", ...d("orange", 0) },
      { id: "recien-vencido", ...d("red", 0) },
      { id: "vencido", ...d("red", -4) },
      { id: "nada" },
    ];
    expect(pasos.sort(porVencimiento).map((p) => p.id)).toEqual([
      "vencido",
      "recien-vencido",
      "hoy",
      "verde",
      "sin",
      "suspendido",
      "nada",
    ]);
  });
});

describe("plazoVigente", () => {
  it("un radicado cerrado o anulado no tiene plazo corriendo", () => {
    const vencido = d("red", -200);
    expect(plazoVigente({ status: "distributed", ...vencido })).toEqual(vencido.deadline);
    expect(plazoVigente({ status: "closed", ...vencido })).toBeNull();
    expect(plazoVigente({ status: "anulado", ...vencido })).toBeNull();
    expect(plazoVigente(null)).toBeNull();
  });
});
