// Docuboto — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
// Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
// Contacto: aurigadl@gmail.com
//
// Software libre: este archivo se distribuye bajo la Licencia Pública General
// Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
// conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
// SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.

/**
 * radicar-ventanilla.spec.js — Radicar una entrada en una pantalla, sin ratón
 * (CR-001 UI-21 a UI-27, ADR-057 §3 y §9).
 *
 * Radica de verdad: cada corrida deja un radicado nuevo en la entidad de prueba.
 */
import { test, expect } from "@playwright/test";

import { IDENTIDADES, estadoDe } from "./_sesion.js";

// La cuota es por persona: `axe-vistas-clave`, que corre antes, ya gasta la de
// `IDENTIDADES[2]`; esta es la que lleva más tiempo sin usarse.
test.use({
  storageState: estadoDe(IDENTIDADES[0]),
  viewport: { width: 1366, height: 768 },
});

/** @param {import('@playwright/test').Page} page */
async function abrir(page) {
  await page.goto("/radicar");
  // El foco inicial lo pone la página al hidratar: es la señal de que ya
  // responde al teclado.
  await expect(page.getByLabel("Buscar remitente")).toBeFocused();
}

/**
 * Avanza como lo haría quien radica: `Enter`, salvo en el texto largo y en los
 * botones, donde `Enter` tiene otro significado y se usa `Tab`.
 *
 * @param {import('@playwright/test').Page} page
 * @param {import('@playwright/test').Locator} campo
 */
async function avanzarHasta(page, campo) {
  for (let i = 0; i < 20; i++) {
    if (await campo.evaluate((el) => el === document.activeElement)) return;
    const pasaConEnter = await page.evaluate(() =>
      Boolean(document.activeElement?.matches("select, input:not([type='file'])")),
    );
    await page.keyboard.press(pasaConEnter ? "Enter" : "Tab");
  }
  await expect(campo).toBeFocused();
}

/** Alto que le sobra a la página, o a su zona con desplazamiento. */
const desborde = (/** @type {import('@playwright/test').Page} */ page) =>
  page.evaluate(() => {
    let mayor = document.documentElement.scrollHeight - window.innerHeight;
    for (
      let el = document.querySelector(".radicar-page");
      el && el !== document.documentElement;
      el = el.parentElement
    ) {
      if (/(auto|scroll)/.test(getComputedStyle(el).overflowY)) {
        mayor = Math.max(mayor, el.scrollHeight - el.clientHeight);
      }
    }
    return mayor;
  });

test.describe("Radicar en ventanilla (requiere la pila levantada)", () => {
  test("una entrada con anexos se radica solo con el teclado", async ({ page }) => {
    await abrir(page);

    const nombre = page.getByLabel("Nombre del remitente");
    await avanzarHasta(page, nombre);
    await page.keyboard.type("Ana Prueba de Teclado");

    await avanzarHasta(page, page.getByLabel("Asunto"));
    await page.keyboard.type("Petición radicada sin ratón");

    const tipo = page.getByLabel("Tipo documental");
    await avanzarHasta(page, tipo);
    // Repetir la letra recorre las opciones que empiezan por ella. Se busca la que
    // el seed deja con plantilla: sin plantilla no se puede radicar.
    const elegido = () =>
      tipo.evaluate((el) => /** @type {HTMLSelectElement} */ (el).selectedOptions[0].text);
    for (let i = 0; i < 6 && !/Petición ciudadana/.test(await elegido()); i++) {
      await page.keyboard.press("p");
    }
    expect(await elegido()).toMatch(/Petición ciudadana/);

    const destino = page.getByLabel("Dependencia destino");
    await avanzarHasta(page, destino);
    const primera = await destino.locator("option").nth(1).textContent();
    await page.keyboard.type((primera ?? "").trim().slice(0, 4));
    await expect(destino).not.toHaveValue("");

    const archivos = page.getByLabel("Seleccionar archivos para adjuntar");
    await avanzarHasta(page, archivos);
    const elegir = page.waitForEvent("filechooser");
    await page.keyboard.press("Space");
    await (
      await elegir
    ).setFiles(
      ["oficio.pdf", "anexo-1.pdf", "anexo-2.pdf"].map((name) => ({
        name,
        mimeType: "application/pdf",
        buffer: Buffer.from(
          "%PDF-1.4\n1 0 obj<</Type/Catalog>>endobj\ntrailer<</Root 1 0 R>>\n%%EOF",
        ),
      })),
    );
    // Se sube al adjuntarlo, sin pulsar nada más.
    await expect(page.getByLabel("Subido correctamente")).toHaveCount(3);
    expect(await desborde(page)).toBeLessThanOrEqual(0);

    await page.keyboard.press("Control+Enter");
    await expect(page.getByText(/\d{4}-[A-Z]+-E-\d+/).first()).toBeVisible();

    // «Radicar otro» conserva el destino y vuelve al remitente.
    const otro = page.getByRole("button", { name: /Radicar otro/ });
    for (let i = 0; i < 40; i++) {
      if (await otro.evaluate((el) => el === document.activeElement)) break;
      await page.keyboard.press("Tab");
    }
    await page.keyboard.press("Enter");
    await expect(page.getByLabel("Buscar remitente")).toBeFocused();
    await expect(page.getByLabel("Dependencia destino")).not.toHaveValue("");
    await expect(page.getByLabel("Asunto")).toHaveValue("");
  });

  test("cabe a 1366×768 con una ficha elegida y una plantilla de cuatro campos", async ({
    page,
  }) => {
    // La plantilla es simulada: la del seed puede tener menos campos, y el
    // límite que promete ADR-057 §9 son cuatro.
    await page.route("**/api/v1/metadata/templates*", (ruta) =>
      ruta.fulfill({
        json: [
          {
            id: "00000000-0000-4000-8000-000000000001",
            tipo_documental: "X",
            version: 1,
            activo: true,
            created_at: "2026-10-01T10:00:00Z",
            json_schema: {
              properties: Object.fromEntries(
                ["Medio", "Guía", "Municipio", "Teléfono"].map((title, i) => [
                  `campo_${i}`,
                  { type: "string", title },
                ]),
              ),
            },
          },
        ],
      }),
    );
    // Y una ficha sin contacto, que es la que más alto ocupa.
    await page.route("**/api/v1/terceros?*", (ruta) =>
      ruta.fulfill({
        json: [{ id: "t-1", nombre: "María Fernanda Ruiz", entidad: "Junta de Acción Comunal" }],
      }),
    );
    await abrir(page);
    await page.keyboard.type("maria");
    await page.keyboard.press("Enter");
    await expect(page.getByRole("button", { name: "Añadir" })).toBeFocused();
    await page.keyboard.press("Enter");
    await expect(page.getByLabel("Asunto")).toBeFocused();
    await page.getByLabel("Tipo documental").selectOption({ index: 1 });
    await expect(page.getByLabel("Teléfono")).toBeVisible();
    expect(await desborde(page)).toBeLessThanOrEqual(0);
    await expect(page.getByRole("button", { name: "Radicar", exact: true })).toBeInViewport({
      ratio: 1,
    });
  });
});
