// Docuboto — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
// Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
// Contacto: aurigadl@gmail.com
//
// Software libre: este archivo se distribuye bajo la Licencia Pública General
// Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
// conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
// SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.

/**
 * semaforo.js — nombre, icono y tono de cada estado de un plazo, fuente única
 * (ADR-057 §4). El estado y los días los calcula el servidor (`deadline`): aquí no se
 * cuenta nada.
 */

/** @typedef {import('$lib/types/api.js').Deadline} Deadline */

/** @type {Record<Deadline["status"], { nombre: string, icono: string, tono: string, barra: string }>} */
export const SEMAFORO = {
  green: {
    nombre: "A tiempo",
    icono: "fa-circle-check",
    tono: "verde",
    barra: "var(--op-success)",
  },
  yellow: {
    nombre: "Por vencer",
    icono: "fa-clock",
    tono: "amarillo",
    barra: "var(--db-warn-line)",
  },
  orange: {
    nombre: "Próximo a vencer",
    icono: "fa-hourglass-half",
    tono: "naranja",
    barra: "var(--db-orange-line)",
  },
  red: {
    nombre: "Vencido",
    icono: "fa-circle-exclamation",
    tono: "rojo",
    barra: "var(--op-error)",
  },
  paused: {
    nombre: "Plazo suspendido",
    icono: "fa-circle-pause",
    tono: "neutro",
    barra: "var(--op-border)",
  },
  none: { nombre: "Sin plazo", icono: "fa-minus", tono: "neutro", barra: "var(--op-border)" },
};

/** @param {number} n */
const diasHabiles = (n) => `${n} ${n === 1 ? "día hábil" : "días hábiles"}`;

/**
 * Los días, en palabras. Vacío si no aportan: suspendido, sin plazo, o vencido sin que
 * haya corrido todavía un día hábil (venció el viernes y hoy es sábado).
 *
 * @param {Deadline|null|undefined} deadline
 */
export function diasSemaforo(deadline) {
  const dias = deadline?.business_days_left;
  if (dias === null || dias === undefined) return "";
  if (deadline?.status === "red") return dias === 0 ? "" : `hace ${diasHabiles(Math.abs(dias))}`;
  return `${dias === 1 ? "queda" : "quedan"} ${diasHabiles(dias)}`;
}

/**
 * «Por vencer · quedan 4 días hábiles». Vacío si el servidor no dio un estado conocido.
 *
 * @param {Deadline|null|undefined} deadline
 */
export function textoSemaforo(deadline) {
  const nombre = deadline ? SEMAFORO[deadline.status]?.nombre : undefined;
  if (!nombre) return "";
  const dias = diasSemaforo(deadline);
  return dias ? `${nombre} · ${dias}` : nombre;
}

/**
 * El plazo de un radicado que sigue en curso. Cerrado o anulado ya no corre: decir
 * «Vencido hace 200 días hábiles» de algo resuelto sería falso.
 *
 * @param {{ status?: string, deadline?: Deadline|null }|null|undefined} radicado
 * @returns {Deadline|null}
 */
export function plazoVigente(radicado) {
  if (!radicado || radicado.status === "closed" || radicado.status === "anulado") return null;
  return radicado.deadline ?? null;
}

/**
 * Orden de atención: lo vencido, luego lo que antes vence, y al final lo que no tiene
 * plazo o lo tiene suspendido. Los empates conservan el orden del servidor.
 *
 * @param {{ deadline?: Deadline|null }} a
 * @param {{ deadline?: Deadline|null }} b
 */
export function porVencimiento(a, b) {
  const peso = (/** @type {Deadline|null|undefined} */ d) =>
    d?.business_days_left === null || d?.business_days_left === undefined
      ? Number.MAX_SAFE_INTEGER
      : d.business_days_left - (d.status === "red" ? 0.5 : 0);
  return peso(a.deadline) - peso(b.deadline);
}
