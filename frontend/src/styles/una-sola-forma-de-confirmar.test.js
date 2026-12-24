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
 * una-sola-forma-de-confirmar.test.js — Los actos delicados se confirman en
 * `ConfirmDialog` y en ningún otro sitio (CR-001 UI-63, ADR-057 §6 y §10).
 *
 * Había seis mecánicas: casillas «Entiendo…», palabras fijas que se teclean de
 * memoria («REVOCAR», «fusionar»), dos pasos, el código del lote… Quien trabaja con
 * todas no aprende ninguna, y una casilla se marca sin leer.
 */
import { describe, it, expect } from "vitest";
import { readFileSync } from "node:fs";
import { execSync } from "node:child_process";

const DIALOGO = "src/lib/components/ui/ConfirmDialog.svelte";
const archivos = execSync("find src -name '*.svelte'", { encoding: "utf8" }).trim().split("\n");
/** Sin comentarios: el dialogo y sus vecinos explican lo que se retiró. */
const fuente = (/** @type {string} */ f) =>
  readFileSync(f, "utf8")
    .replace(/<!--[\s\S]*?-->/g, "")
    .replace(/\/\*[\s\S]*?\*\//g, "")
    .replace(/^\s*\/\/.*$/gm, "");

const PROHIBIDO = [
  { patron: /bind:checked=\{\w*(confirm|entiend|ack\b)\w*\}/i, que: "casilla de confirmación" },
  { patron: /type="checkbox"[\s\S]{0,200}?Confirmo que/, que: "casilla «Confirmo…»" },
  { patron: />\s*Entiendo\b/, que: "botón o casilla «Entiendo…»" },
  { patron: /label=(\{`|")[^`"]*\b(para confirmar|para habilitar)\b/i, que: "frase tecleada" },
];

/**
 * «Disposición confirmada por el comité» es un DATO que se guarda, no la
 * confirmación del acto.
 */
const DATO = new Map([
  ["src/lib/components/features/disposicion/DisposicionRadicadoDrawer.svelte", "confirmado"],
]);

/** @param {string} f @param {string} texto */
function hallazgos(f, texto) {
  const sinDato = DATO.has(f) ? texto.replace(`bind:checked={${DATO.get(f)}}`, "") : texto;
  return PROHIBIDO.filter((p) => p.patron.test(sinDato)).map((p) => `${f}: ${p.que}`);
}

describe("una sola forma de confirmar", () => {
  it("el censo ve el proyecto y el diálogo se usa (anti-vacuidad)", () => {
    expect(archivos.length).toBeGreaterThan(100);
    const usos = archivos.filter((f) => /<ConfirmDialog\b/.test(fuente(f)));
    expect(usos.length).toBeGreaterThanOrEqual(10);
  });

  it("reconoce las mecánicas que se retiraron", () => {
    expect(hallazgos("x", '<input type="checkbox" bind:checked={confirmed} />')).toHaveLength(1);
    expect(hallazgos("x", '<input type="checkbox" /> <span>Entiendo que…</span>')).toHaveLength(1);
    expect(hallazgos("x", "<FormField label={`Escriba «${F}» para confirmar`} />")).toHaveLength(1);
    expect(hallazgos("x", '<input type="checkbox" bind:checked={activo} />')).toEqual([]);
  });

  it("nadie confirma por su cuenta", () => {
    const culpables = archivos.filter((f) => f !== DIALOGO).flatMap((f) => hallazgos(f, fuente(f)));
    expect(culpables, "Use ConfirmDialog (nivel 2, 3 o 4).").toEqual([]);
  });

  it("teclear algo queda para lo catastrófico", () => {
    // ADR-057 §6: eliminación y reasignación masiva. Se suma aprobar una
    // desclasificación: lo que se difunde no se recoge. Un cuarto se justifica aquí.
    const nivel4 = archivos.filter((f) => f !== DIALOGO && /nivel=\{4\}/.test(fuente(f)));
    expect(nivel4.sort()).toEqual([
      "src/routes/(app)/admin/eliminacion/+page.svelte",
      "src/routes/(app)/admin/flujos/reasignacion/+page.svelte",
      "src/routes/(app)/desclasificaciones/+page.svelte",
    ]);
  });
});
