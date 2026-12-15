// Docuboto — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
// Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
// Contacto: aurigadl@gmail.com
//
// Software libre: este archivo se distribuye bajo la Licencia Pública General
// Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
// conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
// SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.

/**
 * Lote de expedientes: los números de radicado SÍ vinculan.
 *
 * Con la versión que mandaba los números solo en `tracking_numbers`, un lote con
 * «2026-DEMO-E-000017» creaba el expediente **vacío** y el panel decía
 * «Completado · 0 con error»: la app vincula por `radicado_ids`. Estas
 * aserciones vivían en el test del proxy que se retiró con ADR-056.
 */
import { describe, it, expect, vi } from "vitest";

import { prepareBatchExpedientes, unresolvedRadicadosMessage } from "./loteExpedientes.js";

const UUID_A = "11111111-2222-4333-8444-555555555555";
const UUID_B = "22222222-2222-4333-8444-555555555555";

/** @param {Record<string, string>} ids número → UUID; lo demás responde 404 */
function stubBackend(ids) {
  return vi.fn(async (url) => {
    const numero = decodeURIComponent(String(url).split("/by-tracking/")[1] ?? "");
    return ids[numero]
      ? new Response(JSON.stringify({ id: ids[numero] }), { status: 200 })
      : new Response(JSON.stringify({ error: "not_found" }), { status: 404 });
  });
}

describe("prepareBatchExpedientes", () => {
  it("un número llega como radicado_ids, con su número alineado en tracking_numbers", async () => {
    const fetchFn = stubBackend({ "2026-DEMO-E-000017": UUID_A, "2026-DEMO-E-000018": UUID_B });
    const { expedientes, noResueltos } = await prepareBatchExpedientes(fetchFn, [
      {
        name: "  Expediente X ",
        description: " ",
        tracking_numbers: "2026-DEMO-E-000017, 2026-DEMO-E-000018",
      },
    ]);
    expect(noResueltos).toEqual([]);
    expect(expedientes).toEqual([
      {
        name: "Expediente X",
        description: null,
        radicado_ids: [UUID_A, UUID_B],
        tracking_numbers: ["2026-DEMO-E-000017", "2026-DEMO-E-000018"],
      },
    ]);
    expect(String(fetchFn.mock.calls[0][0])).toBe(
      "/api/v1/documents/by-tracking/2026-DEMO-E-000017",
    );
  });

  it("un UUID se manda sin consultar la API", async () => {
    const fetchFn = stubBackend({});
    const { expedientes } = await prepareBatchExpedientes(fetchFn, [
      { name: "E", description: "", tracking_numbers: UUID_A },
    ]);
    expect(expedientes[0].radicado_ids).toEqual([UUID_A]);
    expect(fetchFn).not.toHaveBeenCalled();
  });

  it("sin números no manda las listas", async () => {
    const { expedientes } = await prepareBatchExpedientes(stubBackend({}), [
      { name: "E", description: "d", tracking_numbers: " , " },
    ]);
    expect(expedientes).toEqual([{ name: "E", description: "d" }]);
  });

  it("un número que no resuelve se devuelve para cortar el lote con un error legible", async () => {
    const { noResueltos } = await prepareBatchExpedientes(
      stubBackend({ "2026-DEMO-E-000017": UUID_A }),
      [{ name: "E", description: "", tracking_numbers: "2026-DEMO-E-000017, 2026-DEMO-E-999999" }],
    );
    expect(noResueltos).toEqual(["2026-DEMO-E-999999"]);
    expect(unresolvedRadicadosMessage(noResueltos)).toContain("el radicado: 2026-DEMO-E-999999");
  });
});
