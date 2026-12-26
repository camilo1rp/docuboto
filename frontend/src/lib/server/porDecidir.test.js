// Docuboto — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
// Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
// Contacto: aurigadl@gmail.com
//
// Software libre: este archivo se distribuye bajo la Licencia Pública General
// Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
// conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
// SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.
// @vitest-environment node

import { beforeEach, describe, expect, it, vi } from "vitest";
import { cargarPorDecidir, olvidarLimites } from "./porDecidir.server.js";

const jefe = {
  tenant_slug: "demo",
  permissions: ["PERM_FIRMA"],
  context: { active_depe_id: 902, available_depts: [] },
  dependencias: [{ codigo: 902, nombre: "Oficina Jurídica", sigla: "JUR" }],
};
const json = (cuerpo, total, status = 200) =>
  new Response(JSON.stringify(cuerpo), {
    status,
    headers: total === undefined ? {} : { "X-Total-Count": String(total) },
  });

/** @param {Record<string, () => Response>} [cambios] */
function servidor(cambios = {}) {
  return vi.fn(async (/** @type {string} */ ruta) => {
    if (ruta.startsWith("/signature/pending"))
      return (cambios.firmas ?? (() => json({ items: [{ solicitud_id: "s1" }], total: 7 }, 7)))();
    if (ruta.startsWith("/config/params")) return json({ value: { yellow: 5, orange: 3 } });
    if (ruta.startsWith("/business-days")) return json({ due_date: "2099-01-10" });
    const q = new URLSearchParams(ruta.split("?")[1]);
    if (q.has("due_from")) return (cambios.pronto ?? (() => json([{}], 4)))();
    return (cambios.vencidos ?? (() => json([{ id: "r1" }], 3)))();
  });
}

beforeEach(olvidarLimites);

describe("cargarPorDecidir", () => {
  it("quien no firma no tiene bloque ni gasta consultas", async () => {
    const pedir = servidor();
    expect(await cargarPorDecidir(pedir, { ...jefe, permissions: ["PERM_RADI"] })).toBeNull();
    expect(pedir).not.toHaveBeenCalled();
  });

  it("reúne sus turnos y lo vencido de SU dependencia, con los totales del servidor", async () => {
    const pedir = servidor();
    const d = await cargarPorDecidir(pedir, jefe);
    expect(d).toMatchObject({
      dependencia: { codigo: 902, nombre: "Oficina Jurídica" },
      firmas: { total: 7, error: null },
      vencidos: { total: 3, error: null },
      porVencer: 4,
    });
    const documentos = pedir.mock.calls.map(([r]) => r).filter((r) => r.startsWith("/documents"));
    expect(documentos).toHaveLength(2);
    for (const ruta of documentos) {
      const q = new URLSearchParams(ruta.split("?")[1]);
      expect(q.get("ubicacion_dept_code")).toBe("902");
      expect(q.getAll("status")).toEqual(["registered", "distributed", "in_progress"]);
    }
  });

  it("el límite de «por vencer» se pide una vez, no en cada visita", async () => {
    const pedir = servidor();
    await cargarPorDecidir(pedir, jefe);
    await cargarPorDecidir(pedir, jefe);
    const limites = pedir.mock.calls.filter(([r]) => r.startsWith("/business-days"));
    expect(limites).toHaveLength(1);
    await cargarPorDecidir(pedir, { ...jefe, tenant_slug: "otra" });
    expect(pedir.mock.calls.filter(([r]) => r.startsWith("/business-days"))).toHaveLength(2);
  });

  it("si fallan las firmas, los vencidos siguen, y al revés", async () => {
    const falla = () => json({ error: "x" }, undefined, 500);
    const sinFirmas = await cargarPorDecidir(servidor({ firmas: falla }), jefe);
    expect(sinFirmas.firmas.error).toBeTruthy();
    expect(sinFirmas.vencidos.total).toBe(3);
    const sinPlazos = await cargarPorDecidir(servidor({ vencidos: falla, pronto: falla }), jefe);
    expect(sinPlazos.firmas.total).toBe(7);
    expect(sinPlazos.vencidos.error).toBeTruthy();
    expect(sinPlazos.porVencer).toBeNull();
  });

  it("sin dependencia solo mira sus firmas", async () => {
    const pedir = servidor();
    const d = await cargarPorDecidir(pedir, { ...jefe, context: null });
    expect(d).toMatchObject({ dependencia: null, porVencer: null, firmas: { total: 7 } });
    expect(pedir).toHaveBeenCalledOnce();
  });
});
