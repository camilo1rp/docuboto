// Docuboto — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
// Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
// Contacto: aurigadl@gmail.com
//
// Software libre: este archivo se distribuye bajo la Licencia Pública General
// Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
// conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
// SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.

import { describe, it, expect, vi } from "vitest";
import {
  consultaLista,
  contarPorVence,
  filtroVence,
  hoyEnColombia,
  limiteDePronto,
  limiteDeProntoGuardado,
  rangoDeVence,
  sumarDias,
  urlDeLista,
} from "./listaBandeja.js";

const HOY = "2026-12-23"; // miércoles
const json = (cuerpo, status = 200, headers = {}) =>
  new Response(JSON.stringify(cuerpo), { status, headers });

describe("fechas", () => {
  it("hoy es el día de Colombia, no el de UTC", () => {
    expect(hoyEnColombia(new Date("2026-12-24T03:00:00Z"))).toBe("2026-12-23");
    expect(hoyEnColombia(new Date("2026-12-24T05:00:00Z"))).toBe("2026-12-24");
  });

  it("suma días cruzando mes y año", () => {
    expect(sumarDias("2026-12-31", 1)).toBe("2027-01-01");
    expect(sumarDias("2027-03-01", -1)).toBe("2027-02-28");
  });
});

describe("rangoDeVence", () => {
  it("vencidos termina ayer: lo que vence hoy todavía no venció", () => {
    expect(rangoDeVence("vencidos", HOY)).toEqual({ due_to: "2026-12-22" });
  });

  it("esta semana va de hoy al domingo, y un domingo es solo ese día", () => {
    expect(rangoDeVence("semana", HOY)).toEqual({ due_from: HOY, due_to: "2026-12-27" });
    const domingo = "2026-12-27";
    expect(rangoDeVence("semana", domingo)).toEqual({ due_from: domingo, due_to: domingo });
  });

  it("pronto usa el límite del servidor, y todos no acota", () => {
    const limite = "2026-12-31";
    expect(rangoDeVence("pronto", HOY, limite)).toEqual({ due_from: HOY, due_to: limite });
    expect(rangoDeVence("", HOY)).toEqual({});
  });
});

describe("limiteDePronto", () => {
  it("es la víspera del día hábil que sigue al umbral de la entidad", async () => {
    const pedir = vi.fn(async (ruta) =>
      ruta.startsWith("/config")
        ? json({ key: "deadline_thresholds", value: { yellow: 8, orange: 2 } })
        : json({ from_date: HOY, business_days: 9, due_date: "2027-01-08" }),
    );
    expect(await limiteDePronto(pedir, HOY)).toBe("2027-01-07");
    expect(pedir).toHaveBeenLastCalledWith(`/business-days/calculate?from=${HOY}&days=9`);
  });

  it("sin el parámetro rige el del procedimiento, 5", async () => {
    const pedir = vi.fn(async (ruta) =>
      ruta.startsWith("/config") ? json({}, 404) : json({ due_date: "2027-01-04" }),
    );
    await limiteDePronto(pedir, HOY);
    expect(pedir).toHaveBeenLastCalledWith(expect.stringContaining("days=6"));
  });
});

describe("limiteDeProntoGuardado", () => {
  it("se pide una vez por persona y día", async () => {
    sessionStorage.clear();
    const pedir = vi.fn(async () => json({ due_date: "2027-01-05" }));
    await limiteDeProntoGuardado(pedir, HOY, "u-1");
    expect(await limiteDeProntoGuardado(pedir, HOY, "u-1")).toBe("2027-01-04");
    expect(pedir).toHaveBeenCalledTimes(2);
    await limiteDeProntoGuardado(pedir, HOY, "u-2");
    await limiteDeProntoGuardado(pedir, "2026-12-24", "u-1");
    expect(pedir).toHaveBeenCalledTimes(6);
  });
});

describe("consultaLista", () => {
  const base = { size: 20, hoy: HOY };

  it("sin estado pide los abiertos, por vencimiento", () => {
    const q = consultaLista(base);
    expect(q.getAll("status")).toEqual(["registered", "distributed", "in_progress"]);
    expect(q.get("order_by")).toBe("due_date");
    expect(q.get("order_dir")).toBe("asc");
  });

  it("un estado abierto se combina con el vencimiento", () => {
    const q = consultaLista({ ...base, status: "in_progress", vence: "vencidos", docType: "E" });
    expect(q.getAll("status")).toEqual(["in_progress"]);
    expect(q.get("due_to")).toBe("2026-12-22");
    expect(q.get("doc_type")).toBe("E");
  });

  it.each([["closed"], ["anulado"]])("%s no se ordena ni filtra por plazo", (status) => {
    const q = consultaLista({ ...base, status, vence: "vencidos" });
    expect(q.getAll("status")).toEqual([status]);
    expect(q.has("order_by")).toBe(false);
    expect(q.has("due_to")).toBe(false);
  });

  it("«todos» no manda estado", () => {
    expect(consultaLista({ ...base, status: "todos" }).has("status")).toBe(false);
  });
});

describe("contarPorVence", () => {
  it("lee el total de cada filtro y omite el que falla", async () => {
    const pedir = vi.fn(async (ruta) => {
      const q = new URLSearchParams(ruta.split("?")[1]);
      if (q.get("due_to") === "2026-12-22") return json([], 200, { "X-Total-Count": "3" });
      if (q.get("due_to") === "2026-12-31") return json({}, 500);
      return json([], 200, { "X-Total-Count": q.has("due_from") ? "2" : "40" });
    });
    expect(await contarPorVence(pedir, { hoy: HOY, limitePronto: "2026-12-31" })).toEqual({
      vencidos: 3,
      semana: 2,
      "": 40,
    });
  });

  it("lee el cuerpo de cada respuesta: si no, la conexión queda abierta", async () => {
    /** @type {Response[]} */
    const respuestas = [];
    const pedir = async () => {
      const r = json([{}], 200, { "X-Total-Count": "1" });
      respuestas.push(r);
      return r;
    };
    await contarPorVence(pedir, { hoy: HOY, limitePronto: "2026-12-31" });
    expect(respuestas).toHaveLength(4);
    expect(respuestas.every((r) => r.bodyUsed)).toBe(true);
  });
});

describe("la dirección", () => {
  it("refleja los filtros y conserva lo demás", () => {
    const url = urlDeLista("?vista=lista&status=closed&page=3", { vence: "pronto", page: 1 });
    expect(url).toBe("?vista=lista&vence=pronto");
  });

  it("un filtro desconocido es «Todos»", () => {
    expect(filtroVence("pronto")).toBe("pronto");
    expect(filtroVence("otro")).toBe("");
    expect(filtroVence(null)).toBe("");
  });
});
