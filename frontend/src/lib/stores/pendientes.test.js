// Docuboto — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
// Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
// Contacto: aurigadl@gmail.com
//
// Software libre: este archivo se distribuye bajo la Licencia Pública General
// Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
// conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
// SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.

import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { get } from "svelte/store";
import { render, screen } from "@testing-library/svelte";
import { initSession, clearSession } from "./auth.js";
import { anotarPendientes, olvidarPendientes, pendientes, refrescarFirmas } from "./pendientes.js";

vi.mock("$app/state", () => ({ page: { url: new URL("http://x/admin/plantillas") } }));
import SidebarNav from "$lib/components/layout/SidebarNav.svelte";

/** @type {Response[]} */
let respuestas = [];
const responder = (/** @type {number} */ total) =>
  vi.fn(async (/** @type {string} */ _url) => {
    const r = Response.json({ items: [], total });
    respuestas.push(r);
    return r;
  });

describe("contadores del menú", () => {
  beforeEach(() => {
    respuestas = [];
    olvidarPendientes();
    clearSession();
    window.localStorage.clear();
    window.sessionStorage.clear();
  });
  afterEach(() => vi.unstubAllGlobals());

  it("Firmas se pregunta una vez por minuto, y solo a quien firma", async () => {
    const f = responder(3);
    vi.stubGlobal("fetch", f);
    await refrescarFirmas(["PERM_RADI"], "demo:a");
    expect(f).not.toHaveBeenCalled();
    await refrescarFirmas(["PERM_FIRMA"], "demo:a");
    await refrescarFirmas(["PERM_FIRMA"], "demo:a");
    expect(f).toHaveBeenCalledTimes(1);
    expect(get(pendientes).firmas).toBe(3);
    // Un cuerpo sin leer deja la conexión abierta en el navegador.
    expect(respuestas.every((r) => r.bodyUsed)).toBe(true);
  });

  it("recargar la página recuerda el dato; otra persona en la misma pestaña no lo hereda", async () => {
    const f = responder(3);
    vi.stubGlobal("fetch", f);
    await refrescarFirmas(["PERM_FIRMA"], "demo:a");
    olvidarPendientes(); // lo que hace una recarga
    await refrescarFirmas(["PERM_FIRMA"], "demo:a");
    expect(get(pendientes).firmas).toBe(3);
    expect(f).toHaveBeenCalledTimes(1);
    olvidarPendientes();
    await refrescarFirmas(["PERM_FIRMA"], "demo:b");
    expect(f).toHaveBeenCalledTimes(2);
  });

  it("un fallo deja el contador sin saber, no en cero", async () => {
    vi.stubGlobal("fetch", async () => new Response("{}", { status: 500 }));
    await refrescarFirmas(["PERM_FIRMA"], "demo:a");
    expect(get(pendientes).firmas).toBeNull();
  });

  it("el menú lo enseña, lo dice en palabras y NO pregunta por la bandeja (deja asiento)", async () => {
    const f = responder(0);
    vi.stubGlobal("fetch", f);
    initSession(
      /** @type {any} */ ({
        sub: "s",
        tenant_slug: "demo",
        roles: [],
        permissions: ["PERM_RADI", "PERM_FIRMA", "USUA_PERM_ADMIN"],
      }),
    );
    anotarPendientes("bandeja", 120);
    render(SidebarNav);
    const bandeja = await screen.findByRole("link", { name: /^Bandeja\s*, 120 pendientes$/ });
    expect(bandeja.textContent).toContain("99+");
    expect(screen.getByRole("link", { name: "Firmas" })).toBeTruthy();
    expect(f.mock.calls.every(([u]) => !String(u).includes("workflows"))).toBe(true);
    // Solo el destino más concreto queda marcado.
    const marcados = screen.getAllByRole("link").filter((a) => a.getAttribute("aria-current"));
    expect(marcados.map((a) => a.textContent?.trim())).toEqual(["Plantillas"]);
  });
});
