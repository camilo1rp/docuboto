// Docuboto — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
// Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
// Contacto: aurigadl@gmail.com
//
// Software libre: este archivo se distribuye bajo la Licencia Pública General
// Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
// conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
// SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.

/**
 * Tipo documental sugerido por precedentes (E21 Inc.2 Patrón A), para los chips
 * del paso 1 de radicación.
 *
 * `POST /knowledge/antecedentes` NO devuelve `doc_class`: su contrato es
 * `source_type/source_ref/snippet/score`, y es deliberado —la pasarela de
 * conocimiento no conoce la tipificación de los radicados—. Aquí se resuelve con
 * `GET /documents/by-tracking/{número}` por cada precedente de tipo radicado, con
 * el clearance de quien radica, y se agrega por `doc_class`. Un precedente que
 * no resuelve (404 por no-read-up, o sin tipo) no aporta al conteo; no es un
 * error del flujo.
 *
 * Vivía en el proxy `/radicar/api/rag/antecedentes`; con el proxy BFF único
 * (ADR-056) lo compone el componente. Las consultas son las mismas, con el
 * mismo token: no se gana nada moviéndolas a la app, y la heurística es solo de
 * esta pantalla.
 *
 * Es una SUGERENCIA (regla dura #2): esto no aplica nada.
 */

/**
 * @typedef {{ doc_class: string, count: number, best_score: number, example_ref: string }} DocClassSuggestion
 */

/**
 * @param {typeof globalThis.fetch} fetchFn
 * @param {string} query el asunto
 * @param {number} [topK]
 * @returns {Promise<DocClassSuggestion[]>} vacío si algo falla: la sugerencia es opcional
 */
export async function fetchDocClassSuggestions(fetchFn, query, topK = 5) {
  let antecedentes;
  try {
    const res = await fetchFn("/api/v1/knowledge/antecedentes", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ query: query.slice(0, 2000), top_k: topK }),
    });
    if (!res.ok) return [];
    const data = await res.json().catch(() => ({}));
    antecedentes = Array.isArray(data?.antecedentes) ? data.antecedentes : [];
  } catch {
    return [];
  }

  const resueltos = await Promise.allSettled(
    antecedentes
      .filter((a) => a?.source_type === "radicado" && typeof a.source_ref === "string")
      .map(async (a) => {
        const res = await fetchFn(
          `/api/v1/documents/by-tracking/${encodeURIComponent(a.source_ref)}`,
        );
        if (!res.ok) return null;
        const doc = await res.json().catch(() => null);
        return doc?.doc_class
          ? { doc_class: String(doc.doc_class), score: Number(a.score), source_ref: a.source_ref }
          : null;
      }),
  );

  /** @type {Map<string, DocClassSuggestion>} */
  const porTipo = new Map();
  for (const r of resueltos) {
    if (r.status !== "fulfilled" || !r.value) continue;
    const { doc_class, score, source_ref } = r.value;
    const previo = porTipo.get(doc_class);
    if (!previo) {
      porTipo.set(doc_class, { doc_class, count: 1, best_score: score, example_ref: source_ref });
    } else {
      previo.count += 1;
      if (score > previo.best_score) {
        previo.best_score = score;
        previo.example_ref = source_ref;
      }
    }
  }
  return [...porTipo.values()].sort((a, b) => b.count - a.count || b.best_score - a.best_score);
}
