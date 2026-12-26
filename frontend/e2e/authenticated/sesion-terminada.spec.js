// Docuboto — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
// Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
// Contacto: aurigadl@gmail.com
//
// Software libre: este archivo se distribuye bajo la Licencia Pública General
// Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
// conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
// SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.

/**
 * sesion-terminada.spec.js — la sesión vence y se vuelve a la misma pantalla (CR-001 UI-15).
 *
 * Se borran las cookies de sesión, que es como queda el navegador tras una noche.
 */
import { test, expect } from "@playwright/test";
import { hayCredenciales } from "./_sesion.js";

test.use({ storageState: { cookies: [], origins: [] } });

/** @param {import('@playwright/test').Page} page */
async function ingresar(page) {
  // `jefe`: la cuota es por persona y las demás cuentas ya la gastan otras pruebas.
  await page.fill("#login-username", "jefe");
  await page.fill("#login-password", process.env.E2E_PASSWORD ?? "");
  await page.getByRole("button", { name: "Ingresar" }).click();
}

test("avisa que la sesión terminó y vuelve a donde estaba (requiere la pila levantada)", async ({
  page,
  context,
}) => {
  test.skip(!hayCredenciales(), "Faltan E2E_USERNAME/E2E_PASSWORD");
  const aviso = page.getByText("Su sesión terminó.");

  await page.goto("/perfil");
  await expect(page).toHaveURL(/\/login\?next=/);
  await expect(aviso).toHaveCount(0);

  await ingresar(page);
  await expect(page).toHaveURL(/\/perfil$/);

  await context.clearCookies({ name: /^op_(access|refresh)_token$/ });
  await page.goto("/busqueda?q=poda");
  await expect(aviso).toBeVisible();

  await ingresar(page);
  await expect(page).toHaveURL(/\/busqueda\?q=poda$/);
});
