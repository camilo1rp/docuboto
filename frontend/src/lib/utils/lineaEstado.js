// Docuboto — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
// Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
// Contacto: aurigadl@gmail.com
//
// Software libre: este archivo se distribuye bajo la Licencia Pública General
// Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
// conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
// SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.

/**
 * Línea de estado de una respuesta: Borrador → Visto bueno → Firma → Envío
 * (CR-001 UI-45, ADR-057 §5).
 *
 * Solo afirma lo que el servidor confirma. En los datos que se consultan aparte
 * (`circuito`, `envios`, `firmas`), `undefined` es «no se pudo saber» y se dice
 * así; `null` o vacío es «se preguntó y no hay».
 *
 * El servidor solo devuelve el circuito ABIERTO: uno ya firmado responde igual que
 * uno que nunca existió. Por eso, sin circuito, Firma dice «Sin firma pendiente» y
 * no «Firmado».
 */

/**
 * @typedef {'hecho'|'actual'|'pendiente'|'sin_dato'} EstadoPaso
 * @typedef {{ clave: string, titulo: string, estado: EstadoPaso, detalle: string }} Paso
 * @typedef {{ texto: string, href: string, permiso: string }} Siguiente
 * @typedef {{ rol: string, estado: string }} Turno
 */

const ENVIO_FALLIDO = ["devuelto", "fallido"];

/**
 * @param {object} a
 * @param {{ id: string, estado: string }|null} [a.borrador]  `null`: se radicó sin borrador.
 * @param {string} [a.tipo]                    `S` o `I`; un Interno no se envía.
 * @param {{ items?: Turno[] }|null} [a.circuito]  circuito abierto
 * @param {{ estado: string }[]} [a.envios]
 * @param {unknown[]} [a.firmas]               constancias de firma del radicado
 * @returns {{ pasos: Paso[], siguiente: Siguiente|null }}
 */
export function lineaEstado({ borrador = null, tipo = "S", circuito, envios, firmas }) {
  const estado = borrador?.estado ?? "radicado";
  const redactando = estado === "borrador";
  const radicado = estado === "radicado";

  const turnos = circuito?.items ?? [];
  const vistos = turnos.filter((t) => t.rol === "visto_bueno");
  const vistosDados = vistos.filter((t) => t.estado !== "pendiente").length;
  const faltanVistos = vistosDados < vistos.length;
  const faltaFirma = turnos.some((t) => t.rol !== "visto_bueno" && t.estado === "pendiente");

  /** @type {Paso[]} */
  const pasos = [
    {
      clave: "borrador",
      titulo: "Borrador",
      estado: redactando ? "actual" : "hecho",
      detalle: redactando ? "En redacción" : radicado ? "Radicado" : "Aprobado",
    },
  ];

  /** @param {EstadoPaso} e @param {string} detalle */
  const visto = (e, detalle) =>
    pasos.push({ clave: "visto_bueno", titulo: "Visto bueno", estado: e, detalle });
  if (circuito === undefined) visto("sin_dato", "No se pudo consultar");
  else if (vistos.length > 0)
    visto(faltanVistos ? "actual" : "hecho", `${vistosDados} de ${vistos.length}`);
  else if (redactando) visto("pendiente", "Pendiente");
  else if (borrador) visto("hecho", "Borrador aprobado");
  else visto("sin_dato", "Sin registro");

  /** @param {EstadoPaso} e @param {string} detalle */
  const firma = (e, detalle) => pasos.push({ clave: "firma", titulo: "Firma", estado: e, detalle });
  if (faltaFirma) firma(faltanVistos ? "pendiente" : "actual", "Por firmar");
  else if ((firmas?.length ?? 0) > 0) firma("hecho", "Firmado");
  else if (circuito === undefined) firma("sin_dato", "No se pudo consultar");
  else if (redactando) firma("pendiente", "Pendiente");
  else firma("sin_dato", "Sin firma pendiente");

  const enviado = (envios ?? []).some((e) => !ENVIO_FALLIDO.includes(e.estado));
  if (tipo === "S") {
    /** @param {EstadoPaso} e @param {string} detalle */
    const envio = (e, detalle) =>
      pasos.push({ clave: "envio", titulo: "Envío", estado: e, detalle });
    if (!radicado) envio("pendiente", "Después de radicar");
    else if (envios === undefined) envio("sin_dato", "No se pudo consultar");
    else if (envios.some((e) => e.estado === "entregado")) envio("hecho", "Entregado");
    else if (enviado) envio("hecho", "Enviado");
    else if (envios.length > 0) envio("actual", "Devuelto");
    else envio("actual", "Por enviar");
  }

  /** @type {Siguiente|null} */
  let siguiente = null;
  if (faltanVistos || faltaFirma) {
    siguiente = {
      texto: faltanVistos ? "Dar el visto bueno" : "Firmar",
      href: "/firmas",
      permiso: "PERM_FIRMA",
    };
  } else if (borrador && !radicado) {
    siguiente = {
      texto: redactando ? "Terminar y aprobar el borrador" : "Radicar la respuesta",
      href: `/borradores?id=${encodeURIComponent(borrador.id)}`,
      permiso: "PERM_RADI",
    };
  } else if (tipo === "S" && envios !== undefined && !enviado) {
    siguiente = { texto: "Registrar el envío", href: "/envios", permiso: "PERM_RADI_SALIDA" };
  }

  return { pasos, siguiente };
}

/**
 * Lee un dato de la línea. 404 es «no hay» (`vacio`); cualquier otro fallo es
 * «no se pudo saber» (`undefined`).
 * @param {string} url
 * @param {any} vacio
 */
async function leer(url, vacio) {
  try {
    const res = await fetch(url);
    if (res.status === 404) return vacio;
    return res.ok ? await res.json() : undefined;
  } catch {
    return undefined;
  }
}

/** @param {'radicado'|'borrador'} tipo @param {string} id */
export const leerCircuito = (tipo, id) =>
  leer(
    `/api/v1/signature/requests?${new URLSearchParams({ objeto_tipo: tipo, objeto_id: id })}`,
    null,
  );

/** Un 404 aquí es un radicado que no se alcanza a ver, no uno sin envíos.
 * @param {string} id */
export const leerEnvios = (id) =>
  leer(`/api/v1/documents/${encodeURIComponent(id)}/envios`, undefined);

/** @param {string} id */
export const leerFirmas = (id) =>
  leer(`/api/v1/documents/${encodeURIComponent(id)}/signatures`, undefined);

/**
 * El borrador vivo que responde a una entrada, o `null`. Se piden solo los
 * estados sin radicar: la lista completa trae todos los de la entidad con su
 * cuerpo, y crece sin límite.
 * @param {string} padreId
 */
export async function leerBorradorDeRespuesta(padreId) {
  const listas = await Promise.all(
    ["borrador", "aprobado"].map((estado) => leer(`/api/v1/borradores?estado=${estado}`, [])),
  );
  const todos = listas.flatMap((l) => (Array.isArray(l) ? l : []));
  return todos.find((b) => b.radicado_padre_id === padreId) ?? null;
}

/** @param {string} id */
export const leerBorrador = (id) => leer(`/api/v1/borradores/${encodeURIComponent(id)}`, null);
