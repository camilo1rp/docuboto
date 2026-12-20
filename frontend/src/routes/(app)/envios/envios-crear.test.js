// Docuboto — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
// Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
// Contacto: aurigadl@gmail.com
//
// Software libre: este archivo se distribuye bajo la Licencia Pública General
// Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
// conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
// SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.

/**
 * Modal «Nuevo envío postal» de /envios con el proxy BFF único (ADR-056).
 *
 * La página resuelve el número de radicado (`GET /api/v1/documents/by-tracking/{número}`) y crea el envío
 * en `POST /api/v1/documents/{uuid}/envios` con los campos de `ShipmentCreate`:
 * el radicado va en la ruta, no en el cuerpo.
 */
import { describe, it, expect, beforeEach, afterEach, vi } from "vitest";
import { render, screen, fireEvent, waitFor } from "@testing-library/svelte";

const { default: Pagina } = await import("./+page.svelte");
const { initSession, clearSession } = await import("$lib/stores/auth.js");

const UUID = "43632304-cdea-47c2-921b-1675da182480";

function respuesta(status, cuerpo) {
  return { ok: status < 400, status, json: async () => cuerpo };
}

async function rellenar(numero) {
  render(Pagina, {
    props: { data: { shipments: [], total: 0, causales: [], initialFilters: {}, loadError: null } },
  });
  await fireEvent.click(screen.getByRole("button", { name: /Nuevo envío/i }));
  await fireEvent.input(await screen.findByLabelText(/Radicado de salida/i), {
    target: { value: numero },
  });
  await fireEvent.change(screen.getByLabelText(/Operador postal/i), {
    target: { value: "4-72" },
  });
  await fireEvent.input(screen.getByLabelText(/Destinatario/i), {
    target: { value: "  Ana Pérez  " },
  });
  await fireEvent.click(screen.getByRole("button", { name: /Registrar envío/i }));
}

describe("/envios — nuevo envío por número de radicado", () => {
  const original = globalThis.fetch;
  beforeEach(() => {
    clearSession();
    initSession({
      sub: "s1",
      user_id: "u1",
      email: "a@b.co",
      name: "A",
      roles: [],
      tenant_slug: "demo",
      permissions: ["PERM_RADI_SALIDA"],
    });
  });
  afterEach(() => {
    globalThis.fetch = original;
  });

  it("resuelve el número y crea el envío por el UUID, con solo los campos de ShipmentCreate", async () => {
    const f = vi.fn(async (url) => {
      const u = String(url);
      if (u === "/api/v1/documents/by-tracking/2026-DEMO-S-000013") {
        return respuesta(200, { id: UUID, tracking_number: "2026-DEMO-S-000013" });
      }
      if (u === `/api/v1/documents/${UUID}/envios`) {
        return respuesta(201, { id: "env-9", operador: "4-72", estado: "registrado" });
      }
      throw new Error(`fetch no esperado: ${u}`);
    });
    globalThis.fetch = f;

    await rellenar("2026-DEMO-S-000013");

    await waitFor(() =>
      expect(f.mock.calls.some(([u]) => u === `/api/v1/documents/${UUID}/envios`)).toBe(true),
    );
    const [, init] = f.mock.calls.find(([u]) => u === `/api/v1/documents/${UUID}/envios`);
    expect(init.method).toBe("POST");
    expect(JSON.parse(init.body)).toEqual({
      operador: "4-72",
      destinatario: "Ana Pérez",
      direccion: null,
    });
  });

  it("sin radicado con ese número no crea nada y lo dice en el campo del radicado", async () => {
    const f = vi.fn(async (url) => {
      const u = String(url);
      if (u.startsWith("/api/v1/documents/by-tracking/")) {
        return respuesta(404, { detail: { error: "document_not_found", status: 404 } });
      }
      throw new Error(`fetch no esperado: ${u}`);
    });
    globalThis.fetch = f;

    await rellenar("2026-DEMO-S-000013");

    expect(
      await screen.findByText(/No se encontró ningún radicado de salida con el número/i),
    ).toBeTruthy();
    expect(f.mock.calls.some(([u]) => String(u).includes("/envios"))).toBe(false);
  });
});
