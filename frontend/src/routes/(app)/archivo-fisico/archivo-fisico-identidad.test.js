// Docuboto — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
// Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
// Contacto: aurigadl@gmail.com
//
// Software libre: este archivo se distribuye bajo la Licencia Pública General
// Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
// conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
// SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.

/**
 * El archivo físico era inoperable desde el navegador.
 *
 * Ocho campos de una sola pantalla pedían un UUID escrito a mano: la ubicación
 * superior, la ubicación de una unidad nueva, el filtro de unidades, el
 * expediente a vincular, el expediente a localizar, la unidad a prestar y los
 * dos filtros del FUID. Ninguna vista del sistema muestra esos identificadores
 * ni deja copiarlos, así que crear la jerarquía de un depósito, prestar una
 * caja o consultar el inventario exigía abrir la base de datos.
 *
 * Aquí se prueba que un expediente se puede referir por su CÓDIGO, y que la
 * resolución exige coincidencia exacta: en el servidor (`expedienteRef.js`, que
 * usan los loaders) y en la página (`$lib/utils/expedientePorCodigo.js`, por el proxy BFF).
 */

import { describe, it, expect, vi, beforeEach } from "vitest";
import { resolverExpediente } from "$lib/server/expedienteRef.js";
import { resolveExpedienteId } from "$lib/utils/expedientePorCodigo.js";

const UUID = "7ce8f33d-0dd9-4ecc-9785-423f731032a8";

describe("resolverExpediente", () => {
  beforeEach(() => {
    global.fetch = vi.fn();
  });

  it("resuelve el código del expediente a su UUID", async () => {
    global.fetch.mockResolvedValueOnce({
      ok: true,
      json: async () => ({ hits: [{ id: UUID, code: "EXP-2026-0020" }] }),
    });

    expect(await resolverExpediente("EXP-2026-0020", "t", "demo")).toBe(UUID);
  });

  it("con un UUID no gasta una búsqueda: va directo", async () => {
    expect(await resolverExpediente(UUID, "t", "demo")).toBe(UUID);
    expect(global.fetch).not.toHaveBeenCalled();
  });

  it("una coincidencia aproximada NO vale", async () => {
    // La búsqueda es de texto completo: devuelve parecidos por definición.
    global.fetch.mockResolvedValueOnce({
      ok: true,
      json: async () => ({ hits: [{ id: "otro", code: "EXP-2026-0021" }] }),
    });

    expect(await resolverExpediente("EXP-2026-0020", "t", "demo")).toBeNull();
  });

  it("dos expedientes con el mismo código no se desempatan solos", async () => {
    global.fetch.mockResolvedValueOnce({
      ok: true,
      json: async () => ({
        hits: [
          { id: "a", code: "EXP-2026-0020" },
          { id: "b", code: "EXP-2026-0020" },
        ],
      }),
    });

    expect(await resolverExpediente("EXP-2026-0020", "t", "demo")).toBeNull();
  });

  it("si la búsqueda falla, no inventa un expediente", async () => {
    global.fetch.mockResolvedValueOnce({ ok: false, status: 500, json: async () => ({}) });
    expect(await resolverExpediente("EXP-2026-0020", "t", "demo")).toBeNull();
  });
});

describe("la página resuelve el número de expediente antes de llamar a la app", () => {
  // Con el proxy BFF único (ADR-056) la resolución la hace la página: la app
  // solo acepta el UUID en `/unidades/{id}/expedientes` y `/expedientes/{id}/unidades`.

  it("busca por el código y devuelve el UUID de la coincidencia exacta", async () => {
    const f = vi.fn().mockResolvedValueOnce({
      ok: true,
      json: async () => ({
        hits: [
          { id: "otro", code: "EXP-2026-00201" },
          { id: UUID, code: "EXP-2026-0020" },
        ],
      }),
    });

    expect(await resolveExpedienteId(f, " EXP-2026-0020 ")).toBe(UUID);
    expect(f.mock.calls[0][0]).toBe("/api/v1/expedientes/search?q=EXP-2026-0020&size=20");
  });

  it("con un UUID no gasta una búsqueda", async () => {
    const f = vi.fn();
    expect(await resolveExpedienteId(f, UUID)).toBe(UUID);
    expect(f).not.toHaveBeenCalled();
  });

  it("sin coincidencia exacta, o con dos, no elige ninguno", async () => {
    const f = vi
      .fn()
      .mockResolvedValueOnce({
        ok: true,
        json: async () => ({ hits: [{ id: "x", code: "EXP-1" }] }),
      })
      .mockResolvedValueOnce({
        ok: true,
        json: async () => ({
          hits: [
            { id: "a", code: "EXP-2026-0020" },
            { id: "b", code: "EXP-2026-0020" },
          ],
        }),
      });

    expect(await resolveExpedienteId(f, "EXP-2026-0020")).toBeNull();
    expect(await resolveExpedienteId(f, "EXP-2026-0020")).toBeNull();
  });

  it("si la búsqueda falla o la red cae, no inventa un expediente", async () => {
    const f = vi
      .fn()
      .mockResolvedValueOnce({ ok: false, status: 500, json: async () => ({}) })
      .mockRejectedValueOnce(new TypeError("Failed to fetch"));

    expect(await resolveExpedienteId(f, "EXP-2026-0020")).toBeNull();
    expect(await resolveExpedienteId(f, "EXP-2026-0020")).toBeNull();
  });

  it("vacío no busca nada", async () => {
    const f = vi.fn();
    expect(await resolveExpedienteId(f, "   ")).toBeNull();
    expect(f).not.toHaveBeenCalled();
  });
});
