// Docuboto — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
// Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
// Contacto: aurigadl@gmail.com
//
// Software libre: este archivo se distribuye bajo la Licencia Pública General
// Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
// conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
// SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.

/**
 * bff.test.js — El proxy BFF único y su lista blanca (ADR-056).
 *
 * La lista blanca es una lista de SEGURIDAD: se prueba que toda ruta no pública
 * exige sesión antes de tocar nada, y que las públicas son EXACTAMENTE las
 * esperadas (una marcada pública por error expone datos sin sesión). Es la
 * afirmación que hacía `todo-proxy-exige-sesion.test.js` sobre los proxies por
 * endpoint, ahora sobre la tabla; aquel guardián se retiró cuando el último
 * proxy de `(app)` desapareció, y aquí se vigila que no vuelva ninguno, ni en
 * `(app)` ni en las páginas públicas de `(public)`.
 */
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";

import { describe, it, expect, vi, afterEach } from "vitest";

import { RUTAS } from "./rutasBff.generated.js";
import { PLAZOS_LARGOS, reenviar, resolverRuta } from "./bff.server.js";

/** Las rutas públicas que el BFF reenvía. Cambiar esto es una decisión, no un ajuste. */
const PUBLICAS_ESPERADAS = [
  "GET /api/v1/public/archive/eliminacion/{tenant}/lotes",
  "GET /api/v1/public/archive/eliminacion/{tenant}/lotes/{lote_id}",
  "GET /api/v1/public/archive/indice-clasificados/{tenant}",
  "GET /api/v1/public/archive/indice-clasificados/{tenant}.csv",
  "GET /api/v1/public/archive/instruments/{tenant}",
  "GET /api/v1/public/archive/instruments/{tenant}/ccd",
  "GET /api/v1/public/archive/instruments/{tenant}/ccd.csv",
  "GET /api/v1/public/archive/instruments/{tenant}/ccd.xml",
  "GET /api/v1/public/archive/instruments/{tenant}/pinar",
  "GET /api/v1/public/archive/instruments/{tenant}/tca",
  "GET /api/v1/public/archive/instruments/{tenant}/trd/{code}",
  "GET /api/v1/public/archive/instruments/{tenant}/tvd/{code}",
  "GET /api/v1/public/signature/{tenant}/{firma_id}",
  "GET /api/v1/public/{tenant}/entity",
  "GET /api/v1/public/{tenant}/entity/shield",
  "GET /api/v1/public/{tenant}/ventanilla/estado",
  "GET /api/v1/public/{tenant}/ventanilla/politica",
  "GET /api/v1/public/{tenant}/ventanilla/reto",
  "GET /api/v1/public/{tenant}/ventanilla/tipos",
  "GET /api/v1/public/{tenant}/verify/{code}",
  "POST /api/v1/public/{tenant}/ventanilla",
];

const SESION = { accessToken: "tok-abc", user: { tenant_slug: "icetex", sub: "u-1" } };

/** Una ruta concreta de la tabla: cada `{param}` → `x1`. */
const concreta = (ruta) => ruta.replace(/\{[^}]+\}/g, "x1");

/**
 * @param {string} metodo
 * @param {string} ruta
 * @param {{locals?: any, body?: string, headers?: Record<string,string>}} [o]
 */
function evento(metodo, ruta, o = {}) {
  const url = new URL(`http://front.test${ruta}`);
  const conCuerpo = o.body !== undefined;
  return {
    url,
    locals: o.locals ?? {},
    request: new Request(url, {
      method: metodo,
      headers: o.headers ?? {},
      body: conCuerpo ? o.body : undefined,
      // @ts-expect-error — Node exige `duplex` con cuerpo.
      duplex: conCuerpo ? "half" : undefined,
    }),
  };
}

afterEach(() => vi.restoreAllMocks());

/** El `edge` de producción, que también decide plazos y límites de este host. */
const NGINX = readFileSync(
  fileURLToPath(new URL("../../../../infra/nginx/orpyca.conf.template", import.meta.url)),
  "utf8",
);

