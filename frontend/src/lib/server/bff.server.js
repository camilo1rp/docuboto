// Docuboto — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
// Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
// Contacto: aurigadl@gmail.com
//
// Software libre: este archivo se distribuye bajo la Licencia Pública General
// Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
// conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
// SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.

/**
 * El proxy BFF (ADR-056): uno, con lista blanca, en lugar de uno por endpoint.
 *
 * El navegador llama `/api/v1/…` en el host del frontend; esto reenvía a la app
 * con el token de la cookie `httpOnly` (`locals.accessToken`, D-05) si y solo si
 * el método y la ruta están en `RUTAS`, la tabla que genera `npm run rutas:bff`
 * desde el OpenAPI. Lo que no está, es 404 sin tocar la app.
 *
 * - **Sesión por defecto.** Una ruta no `publica` sin sesión es 401 antes de leer
 *   el cuerpo o llamar a nada. A una pública no se le manda el token.
 * - **Pasa tal cual.** Método, query, cuerpo (en flujo: los anexos no se cargan en
 *   memoria) y la respuesta con su código. El sobre `{error, detail, status}` de la
 *   app llega intacto: no hay una segunda traducción que pueda divergir.
 * - **Errores propios, en un solo sitio**: 502 si la app no contesta, 504 si no
 *   responde a tiempo (el tope lo pone `fetchTimeout.js` para toda llamada a la app).
 * - La identidad (inquilino, persona, canal) NO la manda el BFF: la app la saca del
 *   JWT y borra cualquier cabecera de identidad que llegue de fuera (ADR-047).
 */

import { json } from "@sveltejs/kit";

import { API_V1 } from "$lib/utils/config.server.js";
import { RUTAS } from "$lib/server/rutasBff.generated.js";

const PREFIJO = "/api/v1/";
const API_BASE = API_V1.slice(0, -"/api/v1".length);

/**
 * Cabeceras de la petición del navegador que la app necesita. `idempotency-key`
 * la genera la ventanilla pública por envío: un reintento de red recibe el MISMO
 * radicado en vez de gastar otro consecutivo (AREA-02-07).
 */
const PIDE = [
  "accept",
  "accept-language",
  "content-type",
  "idempotency-key",
  "if-none-match",
  "if-modified-since",
  "range",
];

/**
 * Cabeceras de la respuesta que NO pasan. `fetch` ya descomprimió el cuerpo, así
 * que `content-encoding`/`content-length` mentirían; las de salto son de esta
 * conexión, no de la del navegador; las cookies de la app no son del frontend.
 */
const NO_PASA = new Set([
  "connection",
  "content-encoding",
  "content-length",
  "keep-alive",
  "proxy-authenticate",
  "proxy-authorization",
  "set-cookie",
  "te",
  "trailer",
  "transfer-encoding",
  "upgrade",
]);

/** `%2f`, `%5c` y `%2e` abrirían segmentos que el patrón no ve. */
const CODIFICADO_PELIGROSO = /%(2f|5c|2e)/i;

/**
 * @param {string} ruta ruta del OpenAPI, p. ej. `/api/v1/expedientes/{id}/seals`
 * @returns {RegExp}
 */
function patron(ruta) {
  const cuerpo = ruta
    .split(/(\{[^}]+\})/)
    .map((trozo) =>
      trozo.startsWith("{") ? "[^/]+" : trozo.replace(/[.*+?^${}()|[\]\\]/g, "\\$&"),
    )
    .join("");
  return new RegExp(`^${cuerpo}$`);
}

const TABLA = RUTAS.map((r) => ({ ...r, re: patron(r.ruta) }));

/**
 * La entrada de la lista blanca para (método, ruta), o `null`.
 * @param {string} metodo
 * @param {string} pathname tal como llega, sin decodificar
 * @returns {{metodo: string, ruta: string, publica: boolean} | null}
 */
export function resolverRuta(metodo, pathname) {
  if (!pathname.startsWith(PREFIJO) || pathname.includes("//")) return null;
  if (CODIFICADO_PELIGROSO.test(pathname)) return null;
  if (pathname.split("/").some((s) => s === "." || s === "..")) return null;
  const fila = TABLA.find((r) => r.metodo === metodo && r.re.test(pathname));
  return fila ? { metodo: fila.metodo, ruta: fila.ruta, publica: fila.publica } : null;
}

