// Docuboto — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
// Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
// Contacto: aurigadl@gmail.com
//
// Software libre: este archivo se distribuye bajo la Licencia Pública General
// Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
// conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
// SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.

/**
 * sesionTerminada.js — distinguir «su sesión terminó» de «nunca ha entrado» (CR-001 UI-15).
 *
 * La sesión vence a los 30 minutos sin uso o a las 12 horas, y para entonces el navegador
 * pudo haber borrado ya sus cookies: el caso de todas las mañanas. Esta marca dura más y no
 * lleva ningún dato ni da acceso a nada. Se pone al ingresar y se quita al cerrar sesión, que
 * es cuando la persona sí sabe que salió.
 */
import { dev } from "$app/env";

const MARCA = "op_hubo_sesion";
const OPCIONES = /** @type {const} */ ({
  path: "/",
  httpOnly: true,
  secure: !dev,
  sameSite: "lax",
});

/** @param {import('@sveltejs/kit').Cookies} cookies */
export function marcarSesion(cookies) {
  cookies.set(MARCA, "1", { ...OPCIONES, maxAge: 7 * 24 * 60 * 60 });
}

/** @param {import('@sveltejs/kit').Cookies} cookies */
export function olvidarSesion(cookies) {
  cookies.delete(MARCA, OPCIONES);
}

/** @param {import('@sveltejs/kit').Cookies} cookies */
export const huboSesion = (cookies) => cookies.get(MARCA) === "1";