/** Los `location ~ ^/api/v1/…` del host del frontend: `[regex, cuerpo]`. */
function locationsDelFrontend() {
  const servidor = NGINX.split(/^server \{/m).find((b) =>
    /server_name \$\{FRONTEND_HOSTNAME\};/.test(b),
  );
  return [...servidor.matchAll(/location ~ (\^\/api\/v1\/\S+) \{([^}]*)\}/g)].map((m) => [
    new RegExp(m[1]),
    m[2],
  ]);
}

describe("ningún proxy propio fuera de /api/[...ruta]", () => {
  it("el único +server.js es el proxy único: ni en (app) ni en (public)", () => {
    // Un proxy por endpoint es una segunda puerta: sus reglas no las ve la app
    // ni las prueba su suite, y su guard de sesión no lo vigila ya nadie. Los
    // grupos `(app)` y `(public)` no son carpetas para el glob: se mira la ruta.
    const proxies = Object.keys(import.meta.glob("../../routes/**/+server.js"));
    expect(proxies).toEqual(["../../routes/api/[...ruta]/+server.js"]);
  });
});

describe("la lista blanca", () => {
  it("las rutas públicas son exactamente las esperadas", () => {
    const publicas = RUTAS.filter((r) => r.publica)
      .map((r) => `${r.metodo} ${r.ruta}`)
      .sort();
    expect(publicas).toEqual([...PUBLICAS_ESPERADAS].sort());
  });

  it("ninguna ruta que entrega tokens ni de terceros está en la tabla", () => {
    const rutas = RUTAS.map((r) => r.ruta);
    for (const prohibida of ["/api/v1/auth/login", "/api/v1/auth/refresh", "/api/v1/auth/logout"]) {
      expect(rutas).not.toContain(prohibida);
    }
    expect(rutas.some((r) => r.includes("/postal/callback/"))).toBe(false);
    expect(rutas.some((r) => /\/public\/(archive\/)?(oai|cmis)\//.test(r))).toBe(false);
  });

  it("toda ruta no pública sin sesión es 401 sin llamar a la app ni leer el cuerpo", async () => {
    globalThis.fetch = vi.fn(() => {
      throw new Error("no debió llamar a la app");
    });
    const privadas = RUTAS.filter((r) => !r.publica);
    expect(privadas.length).toBeGreaterThan(300);
    for (const r of privadas) {
      const e = evento(r.metodo, concreta(r.ruta));
      Object.defineProperty(e.request, "body", {
        get: () => {
          throw new Error(`${r.metodo} ${r.ruta} leyó el cuerpo sin sesión`);
        },
      });
      const res = await reenviar(/** @type {any} */ (e));
      expect(res.status, `${r.metodo} ${r.ruta}`).toBe(401);
    }
    expect(globalThis.fetch).not.toHaveBeenCalled();
  });
});

describe("resolverRuta", () => {
  it("lo que no está en la tabla no se resuelve", () => {
    expect(resolverRuta("GET", "/api/v1/no-existe")).toBeNull();
    expect(resolverRuta("GET", "/ppi/v1/x/content")).toBeNull();
    expect(resolverRuta("GET", "/api/v2/seals")).toBeNull();
  });

  it("el método cuenta", () => {
    expect(resolverRuta("GET", "/api/v1/seals/summary")).not.toBeNull();
    expect(resolverRuta("DELETE", "/api/v1/seals/summary")).toBeNull();
  });

  it("un parámetro no atraviesa segmentos", () => {
    expect(resolverRuta("GET", "/api/v1/expedientes/x1/seals")).not.toBeNull();
    expect(resolverRuta("GET", "/api/v1/expedientes/a/b/seals")).toBeNull();
  });

  it("segmentos codificados, vacíos o de punto no se resuelven", () => {
    for (const p of [
      "/api/v1/expedientes/a%2Fb/seals",
      "/api/v1/expedientes/%2e%2e/seals",
      "/api/v1/expedientes/a%5cb/seals",
      "/api/v1/expedientes//seals",
      "/api/v1/expedientes/../seals",
    ]) {
      expect(resolverRuta("GET", p), p).toBeNull();
    }
  });
});

describe("reenviar", () => {
  it("404 para lo que no está, sin llamar a la app", async () => {
    globalThis.fetch = vi.fn();
    const res = await reenviar(
      /** @type {any} */ (evento("GET", "/api/v1/no-existe", { locals: SESION })),
    );
    expect(res.status).toBe(404);
    expect((await res.json()).error).toBe("route_not_found");
    expect(globalThis.fetch).not.toHaveBeenCalled();
  });

  it("pasa método, query, cuerpo y token; devuelve código, cuerpo y cabeceras útiles", async () => {
    let url;
    let init;
    globalThis.fetch = vi.fn(async (u, i) => {
      url = String(u);
      init = i;
      return new Response('{"result":"pedido"}', {
        status: 202,
        headers: {
          "content-type": "application/json",
          "x-total-count": "7",
          "content-encoding": "gzip",
          "set-cookie": "s=1",
        },
      });
    });
    const res = await reenviar(
      /** @type {any} */ (
        evento("POST", "/api/v1/seals/requests/retry?x=1", {
          locals: SESION,
          body: '{"event":"expediente_closed","request_id":"i-1"}',
          headers: {
            "content-type": "application/json",
            cookie: "access_token=secreto",
            "x-user-id": "suplantado",
          },
        })
      ),
    );
    expect(url).toMatch(/\/api\/v1\/seals\/requests\/retry\?x=1$/);
    expect(init.method).toBe("POST");
    expect(init.headers).toEqual({
      authorization: "Bearer tok-abc",
      "content-type": "application/json",
    });
    expect(await new Response(init.body).text()).toBe(
      '{"event":"expediente_closed","request_id":"i-1"}',
    );
    expect(res.status).toBe(202);
    expect(await res.json()).toEqual({ result: "pedido" });
    expect(res.headers.get("x-total-count")).toBe("7");
    expect(res.headers.get("content-encoding")).toBeNull();
    expect(res.headers.get("set-cookie")).toBeNull();
  });

  it("un DELETE con cuerpo lo conserva (revocar el TOTP con step-up)", async () => {
    let init;
    globalThis.fetch = vi.fn(async (_u, i) => {
      init = i;
      return new Response(null, { status: 204 });
    });
    const res = await reenviar(
      /** @type {any} */ (
        evento("DELETE", "/api/v1/auth/me/totp", {
          locals: SESION,
          body: '{"step_up_totp_code":"123456"}',
          headers: { "content-type": "application/json" },
        })
      ),
    );
    expect(res.status).toBe(204);
    expect(await new Response(init.body).text()).toBe('{"step_up_totp_code":"123456"}');
  });

  it("extraer campos lleva su propio plazo largo; el resto usa el del envoltorio global", async () => {
    const inits = [];
    globalThis.fetch = vi.fn(async (_u, i) => {
      inits.push(i);
      return new Response("{}", { status: 200 });
    });
    await reenviar(
      /** @type {any} */ (
        evento("POST", "/api/v1/knowledge/ingesta/extract", { locals: SESION, body: "{}" })
      ),
    );
    await reenviar(/** @type {any} */ (evento("GET", "/api/v1/seals/summary", { locals: SESION })));
    expect(inits[0].signal).toBeInstanceOf(AbortSignal);
    expect(inits[0].signal.aborted).toBe(false);
    expect(inits[1].signal).toBeUndefined();
  });

  it("toda ruta con plazo largo existe en la tabla y el edge no la corta antes", () => {
    for (const [clave, ms] of PLAZOS_LARGOS) {
      const [metodo, ruta] = clave.split(" ");
      expect(resolverRuta(metodo, concreta(ruta)), clave).not.toBeNull();
      // nginx se queda con el PRIMER `location ~` que case, así que es ese el que
      // tiene que dar el plazo.
      const bloque = locationsDelFrontend().find(([re]) => re.test(concreta(ruta)));
      expect(bloque, clave).toBeDefined();
      const lectura = bloque[1].match(/proxy_read_timeout\s+(\d+)s;/);
      expect(lectura, clave).not.toBeNull();
      expect(Number(lectura[1]) * 1000, clave).toBeGreaterThanOrEqual(ms);
    }
  });

  it("el edge frena las altas anónimas también en el host del frontend", () => {
    // Las páginas públicas radican por el proxy único: sin el cubo `radicacion`
    // aquí, un script radicaría al ritmo del cubo general (1200/min por IP).
    const altas = RUTAS.filter((r) => r.publica && r.metodo === "POST");
    expect(altas.map((r) => r.ruta)).toEqual(["/api/v1/public/{tenant}/ventanilla"]);
    for (const r of altas) {
      const bloque = locationsDelFrontend().find(([re]) => re.test(concreta(r.ruta)));
      expect(bloque, r.ruta).toBeDefined();
      expect(bloque[1], r.ruta).toMatch(/limit_req zone=radicacion\b/);
    }
  });

  it("la Idempotency-Key de la ventanilla pública llega a la app", async () => {
    // Sin ella, un reintento de red gastaría otro consecutivo (AREA-02-07).
    let init;
    globalThis.fetch = vi.fn(async (_u, i) => {
      init = i;
      return new Response("{}", { status: 201 });
    });
    await reenviar(
      /** @type {any} */ (
        evento("POST", "/api/v1/public/icetex/ventanilla", {
          body: "x",
          headers: { "content-type": "multipart/form-data; boundary=b", "idempotency-key": "k-1" },
        })
      ),
    );
    expect(init.headers["idempotency-key"]).toBe("k-1");
    expect(init.headers.authorization).toBeUndefined();
  });

  it("el error de la app pasa con su código y su sobre", async () => {
    globalThis.fetch = vi.fn(
      async () =>
        new Response('{"detail":{"error":"seal_not_pending","status":404}}', {
          status: 404,
          headers: { "content-type": "application/json" },
        }),
    );
    const res = await reenviar(
      /** @type {any} */ (evento("POST", "/api/v1/seals/x1/retry", { locals: SESION, body: "" })),
    );
    expect(res.status).toBe(404);
    expect((await res.json()).detail.error).toBe("seal_not_pending");
  });

  it("una ruta pública no exige sesión y no recibe token", async () => {
    let init;
    globalThis.fetch = vi.fn(async (_u, i) => {
      init = i;
      return new Response("{}", { status: 200 });
    });
    const res = await reenviar(
      /** @type {any} */ (
        evento("GET", "/api/v1/public/icetex/ventanilla/politica", { locals: SESION })
      ),
    );
    expect(res.status).toBe(200);
    expect(init.headers.authorization).toBeUndefined();
  });

  it("la app caída es 502 y sin respuesta a tiempo es 504, en español", async () => {
    globalThis.fetch = vi.fn(async () => {
      throw new TypeError("fetch failed", { cause: new Error("ECONNREFUSED 172.18.0.7:8000") });
    });
    const caida = await reenviar(
      /** @type {any} */ (evento("GET", "/api/v1/seals/summary", { locals: SESION })),
    );
    expect(caida.status).toBe(502);
    const cuerpo = await caida.json();
    expect(cuerpo.detail).toMatch(/No se pudo contactar/);
    expect(JSON.stringify(cuerpo)).not.toMatch(/172\.18|ECONNREFUSED/);

    globalThis.fetch = vi.fn(async () => {
      throw new DOMException("Sin respuesta en 30000 ms", "TimeoutError");
    });
    const lenta = await reenviar(
      /** @type {any} */ (evento("GET", "/api/v1/seals/summary", { locals: SESION })),
    );
    expect(lenta.status).toBe(504);
  });
});
