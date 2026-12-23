// Docuboto — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
// Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
// Contacto: aurigadl@gmail.com
//
// Software libre: este archivo se distribuye bajo la Licencia Pública General
// Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
// conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
// SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.

/**
 * Autoguardado de Radicar en el navegador de quien radica (CR-001 UI-28).
 *
 * Escribe en `sessionStorage` tras un rato sin cambios, con una clave por
 * persona y entidad: recargar, o perder la sesión, no borra lo escrito. Se
 * pierde al cerrar la pestaña, que es lo que conviene a los datos de un
 * ciudadano en un equipo de ventanilla compartido.
 *
 * Los archivos no se guardan, solo sus nombres, para poder decir cuáles hay que
 * volver a adjuntar.
 */
import { valoresIniciales } from "$lib/stores/radicarForm.js";

const PREFIJO = "radicar:";
export const ESPERA_MS = 2000;

/** @typedef {{ form: import('$lib/stores/radicarForm.js').RadicarForm, anexos: string[] }} Borrador */

/**
 * ¿Hay algo que valga la pena recuperar? El tipo y el destino no cuentan: los
 * conserva «Radicar otro» y no los ha escrito nadie.
 *
 * @param {import('$lib/stores/radicarForm.js').RadicarForm} f
 */
export function tieneContenido(f) {
  return Boolean(
    f.subject.trim() ||
    f.senderName.trim() ||
    f.senderEntity.trim() ||
    f.docClass ||
    f.remitentes.length ||
    f.destinatarios.length ||
    f.observations.replace(/<[^>]*>/g, "").trim(),
  );
}

/**
 * @param {{ usuario: string, entidad: string, almacen?: Storage|null, espera?: number }} opciones
 */
export function crearAutoguardado({ usuario, entidad, almacen, espera = ESPERA_MS }) {
  const clave = `${PREFIJO}${usuario}:${entidad}`;
  /** @type {ReturnType<typeof setTimeout>|null} */
  let reloj = null;
  /** @type {Borrador|null} */
  let pendiente = null;
  let escrito = false;

  /** El almacenamiento puede estar lleno o prohibido: radicar no depende de él. */
  function intentar(accion) {
    try {
      const destino = almacen === undefined ? globalThis.sessionStorage : almacen;
      return destino ? accion(destino) : null;
    } catch {
      return null;
    }
  }

  function cancelar() {
    if (reloj) clearTimeout(reloj);
    reloj = null;
  }

  function guardarYa() {
    cancelar();
    if (!pendiente) return;
    const borrador = pendiente;
    pendiente = null;
    if (tieneContenido(borrador.form)) {
      intentar((s) => s.setItem(clave, JSON.stringify(borrador)));
      escrito = true;
    } else if (escrito) {
      // Quien vació el formulario no quiere recuperarlo. Lo que dejó una visita
      // anterior y aún no se ha ofrecido no se toca.
      intentar((s) => s.removeItem(clave));
    }
  }

  return {
    /** @param {Borrador} borrador */
    programar(borrador) {
      pendiente = borrador;
      cancelar();
      reloj = setTimeout(guardarYa, espera);
    },
    guardarYa,
    /** @returns {Borrador|null} */
    leer() {
      return intentar((s) => {
        // Lo que dejó otra persona en esta pestaña no se conserva.
        for (const k of Object.keys(s)) {
          if (k.startsWith(PREFIJO) && k !== clave) s.removeItem(k);
        }
        const guardado = JSON.parse(s.getItem(clave) ?? "null");
        if (!guardado?.form) return null;
        const form = { ...valoresIniciales(), ...guardado.form };
        return tieneContenido(form) ? { form, anexos: guardado.anexos ?? [] } : null;
      });
    },
    borrar() {
      cancelar();
      pendiente = null;
      intentar((s) => s.removeItem(clave));
    },
  };
}
