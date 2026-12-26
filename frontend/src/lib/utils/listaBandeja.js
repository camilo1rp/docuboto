// Docuboto — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
// Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
// Contacto: aurigadl@gmail.com
//
// Software libre: este archivo se distribuye bajo la Licencia Pública General
// Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
// conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
// SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.

/**
 * listaBandeja.js — qué pide la Lista de la Bandeja al servidor (CR-001 UI-42).
 *
 * Los filtros rápidos son rangos de `due_date` sobre los radicados abiertos. El límite de
 * «Vencen pronto» sale de los umbrales y del calendario de la entidad: aquí no se cuentan
 * días hábiles (ADR-057 §4).
 */

export const ESTADOS_ABIERTOS = ["registered", "distributed", "in_progress"];

/** @typedef {""|"vencidos"|"pronto"|"semana"} FiltroVence */

/** @type {{ valor: FiltroVence, etiqueta: string }[]} */
export const FILTROS_VENCE = [
  { valor: "vencidos", etiqueta: "Vencidos" },
  { valor: "pronto", etiqueta: "Vencen pronto" },
  { valor: "semana", etiqueta: "Esta semana" },
  { valor: "", etiqueta: "Todos" },
];

/** @param {unknown} v @returns {FiltroVence} */
export const filtroVence = (v) =>
  FILTROS_VENCE.find((f) => f.valor === v)?.valor ?? /** @type {FiltroVence} */ ("");

/** Un estado que no es de radicado abierto no admite filtro por vencimiento. */
export const estadoAbierto = (/** @type {string} */ estado) =>
  estado === "" || ESTADOS_ABIERTOS.includes(estado);

/** El día de hoy en Colombia, sea cual sea la zona del equipo. */
export function hoyEnColombia(ahora = new Date()) {
  return new Intl.DateTimeFormat("en-CA", { timeZone: "America/Bogota" }).format(ahora);
}

/** Suma días del calendario a una fecha pura. @param {string} fecha @param {number} dias */
export function sumarDias(fecha, dias) {
  const d = new Date(`${fecha}T00:00:00Z`);
  d.setUTCDate(d.getUTCDate() + dias);
  return d.toISOString().slice(0, 10);
}

/**
 * Último día que el semáforo pinta amarillo o naranja: la víspera del día hábil que sigue
 * al umbral. Así entra también un vencimiento puesto en fin de semana.
 *
 * @param {(ruta: string) => Promise<Response>} pedir ruta bajo `/api/v1`
 * @param {string} hoy
 */
export async function limiteDePronto(pedir, hoy) {
  const param = await pedir("/config/params/deadline_thresholds");
  // Se lee también si falla: una respuesta sin leer deja la conexión abierta.
  const cuerpo = await param.json().catch(() => null);
  const umbral = param.ok ? cuerpo?.value?.yellow : undefined;
  const dias = (Number.isInteger(umbral) ? umbral : 5) + 1;
  const res = await pedir(`/business-days/calculate?from=${hoy}&days=${dias}`);
  if (!res.ok) throw await res.json().catch(() => ({}));
  return sumarDias((await res.json()).due_date, -1);
}

/**
 * @param {FiltroVence} vence
 * @param {string} hoy
 * @param {string} [limitePronto]
 * @returns {{ due_from?: string, due_to?: string }}
 */
export function rangoDeVence(vence, hoy, limitePronto) {
  if (vence === "vencidos") return { due_to: sumarDias(hoy, -1) };
  if (vence === "pronto") return { due_from: hoy, due_to: limitePronto };
  if (vence === "semana") {
    const dia = new Date(`${hoy}T00:00:00Z`).getUTCDay();
    return { due_from: hoy, due_to: sumarDias(hoy, (7 - dia) % 7) };
  }
  return {};
}

/**
 * Consulta de `GET /documents`. Lo abierto va por vencimiento, con lo vencido primero; lo
 * demás, por fecha de radicación, porque su plazo ya no corre.
 *
 * @param {{ docType?: string, status?: string, vence?: FiltroVence, page?: number,
 *           size: number, hoy: string, limitePronto?: string, dependencia?: number }} f
 */
