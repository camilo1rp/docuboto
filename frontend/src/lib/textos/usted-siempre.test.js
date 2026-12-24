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
 * usted-siempre.test.js — La interfaz trata de usted (ADR-057 §7 y §10,
 * CR-001 UI-03).
 *
 * Busca en el texto visible las formas de tú de `MARCADORES_TUTEO`
 * (`glosario.js`), con el mismo extractor que `sin-codigos-en-pantalla`.
 *
 * **La lista de excepciones solo puede encogerse** (plan del CR-001, §1.2).
 */
import { describe, it, expect } from "vitest";
import { readFileSync } from "node:fs";
import { execSync } from "node:child_process";
import { hallazgos, palabrasEnteras } from "./marcado.js";
import { MARCADORES_TUTEO } from "./glosario.js";

/** Todos los componentes del proyecto. */
function componentes() {
  return execSync("find src -name '*.svelte'", { encoding: "utf-8" }).trim().split("\n").sort();
}

/** Lo que incumplía al nacer el guardián. Se vacía por fases; nunca crece. */
const EXCEPCIONES = [
  "src/lib/components/features/terceros/CascadaDivipola.svelte",
  "src/lib/components/layout/AppLayout.svelte",
];

const PATRONES = [palabrasEnteras(MARCADORES_TUTEO)];

/**
 * Los mensajes que salen del código: `notifyError("…")`, textos de `*.js`. Una frase
 * es un literal con mayúscula inicial y al menos un espacio; lo demás es código.
 * @param {string} f
 */
function mensajes(f) {
  const fuente = readFileSync(f, "utf8");
  const codigo = f.endsWith(".svelte")
    ? (fuente.match(/<script[^>]*>[\s\S]*?<\/script>/g) ?? []).join("\n")
    : fuente;
  const limpio = codigo.replace(/\/\*[\s\S]*?\*\//g, "").replace(/^\s*\/\/.*$/gm, "");
  return [...limpio.matchAll(/(["'`])((?:\\.|(?!\1)[^\\\n])*)\1/g)]
    .map((m) => m[2].replace(/\$\{[^}]*\}/g, "…"))
    .filter((t) => /^[¿¡«]?[A-ZÁÉÍÓÚÑ][^\s]*\s/.test(t));
}

describe("usted siempre", () => {
  const archivos = componentes();
  const porArchivo = new Map(
    archivos.map((f) => [f, hallazgos(readFileSync(f, "utf8"), PATRONES)]),
  );

  it("el censo ve el proyecto entero (anti-vacuidad)", () => {
    expect(archivos.length).toBeGreaterThan(100);
  });

  it("el marcador distingue tú de usted y respeta las tildes", () => {
    expect(hallazgos("<p>Sube tu archivo</p>", PATRONES)).toHaveLength(1);
    expect(hallazgos("<p>Suba su archivo</p>", PATRONES)).toHaveLength(0);
    expect(hallazgos("<p>Está al día</p>", PATRONES)).toHaveLength(0);
    expect(hallazgos("<p>Estás al día</p>", PATRONES)).toHaveLength(1);
    expect(hallazgos("<p>Tutela</p>", PATRONES)).toHaveLength(0);
    expect(hallazgos('<p>{ok ? "Tu usuario" : "Su usuario"}</p>', PATRONES)).toHaveLength(1);
  });

  it("ningún componente fuera de la lista tutea", () => {
    const nuevos = archivos
      .filter((f) => !EXCEPCIONES.includes(f))
      .flatMap((f) =>
        porArchivo.get(f).map((h) => `${f}:${h.linea} «${h.coincide}» — ${h.texto.slice(0, 100)}`),
      );
    expect(nuevos, "Escriba en usted: «suba», «su», «puede», no «sube», «tu», «puedes».").toEqual(
      [],
    );
  });

  it("la lista de excepciones solo tiene archivos que todavía incumplen", () => {
    const sobran = EXCEPCIONES.filter((f) => !(porArchivo.get(f)?.length > 0));
    expect(sobran, "Estos archivos ya cumplen: quítelos de EXCEPCIONES.").toEqual([]);
  });

  // «Escribe al menos 2 caracteres»: lo exige `anulaciones-page.test.js`.
  const MENSAJE_PENDIENTE = "src/routes/(app)/anulaciones/+page.svelte";

  it("los mensajes que salen del código tampoco tutean", () => {
    const js = execSync(
      "find src -name '*.js' -not -name '*.test.js' -not -path '*/textos/*' -not -name '*.generated.js'",
      { encoding: "utf-8" },
    )
      .trim()
      .split("\n");
    const todos = [...archivos, ...js].flatMap((f) => mensajes(f).map((t) => ({ f, t })));
    expect(todos.length).toBeGreaterThan(800);
    const nuevos = todos
      .filter(({ f, t }) => f !== MENSAJE_PENDIENTE && PATRONES[0].test(t))
      .map(({ f, t }) => `${f}: ${t.slice(0, 100)}`);
    expect(nuevos).toEqual([]);
  });
});
