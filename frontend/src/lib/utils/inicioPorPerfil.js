// Docuboto — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
// Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
// Contacto: aurigadl@gmail.com
//
// Software libre: este archivo se distribuye bajo la Licencia Pública General
// Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
// conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
// SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.

/**
 * Pantalla de inicio según lo que la persona puede hacer (CR-001 UI-62, ADR-057 §1).
 * No hay un rol nuevo: sale de los permisos que ya tiene.
 */

import { ROUTES } from "./config.js";

/**
 * Ventanilla: radica entradas y no tramita, no firma ni administra.
 * @param {string[]} permisos
 */
export function esVentanilla(permisos) {
  return (
    permisos.includes("PERM_RADI_ENTRADA") &&
    !["PERM_TRAMITAR", "PERM_FIRMA", "USUA_PERM_ADMIN"].some((p) => permisos.includes(p))
  );
}

/**
 * @param {string[]|null|undefined} permisos `null` = no se pudieron leer: el panel,
 *   que es la única pantalla que todos pueden abrir.
 * @returns {string}
 */
export function inicioPorPerfil(permisos) {
  if (!permisos) return ROUTES.dashboard;
  if (esVentanilla(permisos)) return ROUTES.radicar;
  // La Bandeja pide `PERM_RADI`: sin él, llevaría a una pantalla sin permiso.
  if (permisos.includes("PERM_FIRMA") || !permisos.includes("PERM_RADI")) return ROUTES.dashboard;
  return ROUTES.bandeja;
}
