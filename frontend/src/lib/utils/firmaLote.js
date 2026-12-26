// Docuboto — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
// Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
// Contacto: aurigadl@gmail.com
//
// Software libre: este archivo se distribuye bajo la Licencia Pública General
// Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
// conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
// SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.

/**
 * firmaLote.js — por qué no se firmaron algunos documentos de un lote.
 *
 * El servidor da un código por documento (`firma_xades_requerida`, `2fa_requerido`…): en
 * pantalla va su mensaje, una sola vez aunque se repita.
 */
import { mensajeError } from "$lib/utils/apiError.js";

/** @param {{ detalle?: string|null }[]} omitidos */
export function motivosDeOmision(omitidos) {
  const motivos = omitidos
    .filter((o) => o.detalle)
    .map((o) =>
      mensajeError(
        { error: o.detalle },
        "Algún documento se debe firmar uno por uno, desde su detalle.",
      ),
    );
  return [...new Set(motivos)].join(" ");
}
