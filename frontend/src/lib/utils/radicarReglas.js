// Docuboto — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
// Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
// Contacto: aurigadl@gmail.com
//
// Software libre: este archivo se distribuye bajo la Licencia Pública General
// Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
// conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
// SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.

/**
 * Reglas de Radicar (CR-001 PR-21): qué paso va primero y qué falta en cada uno.
 *
 * Son funciones puras: devuelven los errores por campo y la página decide dónde
 * mostrarlos. Los datos mínimos repiten los del servidor
 * (`document/core/datos_minimos.py`), que los vuelve a comprobar.
 */

export const PASO = Object.freeze({
  DOCUMENTO: 0,
  TIPO: 1,
  DATOS: 2,
  ANEXOS: 3,
  TRD: 4,
  FLUJO: 5,
});

export const NOMBRES_DE_PASO = [
  "Documento",
  "Tipo",
  "Metadatos",
  "Anexos",
  "Clasificación TRD",
  "Flujo / Destino",
];

/**
 * «Empezar por un documento» solo existe si la entidad tiene proveedor de
 * inteligencia: sin él no hay quien lea el archivo (ADR-057 §2, UI-22).
 *
 * @param {{ intelligence_provider?: string }|null|undefined} usuario
 */
export function empiezaPorDocumento(usuario) {
  return usuario?.intelligence_provider === "ppi";
}

/**
 * Con qué tipo y en qué paso abre Radicar. Quien puede radicar entradas abre en
 * la pantalla de ventanilla; los demás, en la elección del tipo.
 *
 * @param {{ intelligence_provider?: string, permissions?: string[] }|null|undefined} usuario
 * @returns {{ docType: 'E'|'', paso: number }}
 */
export function comienzo(usuario) {
  if (empiezaPorDocumento(usuario)) return { docType: "", paso: PASO.DOCUMENTO };
  if (usuario?.permissions?.includes("PERM_RADI_ENTRADA")) {
    return { docType: "E", paso: PASO.DATOS };
  }
  return { docType: "", paso: PASO.TIPO };
}

/**
 * @param {import('$lib/stores/radicarForm.js').RadicarForm} f
 * @returns {Record<string, string>}
 */
export function erroresDeDatos(f) {
  /** @type {Record<string, string>} */
  const e = {};
  if (!f.subject.trim()) e.subject = "El asunto es obligatorio";
  if (!f.docClass) e.docClass = "Elija el tipo documental";
  if (f.docType === "E" && !f.senderName.trim()) {
    e.senderName = "El nombre del remitente es obligatorio para Entradas";
  }
  if (f.docType === "S") {
    if (!f.originDeptCode) e.originDeptCode = "Elija la dependencia de la que sale";
  } else if (!f.destDeptCode) {
    e.destDeptCode = "Elija la dependencia destino";
  }
  return e;
}

/**
 * Campos obligatorios de la plantilla que siguen vacíos, con la clave
 * `meta_{propiedad}` con la que los pinta `MetadatosBloque`.
 *
 * @param {import('$lib/stores/radicarForm.js').RadicarForm} f
 * @param {any} plantilla
 * @returns {Record<string, string>}
 */
export function erroresDeMetadatos(f, plantilla) {
  /** @type {Record<string, string>} */
  const e = {};
  const propiedades = plantilla?.json_schema?.properties ?? {};
  for (const clave of plantilla?.json_schema?.required ?? []) {
    if (!(clave in propiedades)) continue;
    const valor = f.extraMetadata[clave];
    if (valor === undefined || valor === null || String(valor).trim() === "") {
      e[`meta_${clave}`] = "Este campo es obligatorio";
    }
  }
  return e;
}

/**
 * @param {import('$lib/stores/radicarForm.js').AnexoItem[]} anexos
 * @returns {Record<string, string>}
 */
export function erroresDeAnexos(anexos) {
  if (anexos.some((a) => a.uploading)) {
    return { anexos: "Espere a que terminen de subir los archivos." };
  }
  const pendientes = anexos.filter((a) => !a.uploaded && !a.error).length;
  if (pendientes > 0) {
    return {
      anexos: `Hay ${pendientes} archivo(s) sin subir. Use «Subir archivos» antes de continuar.`,
    };
  }
  const fallidos = anexos.filter((a) => a.error).length;
  if (fallidos > 0) {
    return { anexos: `Hay ${fallidos} archivo(s) con error. Quítelos o vuelva a subirlos.` };
  }
  return {};
}

/**
 * Lo que falta para avanzar desde un paso.
 *
 * @param {number} paso
 * @param {{
 *   form: import('$lib/stores/radicarForm.js').RadicarForm,
 *   anexos: import('$lib/stores/radicarForm.js').AnexoItem[],
 *   plantilla: any,
 *   modoEntrada: ''|'form'|'file',
 *   lectura: string,
 * }} ctx
 * @returns {Record<string, string>}
 */
export function erroresDePaso(paso, { form, anexos, plantilla, modoEntrada, lectura }) {
  switch (paso) {
    case PASO.DOCUMENTO:
      if (modoEntrada === "form" || (modoEntrada === "file" && lectura === "indexed")) return {};
      return {
        entry: modoEntrada
          ? "Espere a que termine la lectura del documento, o llene el formulario."
          : "Elija subir un documento o llenar el formulario.",
      };
    case PASO.TIPO:
      return form.docType ? {} : { docType: "Seleccione el tipo de radicado" };
    case PASO.DATOS:
      return { ...erroresDeDatos(form), ...erroresDeMetadatos(form, plantilla) };
    case PASO.ANEXOS:
      return erroresDeAnexos(anexos);
    default:
      return {};
  }
}

/**
 * Todo lo que falta en la pantalla de ventanilla, de una vez.
 *
 * @param {{ form: import('$lib/stores/radicarForm.js').RadicarForm, anexos: import('$lib/stores/radicarForm.js').AnexoItem[], plantilla: any }} ctx
 */
export function erroresDeVentanilla({ form, anexos, plantilla }) {
  return {
    ...erroresDeDatos(form),
    ...erroresDeMetadatos(form, plantilla),
    ...erroresDeAnexos(anexos),
  };
}
