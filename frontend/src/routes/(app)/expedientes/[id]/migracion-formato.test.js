// Docuboto — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
// Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
// Contacto: aurigadl@gmail.com
//
// Software libre: este archivo se distribuye bajo la Licencia Pública General
// Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
// conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
// SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.

/**
 * migracion-formato.test.js — La migración de formato desde la pestaña Anexos
 * (RF-PRE-04), por el proxy BFF único (ADR-056).
 *
 * Dos cosas que no se pueden fallar:
 *
 *  - **El `503` del convertidor ausente se muestra con su texto.** Dice que
 *    este despliegue no tiene Ghostscript instalado, que es un problema de
 *    instalación y no del documento; colapsarlo a «no se pudo migrar» mandaría
 *    a depurar el PDF equivocado.
 *  - **La pantalla pide el perfil de política (`2b`).** La lista CERRADA de
 *    perfiles (solo variantes `b`) la impone el backend (`MigrarFormatoRequest`).
 */
import { describe, it, expect, afterEach, vi } from "vitest";
import { render, screen, fireEvent, waitFor } from "@testing-library/svelte";
import { get } from "svelte/store";

vi.mock("$app/navigation", () => ({ invalidateAll: vi.fn() }));

const { default: ExpedientePage } = await import("./+page.svelte");
const { initSession, clearSession } = await import("$lib/stores/auth.js");
const { toasts } = await import("$lib/stores/notifications.js");

const RADICADO = "33333333-3333-4333-8333-333333333333";
const FILE = "11111111-1111-4111-8111-111111111111";

const EXPEDIENTE = {
  id: "22222222-2222-4222-8222-222222222222",
  code: "2026-ICETEX-EXP-000001",
  name: "Expediente de prueba",
  description: null,
  status: "open",
  radicados: [{ radicado_id: RADICADO, tracking_number: "2026-E-000001", added_at: null }],
};

const data = () => ({
  expediente: EXPEDIENTE,
  facetas: {
    indice: { data: null, error: null },
    eventos: { data: [], error: null },
    ubicacion: { data: [], error: null },
  },
  trdSeries: [],
});

const resp = (body, status = 200) => ({
  ok: status >= 200 && status < 300,
  status,
  json: async () => body,
});

/** @param {{ok: boolean, status: number, json: () => Promise<any>}} migracion */
async function migrar(migracion) {
  initSession({ sub: "u-1", name: "Op", tenant_slug: "icetex", roles: [], permissions: [] });
  const llamadas = [];
  globalThis.fetch = vi.fn(async (url, init) => {
    const u = String(url);
    llamadas.push({ url: u, init });
    if (u === `/api/v1/documents/${RADICADO}/anexos`) {
      return resp([{ file_id: FILE, filename: "acta.pdf", mime_type: "application/pdf" }]);
    }
    if (u === "/api/v1/preservacion/migrar-formato") return migracion;
    return resp({});
  });
  render(ExpedientePage, { props: { data: data() } });
  await fireEvent.click(screen.getByRole("tab", { name: /anexos/i }));
  await fireEvent.click(screen.getByRole("button", { name: /2026-E-000001/ }));
  await fireEvent.click(await screen.findByRole("button", { name: "Migrar acta.pdf a PDF/A" }));
  return llamadas;
}

/** @param {RegExp} patron */
const avisoDeError = (patron) =>
  get(toasts).some((t) => t.type === "error" && patron.test(t.message));

afterEach(() => {
  clearSession();
  toasts.set([]);
  vi.restoreAllMocks();
});

describe("migración de formato desde la pestaña Anexos", () => {
  it("pide la copia PDF/A del anexo con el perfil de política", async () => {
    const llamadas = await migrar(
      resp({ estado: "migrado", formato_destino: "PDF/A-2b", motivo: null }),
    );

    await waitFor(() =>
      expect(llamadas.some((l) => l.url === "/api/v1/preservacion/migrar-formato")).toBe(true),
    );
    const pedida = llamadas.find((l) => l.url === "/api/v1/preservacion/migrar-formato");
    expect(pedida.init.method).toBe("POST");
    expect(JSON.parse(pedida.init.body)).toEqual({ file_id: FILE, perfil: "2b" });
  });

  it("el 503 del convertidor ausente se muestra con el texto del backend", async () => {
    await migrar(
      resp(
        {
          detail: {
            error: "migrador_no_disponible",
            detail: "Este despliegue no tiene convertidor de formato configurado.",
            status: 503,
          },
        },
        503,
      ),
    );

    await waitFor(() =>
      expect(avisoDeError(/no tiene convertidor de formato configurado/)).toBe(true),
    );
  });
});
