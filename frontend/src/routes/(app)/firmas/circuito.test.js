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
 * Circuito de visto bueno y firma en la interfaz (E23 Inc.4, T-23).
 *
 * Que `/firmas` distinga aprobar de firmar. La otra mitad —que `/borradores`
 * pueda CREAR el circuito— la cubren `borradores/circuito-ui.test.js` y
 * `borradores/circuitRequest.test.js`.
 */
import { describe, it, expect } from "vitest";
import { readFileSync } from "node:fs";

const FIRMAS = readFileSync("src/routes/(app)/firmas/+page.svelte", "utf-8");

describe("el visto bueno desde la pantalla", () => {
  it("va al endpoint propio del visto bueno, no al de firmar", () => {
    // Aprobar NO es firmar: son dos rutas, y el revisor no compromete a la
    // entidad.
    expect(FIRMAS).toMatch(
      /fetch\(\s*`\/api\/v1\/signature\/requests\/\$\{encodeURIComponent\(selectedDetail\.solicitud_id\)\}\/vobo`/,
    );
  });

  it("solo manda el comentario, nunca un segundo factor", () => {
    // Es la decisión D-6: el visto bueno no lleva 2FA. `VistoBuenoRequest` no
    // tiene dónde ponerlo, y la pantalla tampoco lo envía.
    expect(FIRMAS).toContain("JSON.stringify({ comentario: fComentarioVobo.trim() || null })");
  });
});

describe("la pantalla de firmas separa aprobar de firmar", () => {
  it("ofrece el acto que corresponde al ROL del turno propio", () => {
    // Ofrecer los dos, o el equivocado, atribuiría a un revisor un compromiso
    // que no adquirió — que es justo lo que el rol existe para separar.
    //
    // Se acota a la fila de acciones y NO se busca en todo el archivo: con un
    // `[\s\S]*` sobre el fichero entero, la condición del bloque de la nota
    // y el botón de otro bloque casaban juntos, y sustituir la condición del
    // botón por `false` dejaba el test en verde. Cuarta vez en esta épica que
    // una aserción mide algo contiguo en vez de lo que afirma.
    const inicio = FIRMAS.indexOf('class="firma-detail__actions-row"');
    // El corte se busca DESDE `inicio`: «Rechazar» aparece antes en el fichero
    // (en el comentario de cabecera), y un `indexOf` desde 0 devolvía un rango
    // vacío que hacía pasar cualquier cosa.
    const fila = FIRMAS.slice(inicio, FIRMAS.indexOf("Rechazar", inicio));
    expect(fila).not.toBe("");
    expect(fila).toMatch(/\{#if esTurnoDeVistoBueno\}[\s\S]{0,400}Dar visto bueno/);
    expect(fila).toMatch(/\{:else\}[\s\S]{0,300}Firmar/);
  });

  it("enseña el rol de CADA turno, también los ya resueltos", () => {
    // Quien lea la cadena dentro de diez años tiene que poder distinguir quién
    // aprobó de quién firmó.
    expect(FIRMAS).toContain("firma-chain__rol");
    expect(FIRMAS).toContain("ROL_LABEL");
  });

  it("el rol se distingue por FORMA, no solo por color", () => {
    // Quien no distingue los dos tonos tiene que poder separar igualmente una
    // opinión de un compromiso de la entidad.
    expect(FIRMAS).toMatch(/&--firma \{[\s\S]*?font-weight/);
    expect(FIRMAS).toMatch(/&--firma \{[\s\S]*?border-color/);
  });

  it("dice al revisor que aprueba y no firma", () => {
    expect(FIRMAS).toContain("usted aprueba el documento");
  });
});
