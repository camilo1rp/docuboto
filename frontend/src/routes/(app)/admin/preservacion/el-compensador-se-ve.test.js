// Docuboto — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
// Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
// Contacto: aurigadl@gmail.com
//
// Software libre: este archivo se distribuye bajo la Licencia Pública General
// Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
// conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
// SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.
// @vitest-environment node

/**
 * Una cola vacía no dice si nunca hubo cola.
 *
 * El trabajo de reconciliación resetea el contador de intentos al firmar —a
 * propósito, para no dejar basura en la cola de pendientes— y con eso borra el
 * único rastro de que hubo que reparar. Durante dos días el sellado del cierre
 * falló SIEMPRE y esta pantalla dijo «sin pendientes» con toda la razón.
 *
 * Se comprueba sobre la FUENTE porque lo que hay que garantizar es que el
 * número viaje entero de punta a punta: lo emite archive-service en una
 * cabecera, tiene que estar declarado en la lista del gateway (si no, se cae
 * en el trayecto y nada falla), el proxy BFF lo deja pasar, la carga lo expone y la
 * pantalla lo pinta. Un eslabón que se olvide no rompe nada: solo hace
 * desaparecer el dato, que es el modo de fallo caro.
 */
import { describe, it, expect, vi } from "vitest";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";

import { reenviar } from "$lib/server/bff.server.js";

const { readFileSync } = process.getBuiltinModule("fs");
const AQUI = dirname(fileURLToPath(import.meta.url));
const RAIZ = resolve(AQUI, "../../../../..");

const leer = (rel) => readFileSync(resolve(RAIZ, rel), "utf-8");

const CABECERA = "X-Sellado-Diferido-Count";

describe("el recuento del compensador llega hasta la pantalla", () => {
  it("archive-service lo emite", () => {
    const fuente = leer("../services/docuboto/archive/routers/indice.py");
    expect(fuente).toContain(CABECERA);
    expect(fuente).toContain("count_sellado_diferido");
  });

  it("el proxy BFF único lo deja pasar hasta el navegador", async () => {
    // La página refresca la cola desde el navegador por `/api/v1/…` (ADR-056):
    // si el BFF filtrara la cabecera, el dato se perdería sin que nada fallara.
    vi.stubGlobal(
      "fetch",
      vi.fn(async () => new Response("[]", { status: 200, headers: { [CABECERA]: "3" } })),
    );
    try {
      const url = new URL(
        "http://front.test/api/v1/expedientes/indices/pendientes-firma?page=1&size=20",
      );
      const res = await reenviar({
        url,
        locals: { accessToken: "tok" },
        request: new Request(url),
      });
      expect(res.status).toBe(200);
      expect(res.headers.get(CABECERA)).toBe("3");
    } finally {
      vi.unstubAllGlobals();
    }
  });

  it("la carga lo expone y distingue «no se sabe» de «cero»", () => {
    const fuente = leer("src/routes/(app)/admin/preservacion/+page.server.js");
    expect(fuente).toContain(CABECERA);
    expect(fuente).toContain("selladoDiferido");
    // `null` y `0` no son lo mismo: decir «0» sin saberlo afirmaría que el
    // compensador nunca actuó.
    expect(fuente).toMatch(/Number\.isFinite\(selladoDiferido\)\s*\?\s*selladoDiferido\s*:\s*null/);
  });

  it("la pantalla solo lo pinta cuando de verdad hubo reparaciones", () => {
    const fuente = leer("src/routes/(app)/admin/preservacion/+page.svelte");
    expect(fuente).toMatch(/selladoDiferido !== null && selladoDiferido > 0/);
    expect(fuente).toContain("reconciliación");
  });
});
