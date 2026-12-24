// Docuboto — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
// Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
// Contacto: aurigadl@gmail.com
//
// Software libre: este archivo se distribuye bajo la Licencia Pública General
// Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
// conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
// SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.

/**
 * pendientes.js — Contadores del menú (CR-001 UI-61).
 *
 * El de la Bandeja NO se pregunta: `/workflows/inbox` deja un asiento de auditoría
 * por consulta, y un menú que lo pidiera solo diría que la persona consultó cuando
 * no lo hizo. Lo anotan el Inicio y el tablero con el total que ya trajeron. El de
 * Firmas sí se pregunta, como mucho una vez por minuto; esa lectura no deja asiento.
 *
 * `null` = no se sabe: no se pinta contador. Solo se escribe en el navegador; en el
 * servidor el módulo lo comparten todas las personas.
 */
import { writable } from "svelte/store";
import { browser } from "$app/env";

const VACIO = { bandeja: null, firmas: null };

/** @type {import('svelte/store').Writable<Record<string, number|null>>} */
export const pendientes = writable({ ...VACIO });

const CADA_MS = 60_000;
const CLAVE = "op-firmas-pendientes:";

/** @param {"bandeja"|"firmas"} cual @param {number} total */
export function anotarPendientes(cual, total) {
  if (!browser || !Number.isFinite(total)) return;
  pendientes.update((p) => ({ ...p, [cual]: total }));
}

/**
 * Lo último que se supo, en `sessionStorage`: sin esto, cada recarga de página
 * volvería a preguntar y gastaría la cuota de peticiones de la persona.
 * @param {string} quien
 * @returns {{ hora: number, total: number|null }|null}
 */
function recordado(quien) {
  try {
    return JSON.parse(sessionStorage.getItem(CLAVE + quien) ?? "null");
  } catch {
    return null;
  }
}

/**
 * @param {string[]} permisos
 * @param {string} quien  entidad y persona: el contador de una no es el de otra.
 */
export async function refrescarFirmas(permisos, quien) {
  if (!browser || !quien || !permisos.includes("PERM_FIRMA")) return;
  const previo = recordado(quien);
  if (previo && Date.now() - previo.hora < CADA_MS) {
    if (previo.total !== null) anotarPendientes("firmas", previo.total);
    return;
  }
  /** @param {number|null} total */
  const recordar = (total) => {
    try {
      sessionStorage.setItem(CLAVE + quien, JSON.stringify({ hora: Date.now(), total }));
    } catch {
      // Sin almacenamiento, se pregunta más a menudo.
    }
  };
  recordar(previo?.total ?? null);
  try {
    const res = await fetch("/api/v1/signature/pending?page=1&size=1");
    // El cuerpo se lee siempre: sin leerlo, el navegador deja la conexión abierta.
    const cuerpo = await res.json();
    if (!res.ok) return;
    recordar(Number(cuerpo.total));
    anotarPendientes("firmas", Number(cuerpo.total));
  } catch {
    // Sin contador; el menú sigue sirviendo.
  }
}

/** Para las pruebas y para un cambio de sesión sin recargar. */
export function olvidarPendientes() {
  pendientes.set({ ...VACIO });
}
