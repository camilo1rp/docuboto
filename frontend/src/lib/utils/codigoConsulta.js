// Docuboto — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
// Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
// Contacto: aurigadl@gmail.com
//
// Software libre: este archivo se distribuye bajo la Licencia Pública General
// Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
// conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
// SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.

/**
 * codigoConsulta.js — el código de verificación en la dirección de `/consulta`.
 *
 * Va tras `#` y no como `?codigo=`: quien tiene el código ve el trámite sin identificarse,
 * y lo que sigue a `#` no viaja al servidor, así que no queda en sus registros ni en los de
 * un intermediario.
 */

const FORMA = /^[0-9a-f]{32}$/i;

/** @param {string} codigo */
export const enlaceConsulta = (codigo) => `/consulta#codigo=${encodeURIComponent(codigo)}`;

/**
 * @param {string} hash `location.hash`
 * @returns {string} el código, o vacío si no viene o no tiene su forma
 */
export function codigoDelEnlace(hash) {
  const codigo = new URLSearchParams(hash.replace(/^#/, "")).get("codigo") ?? "";
  return FORMA.test(codigo) ? codigo : "";
}
