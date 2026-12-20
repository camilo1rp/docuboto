// Docuboto — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
// Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
// Contacto: aurigadl@gmail.com
//
// Software libre: este archivo se distribuye bajo la Licencia Pública General
// Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
// conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
// SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.

/**
 * Presentación de los instrumentos publicados (ADR-055): etiquetas y rutas.
 */

/** @type {Record<string, string>} */
export const DISPOSITION_LABELS = {
  CT: "Conservación total",
  E: "Eliminación",
  S: "Selección",
  M: "Microfilmación / digitalización",
};

/** @param {string|null|undefined} code */
export function dispositionLabel(code) {
  if (!code) return "—";
  return DISPOSITION_LABELS[code] ?? code;
}

/** @param {number|null|undefined} years */
export function yearsText(years) {
  if (years == null) return "—";
  return years === 1 ? "1 año" : `${years} años`;
}

/** Categoría de acceso de la TCA (ADR-055 §2). @type {Record<string, string>} */
export const ACCESS_CATEGORY_LABELS = {
  publica: "Pública",
  clasificada: "Clasificada",
  reservada: "Reservada",
};

/**
 * Plazo de una reserva en meses, en palabras: «5 años», «18 meses», «1 año y 6 meses».
 * @param {number | null | undefined} months
 */
export function termText(months) {
  if (months == null) return "—";
  const anios = Math.floor(months / 12);
  const meses = months % 12;
  const a = anios === 1 ? "1 año" : `${anios} años`;
  const m = meses === 1 ? "1 mes" : `${meses} meses`;
  if (anios === 0) return m;
  return meses === 0 ? a : `${a} y ${m}`;
}

/** @type {Record<string, string>} */
export const PINAR_STATUS_LABELS = { aprobado: "Aprobado", en_ejecucion: "En ejecución" };

/** @type {Record<string, string>} */
export const PROJECT_STATUS_LABELS = {
  planeado: "Planeado",
  en_curso: "En curso",
  terminado: "Terminado",
  cancelado: "Cancelado",
};

/** @type {Record<string, string>} */
export const PINAR_REF_LABELS = {
  ccd: "Cuadro de clasificación",
  trd: "Tabla de retención documental",
  fuid: "Inventario documental (FUID)",
  plan_preservacion: "Plan de preservación",
  plan_contingencia: "Plan de contingencia",
};

/** Instrumentos con página de detalle por código. */
export const SERIES_KINDS = /** @type {const} */ (["trd", "tvd"]);

/** @param {string} kind @param {string} code */
export function seriesPagePath(kind, code) {
  return `/instrumentos/${kind}/${encodeURIComponent(code)}`;
}

/**
 * Descarga por el proxy BFF único (ADR-056): la ruta pública de la app en el host
 * del frontend.
 * @param {string} tenant
 * @param {string} suffix p. ej. `/ccd.csv`
 */
export function downloadPath(tenant, suffix) {
  return `/api/v1/public/archive/instruments/${encodeURIComponent(tenant)}${suffix}`;
}
