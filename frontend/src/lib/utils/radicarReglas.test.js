// Docuboto — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
// Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
// Contacto: aurigadl@gmail.com
//
// Software libre: este archivo se distribuye bajo la Licencia Pública General
// Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
// conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
// SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.

import { describe, it, expect } from "vitest";
import { nuevoAnexo, valoresIniciales } from "$lib/stores/radicarForm.js";
import {
  PASO,
  comienzo,
  empiezaPorDocumento,
  erroresDeAnexos,
  erroresDePaso,
  erroresDeVentanilla,
} from "./radicarReglas.js";

/** @param {Record<string, any>} f @returns {any} */
const form = (f = {}) => ({ ...valoresIniciales(), ...f });
const ctx = (extra = {}) => ({
  form: form(),
  anexos: [],
  plantilla: null,
  modoEntrada: /** @type {const} */ (""),
  lectura: "",
  ...extra,
});
const archivo = () => new File(["x"], "a.pdf", { type: "application/pdf" });

describe("empezar por un documento (UI-22)", () => {
  it("solo con proveedor de inteligencia", () => {
    expect(empiezaPorDocumento({ intelligence_provider: "ppi" })).toBe(true);
    expect(empiezaPorDocumento({ intelligence_provider: "local" })).toBe(false);
    expect(empiezaPorDocumento(undefined)).toBe(false);
  });

  it("sin él, quien radica entradas abre en ventanilla y los demás en el tipo", () => {
    expect(comienzo({ permissions: ["PERM_RADI_ENTRADA"] })).toEqual({
      docType: "E",
      paso: PASO.DATOS,
    });
    expect(comienzo({ permissions: ["PERM_RADI_SALIDA"] })).toEqual({
      docType: "",
      paso: PASO.TIPO,
    });
  });

  it("con él, el primer paso sigue siendo el documento", () => {
    const u = { intelligence_provider: "ppi", permissions: ["PERM_RADI_ENTRADA"] };
    expect(comienzo(u).paso).toBe(PASO.DOCUMENTO);
  });
});

describe("erroresDePaso", () => {
  it("Documento pide elegir, o esperar a la lectura", () => {
    expect(erroresDePaso(PASO.DOCUMENTO, ctx()).entry).toMatch(/Elija/);
    expect(erroresDePaso(PASO.DOCUMENTO, ctx({ modoEntrada: "file" })).entry).toMatch(/Espere/);
    expect(erroresDePaso(PASO.DOCUMENTO, ctx({ modoEntrada: "file", lectura: "indexed" }))).toEqual(
      {},
    );
    expect(erroresDePaso(PASO.DOCUMENTO, ctx({ modoEntrada: "form" }))).toEqual({});
  });

  it("Tipo exige elegir uno", () => {
    expect(erroresDePaso(PASO.TIPO, ctx())).toHaveProperty("docType");
    expect(erroresDePaso(PASO.TIPO, ctx({ form: form({ docType: "S" }) }))).toEqual({});
  });

  it.each([
    ["E", ["destDeptCode", "docClass", "senderName", "subject"]],
    ["I", ["destDeptCode", "docClass", "subject"]],
    ["S", ["docClass", "originDeptCode", "subject"]],
  ])("los datos mínimos de %s son los que exige el servidor", (docType, campos) => {
    const e = erroresDePaso(PASO.DATOS, ctx({ form: form({ docType }) }));
    expect(Object.keys(e).sort()).toEqual(campos);
  });

  it("TRD y Flujo no exigen nada", () => {
    expect(erroresDePaso(PASO.TRD, ctx())).toEqual({});
    expect(erroresDePaso(PASO.FLUJO, ctx())).toEqual({});
  });
});

describe("erroresDeVentanilla", () => {
  const completa = {
    docType: "E",
    subject: "Petición",
    docClass: "PET",
    senderName: "Ana",
    destDeptCode: "100",
  };

  it("con lo mínimo no falta nada", () => {
    expect(erroresDeVentanilla(ctx({ form: form(completa) }))).toEqual({});
  });

  it("dice los obligatorios de la plantilla que siguen vacíos, y solo esos", () => {
    const plantilla = {
      json_schema: {
        required: ["medio", "guia"],
        properties: { medio: {}, guia: {}, otro: {} },
      },
    };
    const f = form({ ...completa, extraMetadata: { medio: " ", guia: "123", otro: "" } });
    expect(Object.keys(erroresDeVentanilla(ctx({ form: f, plantilla })))).toEqual(["meta_medio"]);
  });
});

describe("erroresDeAnexos", () => {
  it("distingue subiendo, sin subir y con error", () => {
    const a = nuevoAnexo(archivo());
    expect(erroresDeAnexos([{ ...a, uploading: true }]).anexos).toMatch(/Espere/);
    expect(erroresDeAnexos([a]).anexos).toMatch(/1 archivo\(s\) sin subir/);
    expect(erroresDeAnexos([{ ...a, error: "no" }]).anexos).toMatch(/con error/);
    expect(erroresDeAnexos([nuevoAnexo(archivo(), "f-1")])).toEqual({});
  });
});
