// Docuboto — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
// Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
// Contacto: aurigadl@gmail.com
//
// Software libre: este archivo se distribuye bajo la Licencia Pública General
// Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
// conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
// SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.

/**
 * Del radicado al envío sin usar el menú (CR-001 UI-44, UI-45): radica una entrada,
 * la responde con un borrador ligado, lo aprueba, lo radica y llega a Envíos.
 */
import { test, expect } from "@playwright/test";
import { iniciarSesion } from "./_sesion.js";

test.use({ viewport: { width: 1366, height: 768 } });
test.setTimeout(45_000);

test.describe("Responder una entrada (requiere la pila levantada)", () => {
  test("Responder → borrador ligado → aprobar → radicar → envío", async ({ page }) => {
    // Con la cuenta de `E2E_USERNAME` y no con las de reparto: una Salida se radica
    // desde una dependencia, y las `e2eN` no tienen ninguna.
    await iniciarSesion(page);
    await page.goto("/borradores");
    /** @param {string} url @param {object} data */
    const crear = async (url, data) => {
      const res = await page.request.post(url, {
        data,
        headers: { Origin: new URL(page.url()).origin },
      });
      expect(res.ok(), await res.text()).toBe(true);
      return res.json();
    };
    // Una entrada propia: quien la radica la tiene a cargo mientras no se reparta.
    const [dependencia] = await (await page.request.get("/api/v1/dependencias?activo=true")).json();
    const asunto = `Petición para responder ${Date.now()}`;
    const entrada = await crear("/api/v1/documents", {
      doc_type: "E",
      subject: asunto,
      doc_class: "DEM-PET",
      sender_name: "Ana Prueba de Respuesta",
      dest_dept_code: dependencia.codigo,
      pages: 1,
    });

    await page.goto(`/bandeja?radicado=${entrada.id}`);
    const cajon = page.getByRole("dialog");
    await cajon.getByRole("button", { name: "Responder" }).click();
    await expect(page).toHaveURL(/\/borradores\?nuevo=1&padre=/);
    await expect(cajon.getByLabel("Asunto")).toHaveValue(`Respuesta a ${asunto}`);
    await expect(cajon.getByLabel("Destinatario")).toHaveValue("Ana Prueba de Respuesta");
    await cajon.getByRole("button", { name: "Crear borrador" }).click();

    // El mismo cajón sigue con el borrador ya creado, y la dirección lo nombra.
    await expect(page).toHaveURL(/\/borradores\?id=/);
    const linea = cajon.getByRole("list", { name: "Estado de la respuesta" });
    await expect(linea).toContainText("En redacción");

    // La bandeja enseña la respuesta en curso y lleva de vuelta a ella.
    await page.goto(`/bandeja?radicado=${entrada.id}`);
    await cajon.getByRole("link", { name: "Terminar y aprobar el borrador" }).click();
    await cajon.getByRole("button", { name: "Aprobar borrador" }).click();
    await expect(linea).toContainText("Aprobado");

    await cajon.getByRole("button", { name: "Radicar", exact: true }).click();
    const confirmar = page.getByRole("dialog", { name: "Confirmar radicación" });
    await confirmar.getByLabel("Tipo documental").selectOption("DEM-PET");
    const origen = confirmar.getByLabel("Dependencia de origen");
    if ((await origen.count()) && !(await origen.inputValue()))
      await origen.selectOption({ index: 1 });
    await confirmar.getByRole("button", { name: "Sí, radicar" }).click();

    // Queda ligada a la entrada, dirigida a quien la envió.
    const listo = page.getByRole("dialog", { name: "Radicado generado" });
    await expect(listo).toBeVisible();
    const respuestas = await (
      await page.request.get(`/api/v1/documents/${entrada.id}/respuestas`)
    ).json();
    expect(respuestas).toHaveLength(1);
    const salida = await (await page.request.get(`/api/v1/documents/${respuestas[0].id}`)).json();
    expect(salida.dest_dept).toBe("Ana Prueba de Respuesta");

    await listo.getByRole("link", { name: "Registrar el envío" }).click();
    await expect(page).toHaveURL(/\/envios/);

    await page.goto(`/bandeja?radicado=${salida.id}`);
    await expect(linea).toContainText("Por enviar");
    await expect(cajon.getByRole("link", { name: "Registrar el envío" })).toBeVisible();
  });
});
