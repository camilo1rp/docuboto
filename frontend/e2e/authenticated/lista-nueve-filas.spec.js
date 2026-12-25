// Docuboto — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
// Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
// Contacto: aurigadl@gmail.com
//
// Software libre: este archivo se distribuye bajo la Licencia Pública General
// Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
// conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
// SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.

/**
 * lista-nueve-filas.spec.js — la Lista de la Bandeja aprovecha la pantalla (CR-001 UI-42).
 *
 * Requiere `docker compose up -d` y al menos nueve radicados abiertos.
 */
import { test, expect } from "@playwright/test";

import { IDENTIDADES, estadoDe } from "./_sesion.js";

// Archivo e identidad propios: la cuota es por persona, y las otras dos vienen de la
// adaptabilidad y de axe.
test.use({ storageState: estadoDe(IDENTIDADES[0]), viewport: { width: 1366, height: 768 } });

test("a 1366×768 se ven nueve radicados sin desplazarse (requiere la pila levantada)", async ({
  page,
}) => {
  await page.goto("/bandeja?vista=lista");
  // Los conteos llegan después y podrían partir el renglón de filtros.
  await expect(page.getByRole("button", { name: /^Vencidos \d/ })).toBeVisible();

  const novena = page.getByRole("row").nth(9);
  await expect(novena).toBeVisible();
  const caja = await novena.boundingBox();
  expect(caja.y + caja.height).toBeLessThanOrEqual(768);
});
