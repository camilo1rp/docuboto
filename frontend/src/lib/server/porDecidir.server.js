// Docuboto — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
// Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
// Contacto: aurigadl@gmail.com
//
// Software libre: este archivo se distribuye bajo la Licencia Pública General
// Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
// conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
// SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.

/**
 * porDecidir.server.js — lo que espera a quien firma: turnos de firma y visto bueno, y lo
 * vencido de su dependencia (CR-001 UI-49, ADR-057 §1).
 *
 * Son consultas que ya existían. Cada una falla por su lado: que no respondan las firmas no
 * esconde los vencidos.
 */
import { mensajeError } from "$lib/utils/apiError.js";
import { consultaLista, hoyEnColombia, limiteDePronto } from "$lib/utils/listaBandeja.js";
import { codigosDeDependenciasDelUsuario } from "$lib/utils/tenencia.js";

const FILAS = 5;

/**
 * El límite de «por vencer» cambia una vez al día y es de la entidad, no de la persona:
 * recordarlo ahorra dos consultas por visita, que cuentan en la cuota de cada una.
 * @type {Map<string, { limite: string, hasta: number }>}
 */
const limites = new Map();
const RECORDAR_MS = 10 * 60_000;

/**
 * @param {(ruta: string) => Promise<Response>} pedir
 * @param {string} entidad
 * @param {string} hoy
 */
async function limiteRecordado(pedir, entidad, hoy) {
  const clave = `${entidad}:${hoy}`;
  const previo = limites.get(clave);
  if (previo && previo.hasta > Date.now()) return previo.limite;
  const limite = await limiteDePronto(pedir, hoy);
  limites.clear();
  limites.set(clave, { limite, hasta: Date.now() + RECORDAR_MS });
  return limite;
}

/** @param {Response} res */
async function lista(res) {
  const cuerpo = await res.json().catch(() => null);
  if (!res.ok) throw new Error(mensajeError(cuerpo ?? {}, "No se pudo consultar."));
  const items = Array.isArray(cuerpo) ? cuerpo : (cuerpo?.items ?? []);
  return {
    items,
    total: Number(res.headers.get("X-Total-Count") ?? cuerpo?.total ?? items.length),
  };
}

/** @param {Promise<{ items: any[], total: number }>} consulta */
const oError = (consulta) =>
  consulta.then(
    (r) => ({ ...r, error: null }),
    (e) => ({ items: [], total: 0, error: e?.message || "No se pudo consultar." }),
  );

/**
 * @param {(ruta: string) => Promise<Response>} pedir ruta bajo `/api/v1`
 * @param {any} user sesión, con `permissions`, `context` y `dependencias`
 * @returns {Promise<null | {
 *   dependencia: { codigo: number, nombre: string } | null,
 *   firmas: { items: any[], total: number, error: string|null },
 *   vencidos: { items: any[], total: number, error: string|null },
 *   porVencer: number | null,
 * }>} `null` si la persona no firma: el bloque es del jefe
 */
export async function cargarPorDecidir(pedir, user) {
  if (!(user?.permissions ?? []).includes("PERM_FIRMA")) return null;
  const hoy = hoyEnColombia();
  const codigo = user.context?.active_depe_id ?? codigosDeDependenciasDelUsuario(user)[0] ?? null;

  const firmas = oError(pedir(`/signature/pending?page=1&size=${FILAS}`).then((r) => lista(r)));
  if (!codigo) {
    const nada = { items: [], total: 0, error: null };
    return { dependencia: null, firmas: await firmas, vencidos: nada, porVencer: null };
  }

  /** @param {any} f */
  const contar = (f) =>
    pedir(`/documents?${consultaLista({ hoy, dependencia: codigo, ...f })}`).then((r) => lista(r));
  const porVencer = limiteRecordado(pedir, user.tenant_slug ?? "", hoy)
    .then((limitePronto) => contar({ vence: "pronto", size: 1, limitePronto }))
    .then((r) => r.total)
    .catch(() => null);
  const vencidos = oError(contar({ vence: "vencidos", size: FILAS }));

  const nombre =
    (user.dependencias ?? []).find((/** @type {any} */ d) => d.codigo === codigo)?.nombre ??
    "su dependencia";
  return {
    dependencia: { codigo, nombre },
    firmas: await firmas,
    vencidos: await vencidos,
    porVencer: await porVencer,
  };
}

/** Solo para las pruebas. */
export function olvidarLimites() {
  limites.clear();
}
