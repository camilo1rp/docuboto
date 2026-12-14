// Docuboto — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
// Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
// Contacto: aurigadl@gmail.com
//
// Software libre: este archivo se distribuye bajo la Licencia Pública General
// Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
// conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
// SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.

/**
 * El circuito de un borrador como `SolicitudCreate` de signature-service
 * (E23 Inc.4, RF-PRO-10).
 *
 * La pantalla compone TURNOS —persona y rol, en orden—; el contrato los quiere
 * como dos listas paralelas, `firmantes` y `roles`, que el backend exige de la
 * misma longitud y con al menos un turno de firma.
 *
 * **La huella NO viaja.** signature-service la resuelve él mismo contra el
 * borrador e ignora la del cuerpo: una huella que el llamante elige no vincula
 * a nadie. Que este cuerpo no tenga dónde ponerla es la garantía.
 */

/**
 * @param {string} borradorId
 * @param {string|null|undefined} titulo
 * @param {{firmante_id: string, rol: string}[]} turnos en orden
 */
export function circuitRequestBody(borradorId, titulo, turnos) {
  return {
    objeto_tipo: "borrador",
    objeto_id: borradorId,
    titulo: titulo || null,
    firmantes: turnos.map((t) => t.firmante_id),
    roles: turnos.map((t) => t.rol),
  };
}
