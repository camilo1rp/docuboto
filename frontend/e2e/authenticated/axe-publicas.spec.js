// Docuboto — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
// Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
// Contacto: aurigadl@gmail.com
//
// Software libre: este archivo se distribuye bajo la Licencia Pública General
// Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
// conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
// SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.

/**
 * axe-publicas.spec.js — Accesibilidad automática de las páginas públicas
 * (CR-001 UI-08). Quien las usa no tiene cuenta ni mesa de ayuda.
 *
 * Vive en esta suite porque la ventanilla y los índices piden datos a la app,
 * pero corre SIN sesión: aquí no se hereda ningún `storageState`.
 *
 * Mismo umbral que `axe-vistas-clave.spec.js`: falla con `serious` o `critical`.
 *
 * **No radica de verdad.** El acuse y el resultado de la consulta se sirven
 * interceptando la respuesta: lo que axe mide es la pantalla, y un radicado por
 * corrida gastaría números de la entidad y toparía con el límite de altas
 * anónimas. La verificación antirrobots sí es la real.
 */
import AxeBuilder from "@axe-core/playwright";
import { test, expect } from "@playwright/test";

const GRAVES = new Set(["serious", "critical"]);

test.use({ storageState: { cookies: [], origins: [] } });

/** Analiza lo que hay en pantalla y falla con las violaciones graves. */
async function sinViolacionesGraves(page, nombre) {
  const { violations } = await new AxeBuilder({ page })
    .withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"])
    .analyze();
  expect(
    violations
      .filter((v) => GRAVES.has(v.impact ?? ""))
      .map((v) => `${v.impact} ${v.id}: ${v.help} (${v.nodes.map((n) => n.target).join(" | ")})`),
    `${nombre}: axe encontró violaciones graves`,
  ).toEqual([]);
}

for (const { ruta, nombre } of [
  { ruta: "/", nombre: "portada" },
  { ruta: "/radicacion", nombre: "ventanilla" },
  { ruta: "/consulta", nombre: "consulta" },
  { ruta: "/login", nombre: "inicio de sesión" },
  { ruta: "/indice-clasificados", nombre: "índice de clasificados" },
  { ruta: "/instrumentos", nombre: "instrumentos archivísticos" },
  { ruta: "/eliminacion", nombre: "eliminación" },
  { ruta: "/firma", nombre: "comprobar firma" },
]) {
  test(`${nombre} no tiene violaciones graves de accesibilidad`, async ({ page }) => {
    const res = await page.goto(ruta);
    expect(res?.status(), `${ruta} no respondió`).toBeLessThan(400);
    await page.waitForLoadState("networkidle");
    await sinViolacionesGraves(page, ruta);
  });
}

/** Abre la ventanilla; sin formulario la prueba no mide lo que dice medir. */
async function abrirVentanilla(page) {
  await page.goto("/radicacion");
  await page.waitForLoadState("networkidle");
  await expect(
    page.getByRole("button", { name: "Radicar documento" }),
    "la ventanilla no está habilitada: vea «Ventanilla pública» en e2e/authenticated/README.md",
  ).toBeEnabled();
}

test("la ventanilla enviada vacía marca los campos, enfoca el primero y sigue accesible", async ({
  page,
}) => {
  await abrirVentanilla(page);
  // Solo con teclado, como pide el criterio de UI-06.
  await page.getByRole("button", { name: "Radicar documento" }).press("Enter");
  await expect(page.locator("#asunto")).toBeFocused();
  await expect(page.locator("#asunto")).toHaveAccessibleDescription("Escriba el asunto.");
  await sinViolacionesGraves(page, "/radicacion con errores");
});

test("el acuse de la ventanilla es accesible", async ({ page }) => {
  await page.route("**/api/v1/public/*/ventanilla", (ruta) =>
    ruta.fulfill({
      status: 201,
      json: {
        tracking_number: "2026-DEMO-E-000019",
        verification_code: "bde8e66dbee949b887f904033bb1fc4c",
        dependencia_destino: "Ventanilla Única",
      },
    }),
  );
  await abrirVentanilla(page);
  await page.locator("#asunto").fill("Solicitud de información");
  await page.locator("#descripcion").fill("Detalle de la solicitud.");
  await page.locator("#nombre").fill("Persona de Prueba");
  await page.locator("#acepta-tratamiento").check();
  await page.getByRole("button", { name: "Radicar documento" }).click();
  await expect(page.getByRole("heading", { name: "Su documento quedó radicado" })).toBeVisible({
    timeout: 30_000,
  });
  await sinViolacionesGraves(page, "/radicacion con acuse");
});

test("el resultado de la consulta es accesible", async ({ page }) => {
  await page.route("**/api/v1/public/*/verify/*", (ruta) =>
    ruta.fulfill({
      json: {
        tracking_number: "2026-DEMO-E-000019",
        doc_type: "E",
        status: "in_progress",
        registered_at: "2026-11-18T15:04:00Z",
        dest_dept: "Secretaría de Planeación",
      },
    }),
  );
  await page.goto("/consulta");
  await page.waitForLoadState("networkidle");
  await page.locator("#codigo").fill("bde8e66dbee949b887f904033bb1fc4c");
  await page.getByRole("button", { name: "Consultar" }).click();
  await expect(page.getByRole("heading", { name: "Su trámite" })).toBeVisible();
  await sinViolacionesGraves(page, "/consulta con resultado");
});
