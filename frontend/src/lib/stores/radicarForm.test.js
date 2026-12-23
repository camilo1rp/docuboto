// Docuboto — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
// Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
// Contacto: aurigadl@gmail.com
//
// Software libre: este archivo se distribuye bajo la Licencia Pública General
// Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
// conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
// SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.

import { describe, it, expect } from "vitest";
import { get } from "svelte/store";
import {
  actoresPayload,
  construirPayload,
  crearFormularioRadicar,
  formatSize,
  nuevoAnexo,
  textoPlano,
  valoresIniciales,
} from "./radicarForm.js";

const archivo = (nombre = "a.pdf") => new File(["x"], nombre, { type: "application/pdf" });

describe("crearFormularioRadicar", () => {
  it("cada página tiene su propio estado: escribir en uno no toca otro", () => {
    const a = crearFormularioRadicar();
    const b = crearFormularioRadicar();
    a.update((f) => ({ ...f, subject: "Derecho de petición" }));
    expect(get(b).subject).toBe("");
  });

  it("reiniciar vuelve a los valores iniciales, sin compartir listas", () => {
    const f = crearFormularioRadicar({ docType: "E", subject: "x" });
    get(f).remitentes.push({ nombre: "Ana" });
    f.reiniciar();
    expect(get(f)).toEqual(valoresIniciales());
    expect(valoresIniciales().remitentes).toEqual([]);
  });
});

describe("actoresPayload", () => {
  it("una entrada manda el remitente como principal y «Sin decidir» como null", () => {
    const f = { ...valoresIniciales(), docType: "E", remitentes: [{ nombre: "Ana", canal: "" }] };
    expect(actoresPayload(/** @type {any} */ (f))).toEqual([
      { nombre: "Ana", canal: null, principal: true },
    ]);
  });

  it("un interno no lleva actores", () => {
    const f = { ...valoresIniciales(), docType: "I", remitentes: [{ nombre: "Ana" }] };
    expect(actoresPayload(/** @type {any} */ (f))).toEqual([]);
  });
});

describe("construirPayload", () => {
  it("el destino confirmado en Flujo manda sobre el de Datos", () => {
    const f = {
      ...valoresIniciales(),
      docType: "I",
      destDeptCode: "100",
      destDeptCodeFlujo: "200",
    };
    const p = construirPayload(/** @type {any} */ (f), { anexos: [], plantilla: null });
    expect(p.dest_dept_code).toBe(200);
  });

  it("en una entrada manda el destino que está en pantalla", () => {
    const f = { ...valoresIniciales(), docType: "E", destDeptCode: "100", destDeptCodeFlujo: "9" };
    const p = construirPayload(/** @type {any} */ (f), { anexos: [], plantilla: null });
    expect(p.dest_dept_code).toBe(100);
  });

  it("solo viajan los anexos subidos, y el primero es el principal", () => {
    const subido = nuevoAnexo(archivo("uno.pdf"), "f-1");
    const pendiente = nuevoAnexo(archivo("dos.pdf"));
    const p = construirPayload(/** @type {any} */ ({ ...valoresIniciales(), docType: "E" }), {
      anexos: [pendiente, subido],
      plantilla: null,
    });
    expect(p.anexos).toEqual([expect.objectContaining({ file_id: "f-1", es_principal: true })]);
  });

  it("solo viajan las claves de la plantilla, con su tipo", () => {
    const plantilla = {
      json_schema: { properties: { folios: { type: "integer" }, urgente: { type: "boolean" } } },
    };
    const f = {
      ...valoresIniciales(),
      docType: "E",
      extraMetadata: { folios: "3", urgente: "", ajena: "no viaja" },
    };
    const p = construirPayload(/** @type {any} */ (f), { anexos: [], plantilla });
    expect(p.metadata).toEqual({ folios: 3 });
  });
});

describe("textoPlano", () => {
  it("el editor vacío no deja etiquetas escritas", () => {
    expect(textoPlano("<p></p>")).toBe("");
  });
  it("conserva el texto y los párrafos", () => {
    expect(textoPlano("<p>Uno <b>dos</b></p><p>Tres</p>")).toBe("Uno dos\nTres");
  });
  it("un texto sin etiquetas queda igual, aunque lleve signos", () => {
    expect(textoPlano("folios < 10 & sellos")).toBe("folios < 10 & sellos");
  });
});

describe("nuevoAnexo y formatSize", () => {
  it("dos anexos nunca comparten identificador", () => {
    expect(nuevoAnexo(archivo()).id).not.toBe(nuevoAnexo(archivo()).id);
  });

  it("un anexo que ya está en el almacén nace subido", () => {
    expect(nuevoAnexo(archivo(), "f-9")).toMatchObject({ uploaded: true, fileId: "f-9" });
  });

  it("el tamaño se lee en B, KB o MB", () => {
    expect([formatSize(512), formatSize(2048), formatSize(3 * 1048576)]).toEqual([
      "512 B",
      "2.0 KB",
      "3.0 MB",
    ]);
  });
});
