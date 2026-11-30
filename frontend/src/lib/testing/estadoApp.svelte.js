// Docuboto — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
// Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
// Contacto: aurigadl@gmail.com
//
// Software libre: este archivo se distribuye bajo la Licencia Pública General
// Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
// conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
// SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.

/**
 * Doble de `page` (`$app/state`) para los tests que navegan dentro de la misma
 * ruta. Es `$state`, como el real: reasignar `url` vuelve a ejecutar lo que la
 * lee. Un objeto plano dejaría el componente con la URL vieja y el test no
 * vería la navegación.
 *
 * @param {string} url
 */
export function paginaReactiva(url) {
  const pagina = $state({ url: new URL(url) });
  return pagina;
}
