// Docuboto — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
// Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
// Contacto: aurigadl@gmail.com
//
// Software libre: este archivo se distribuye bajo la Licencia Pública General
// Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
// conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
// SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.

/**
 * El tipo documental sugerido sale de los precedentes que quien radica puede
 * ver: antecedentes + `by-tracking` por cada uno, agregados por `doc_class`.
 */
import { describe, it, expect, vi } from "vitest";

import { fetchDocClassSuggestions } from "./docClassSuggestions.js";

/** @param {unknown} body @param {number} [status] */
function respuesta(body, status = 200) {
  return new Response(JSON.stringify(body), { status });
}

/** @param {object[]} antecedentes */
function conAntecedentes(antecedentes, porNumero = {}) {
  return vi.fn(async (url) => {
    if (url === "/api/v1/knowledge/antecedentes") {
      return respuesta({ antecedentes, advisory: "aviso", origin: "local_index" });
    }
    const prefijo = "/api/v1/documents/by-tracking/";
    if (String(url).startsWith(prefijo)) {
      const doc = porNumero[String(url).slice(prefijo.length)];
      return doc ? respuesta(doc) : respuesta({ detail: { error: "document_not_found" } }, 404);
    }
    throw new Error(`URL inesperada: ${url}`);
  });
}

describe("fetchDocClassSuggestions", () => {
  it("pide los antecedentes del asunto a la app", async () => {
    const f = conAntecedentes([]);
    await fetchDocClassSuggestions(f, "asunto de prueba");
    const [url, init] = f.mock.calls[0];
    expect(url).toBe("/api/v1/knowledge/antecedentes");
    expect(init.method).toBe("POST");
    expect(JSON.parse(init.body)).toEqual({ query: "asunto de prueba", top_k: 5 });
  });

  it("agrega por doc_class, con el número escapado y el mejor ejemplo", async () => {
    const raro = "2024 ICETEX-E-001234?x";
    const f = conAntecedentes(
      [
        { source_type: "radicado", source_ref: raro, snippet: "s1", score: 0.9 },
        { source_type: "radicado", source_ref: "2024-ICETEX-E-000002", snippet: "s2", score: 0.8 },
        { source_type: "radicado", source_ref: "2024-ICETEX-E-000003", snippet: "s3", score: 0.95 },
        { source_type: "expediente", source_ref: "EXP-1", snippet: "s4", score: 1 },
      ],
      {
        [encodeURIComponent(raro)]: { doc_class: "CDP" },
        "2024-ICETEX-E-000002": { doc_class: "CDP" },
        "2024-ICETEX-E-000003": { doc_class: "Oficio" },
      },
    );

    expect(await fetchDocClassSuggestions(f, "asunto de prueba")).toEqual([
      { doc_class: "CDP", count: 2, best_score: 0.9, example_ref: raro },
      { doc_class: "Oficio", count: 1, best_score: 0.95, example_ref: "2024-ICETEX-E-000003" },
    ]);
    // Solo los radicados se resuelven; el número nunca viaja crudo.
    const urls = f.mock.calls.map(([u]) => String(u));
    expect(urls).not.toContain(`/api/v1/documents/by-tracking/${raro}`);
    expect(urls.some((u) => u.includes("EXP-1"))).toBe(false);
  });

  it("un precedente que no resuelve (404 no-read-up) no aporta y no rompe", async () => {
    const f = conAntecedentes([
      { source_type: "radicado", source_ref: "2024-ICETEX-E-000009", snippet: "s", score: 0.5 },
    ]);
    expect(await fetchDocClassSuggestions(f, "asunto de prueba")).toEqual([]);
  });

  it("si los antecedentes fallan no resuelve nada y devuelve vacío", async () => {
    const f = vi.fn(async () => respuesta({ detail: { error: "x" } }, 404));
    expect(await fetchDocClassSuggestions(f, "asunto de prueba")).toEqual([]);
    expect(f).toHaveBeenCalledTimes(1);
  });

  it("una caída de red no lanza", async () => {
    const f = vi.fn(async () => {
      throw new TypeError("Failed to fetch");
    });
    expect(await fetchDocClassSuggestions(f, "asunto de prueba")).toEqual([]);
  });
});
