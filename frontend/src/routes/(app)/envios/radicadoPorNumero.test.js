// Docuboto — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
// Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
// Contacto: aurigadl@gmail.com
//
// Software libre: este archivo se distribuye bajo la Licencia Pública General
// Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
// conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
// SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.

/**
 * Registrar un envío postal era imposible desde la interfaz.
 *
 * El formulario pedía el UUID del radicado y su ayuda decía «Disponible en el
 * detalle del radicado en la Bandeja». Ese detalle NO muestra el UUID ni deja
 * copiarlo: para enviar una carta había que sacar el identificador de la base
 * de datos.
 *
 * Ahora se admite el número de radicado —lo que la persona tiene delante— y se
 * resuelve con la consulta exacta por número. El UUID se sigue aceptando. Antes lo hacía el proxy
 * `/envios/api/crear`; con el proxy BFF único (ADR-056) lo hace la página.
 */

import { describe, it, expect, vi } from "vitest";
import { resolverRadicado } from "./radicadoPorNumero.js";

const UUID = "43632304-cdea-47c2-921b-1675da182480";

describe("resolverRadicado — identificar el radicado de un envío", () => {
  it("resuelve el número exacto por /api/v1/documents/by-tracking y devuelve su UUID", async () => {
    const f = vi.fn(async () => ({
      ok: true,
      json: async () => ({ id: UUID, tracking_number: "2026-DEMO-S-000013" }),
    }));

    expect(await resolverRadicado(f, " 2026-demo-s-000013 ")).toBe(UUID);
    expect(f.mock.calls[0][0]).toBe("/api/v1/documents/by-tracking/2026-DEMO-S-000013");
  });

  it("con un UUID no gasta una búsqueda: va directo", async () => {
    const f = vi.fn();
    expect(await resolverRadicado(f, ` ${UUID} `)).toBe(UUID);
    expect(f).not.toHaveBeenCalled();
  });

  it("sin radicado con ese número (404) no elige otro: correo físico no se manda por parecido", async () => {
    const f = vi.fn(async () => ({ ok: false, status: 404, json: async () => ({}) }));
    expect(await resolverRadicado(f, "2026-DEMO-S-000013")).toBeNull();
  });

  it("si la consulta falla, no inventa un destinatario", async () => {
    const f = vi.fn(async () => ({ ok: false, status: 500, json: async () => ({}) }));
    expect(await resolverRadicado(f, "2026-DEMO-S-000013")).toBeNull();
    const roto = vi.fn(async () => {
      throw new Error("red caída");
    });
    expect(await resolverRadicado(roto, "2026-DEMO-S-000013")).toBeNull();
  });
});