/**
 * Rutas que necesitan más que el plazo por defecto de `fetchTimeout.js` (30 s
 * hasta las cabeceras), porque la app trabaja antes de responder:
 * - extraer campos espera al proveedor hasta `PLAZO_EXTRACT_S` = 90 s
 *   (`knowledge/clients/ppi.py`);
 * - migrar formato corre Ghostscript (hasta 120 s) y veraPDF (hasta 60 s);
 * - el ZIP de exportación se arma entero, con la fijeza de cada anexo, antes de
 *   enviar cabeceras (`storage/api.py::open_export_zip`; tope de 4 GB).
 * - ejecutar un lote de eliminación purga hasta 500 expedientes uno tras otro y
 *   sella sus lápidas antes de responder (`ejecutar_lote_eliminacion`). Cortarlo
 *   a los 30 s daba un 504 a un acto irreversible que la app seguía ejecutando.
 * - reasignar en cascada mueve TODOS los pasos activos de una dependencia en una
 *   transacción, con un evento y un asiento de auditoría por radicado, sin tope
 *   de lote (`WorkflowService.reassign_cascade`).
 * - exportar arma el ZIP entero en memoria antes de responder; importar lee un
 *   paquete de hasta 512 MiB (la app se da 300 s) y verifica la fijeza de cada
 *   fichero antes de responder (`document/routers/export.py`, `import_`).
 * - verificar la auditoría recalcula la cadena de hash ENTERA del tenant, que
 *   crece con cada acto (`auth/routers/audit.py::verify_audit_chain`).
 * - probar una cuenta de correo espera al servidor IMAP (30 s por operación) y
 *   al refresco OAuth (15 s): sin margen, un servidor lento daba un 504 en vez
 *   del `ok: false` legible que la app devuelve.
 * - el índice público de clasificados en CSV lee TODOS los radicados
 *   clasificados de la entidad y sus series y lo compone en memoria antes de
 *   responder (`archive/routers/public_indice.py`): crece con el archivo.
 * El `edge` les da el mismo margen en el host del frontend
 * (`infra/nginx/orpyca.conf.template`); `bff.test.js` lo comprueba.
 * @type {ReadonlyMap<string, number>}
 */
export const PLAZOS_LARGOS = new Map([
  ["POST /api/v1/knowledge/ingesta/extract", 95_000],
  ["POST /api/v1/preservacion/migrar-formato", 185_000],
  ["GET /api/v1/expedientes/{expediente_id}/export.zip", 600_000],
  ["POST /api/v1/eliminacion/lotes/{lote_id}/ejecutar", 600_000],
  ["POST /api/v1/workflows/reassign/cascade", 600_000],
  ["POST /api/v1/export", 600_000],
  ["POST /api/v1/import", 600_000],
  ["GET /api/v1/audit/verify", 600_000],
  ["POST /api/v1/email/cuentas/{cuenta_id}/probar", 95_000],
  ["GET /api/v1/public/archive/indice-clasificados/{tenant}.csv", 120_000],
]);

/**
 * @param {number} status
 * @param {string} error
 * @param {string} detail
 */
function problema(status, error, detail) {
  return json({ error, detail, status }, { status });
}

/** @param {import('@sveltejs/kit').RequestEvent} event */
export async function reenviar({ request, url, locals }) {
  const fila = resolverRuta(request.method, url.pathname);
  if (!fila) return problema(404, "route_not_found", "Ruta no disponible.");
  if (!fila.publica && !locals.accessToken) {
    return problema(401, "unauthenticated", "Sesión no válida.");
  }

  /** @type {Record<string, string>} */
  const cabeceras = {};
  for (const nombre of PIDE) {
    const valor = request.headers.get(nombre);
    if (valor) cabeceras[nombre] = valor;
  }
  if (!fila.publica) cabeceras.authorization = `Bearer ${locals.accessToken}`;

  // DELETE también lleva cuerpo a veces (revocar el TOTP con su código de step-up).
  const conCuerpo = request.method !== "GET" && request.body !== null;
  // Con `signal` propio el envoltorio global no pone el suyo. Igual que él,
  // el plazo cubre la espera de cabeceras, no la descarga del cuerpo.
  const plazo = PLAZOS_LARGOS.get(`${fila.metodo} ${fila.ruta}`);
  const control = plazo ? new AbortController() : null;
  const temporizador = control
    ? setTimeout(
        () => control.abort(new DOMException(`Sin respuesta en ${plazo} ms`, "TimeoutError")),
        plazo,
      )
    : undefined;
  let respuesta;
  try {
    respuesta = await fetch(`${API_BASE}${url.pathname}${url.search}`, {
      method: request.method,
      headers: cabeceras,
      body: conCuerpo ? request.body : undefined,
      // @ts-expect-error — `duplex` es obligatorio en Node para un cuerpo en flujo.
      duplex: conCuerpo ? "half" : undefined,
      redirect: "manual",
      ...(control ? { signal: control.signal } : {}),
    });
  } catch (err) {
    const nombre = /** @type {any} */ (err)?.name ?? /** @type {any} */ (err)?.cause?.name;
    if (nombre === "TimeoutError") {
      return problema(504, "app_timeout", "El servidor tardó demasiado en responder.");
    }
    return problema(502, "app_unavailable", "No se pudo contactar al servidor. Intente de nuevo.");
  } finally {
    clearTimeout(temporizador);
  }

  const salida = new Headers();
  respuesta.headers.forEach((valor, nombre) => {
    if (!NO_PASA.has(nombre.toLowerCase())) salida.set(nombre, valor);
  });
  return new Response(respuesta.body, { status: respuesta.status, headers: salida });
}