export function consultaLista({ docType, status = "", vence = "", page = 1, size, hoy, ...resto }) {
  const params = new URLSearchParams({ page: String(page), size: String(size) });
  if (docType) params.set("doc_type", docType);
  if (resto.dependencia) params.set("ubicacion_dept_code", String(resto.dependencia));
  if (!estadoAbierto(status)) {
    if (status !== "todos") params.set("status", status);
    return params;
  }
  for (const estado of status ? [status] : ESTADOS_ABIERTOS) params.append("status", estado);
  params.set("order_by", "due_date");
  params.set("order_dir", "asc");
  for (const [clave, valor] of Object.entries(rangoDeVence(vence, hoy, resto.limitePronto))) {
    if (valor) params.set(clave, valor);
  }
  return params;
}

/**
 * @typedef {{ docType?: string, status?: string, vence?: FiltroVence, page?: number }} Filtros
 */

/**
 * Pide una página de la Lista; igual en el servidor y en el navegador.
 *
 * @param {(ruta: string) => Promise<Response>} pedir
 * @param {Filtros & { size: number }} filtros
 */
export async function pedirLista(pedir, filtros) {
  const hoy = hoyEnColombia();
  const limitePronto = filtros.vence === "pronto" ? await limiteDePronto(pedir, hoy) : undefined;
  return pedir(`/documents?${consultaLista({ ...filtros, hoy, limitePronto })}`);
}

/**
 * La dirección que refleja los filtros, sin tocar los demás parámetros (p. ej. `vista`).
 *
 * @param {string} busqueda
 * @param {Filtros} filtros
 */
export function urlDeLista(busqueda, { docType, status, vence, page = 1 }) {
  const params = new URLSearchParams(busqueda);
  const valores = { doc_type: docType, status, vence, page: page > 1 ? String(page) : "" };
  for (const [clave, valor] of Object.entries(valores)) {
    if (valor) params.set(clave, valor);
    else params.delete(clave);
  }
  return `?${params}`;
}

/**
 * `limiteDePronto` una vez por día y persona: son dos consultas que casi nunca cambian, y
 * la cuota del servidor es por persona. Sin almacén (modo privado) se pide y ya.
 *
 * @param {(ruta: string) => Promise<Response>} pedir
 * @param {string} hoy
 * @param {string|null} persona
 */
export async function limiteDeProntoGuardado(pedir, hoy, persona) {
  const clave = `docuboto:vence-pronto:${persona}:${hoy}`;
  try {
    const guardado = persona && sessionStorage.getItem(clave);
    if (guardado) return guardado;
  } catch {
    /* sin almacén */
  }
  const limite = await limiteDePronto(pedir, hoy);
  try {
    if (persona) sessionStorage.setItem(clave, limite);
  } catch {
    /* sin almacén */
  }
  return limite;
}

/**
 * Cuántos radicados abiertos hay en cada filtro por vencimiento. El servidor da el total
 * en `X-Total-Count`; se pide una fila de cada uno. «Todos» solo si no se conoce ya.
 *
 * @param {(ruta: string) => Promise<Response>} pedir
 * @param {{ docType?: string, hoy: string, limitePronto: string, todos?: number|null }} f
 * @returns {Promise<Record<string, number>>}
 */
export async function contarPorVence(pedir, { docType, hoy, limitePronto, todos = null }) {
  const pares = await Promise.all(
    FILTROS_VENCE.map(async ({ valor }) => {
      if (valor === "" && todos !== null) return /** @type {[string, number]} */ (["", todos]);
      const q = consultaLista({ docType, vence: valor, size: 1, hoy, limitePronto });
      const res = await pedir(`/documents?${q}`);
      // Solo interesa la cabecera, pero sin leer el cuerpo la conexión queda abierta.
      await res.arrayBuffer();
      const total = res.ok ? res.headers.get("X-Total-Count") : null;
      return /** @type {[string, number]} */ ([valor, total === null ? NaN : Number(total)]);
    }),
  );
  return Object.fromEntries(pares.filter(([, n]) => Number.isFinite(n)));
}
