// Docuboto — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
// Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
// Contacto: aurigadl@gmail.com
//
// Software libre: este archivo se distribuye bajo la Licencia Pública General
// Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
// conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
// SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.

/// <reference types="vitest/config" />
import adapter from "@sveltejs/adapter-node";
import { sveltekit } from "@sveltejs/kit/vite";
import { vitePreprocess } from "@sveltejs/vite-plugin-svelte";
import { defineConfig } from "vite";
import { resolve } from "path";

/**
 * Node 22 o nada — y dicho con una frase, no con nueve rojos.
 *
 * Las dos imágenes del frontend son `node:22-alpine` y el job de CI también,
 * pero nada impedía ejecutar la suite desde un host con otra versión. Y el
 * fallo NO se parece a su causa: en Node 18 cinco guardianes ni siquiera
 * cargan (`process.getBuiltinModule` llegó en 22.3) y los cuatro casos de
 * `handleError` revientan por el `crypto` global (estable desde 19). Salen
 * nueve pruebas en rojo repartidas por seis ficheros, ninguna relacionada con
 * el código que se está tocando.
 *
 * Ha costado un diagnóstico **dos veces**: la primera quedó escrita en
 * `Dockerfile.dev` —que por eso subió de node:18 a node:22— y aun así volvió a
 * pasar, porque aquella corrección arregló la imagen y no la puerta por la que
 * se cuela la versión equivocada. Un aviso que se lee una vez no es una
 * barrera; esto sí.
 *
 * Va en el config de Vite —no en `engines` de `package.json`— porque `engines`
 * sin `engine-strict` solo advierte durante la instalación, y aquí lo que hay
 * que parar es la EJECUCIÓN: este archivo lo carga tanto `vitest` como el
 * servidor de desarrollo y el build.
 */
const MAYOR_MINIMA = 22;
const mayorActual = Number(process.versions.node.split(".")[0]);
if (Number.isFinite(mayorActual) && mayorActual < MAYOR_MINIMA) {
  throw new Error(
    `Node ${process.versions.node} no sirve para este frontend: hace falta Node ${MAYOR_MINIMA} o superior ` +
      `(es la versión de \`Dockerfile\`, \`Dockerfile.dev\` y del job \`test-frontend\` del CI).\n` +
      `Con una versión anterior la suite de Vitest no falla: se DESCOMPONE — cinco guardianes no llegan a ` +
      `cargar y \`handleError\` revienta por el \`crypto\` global, y ninguno de esos rojos tiene que ver con ` +
      `tu cambio. El build y \`preview\` (y por tanto el carril de Playwright, que los levanta) tampoco ` +
      `arrancan, porque cargan este mismo archivo.\n` +
      `Ejecuta lo que ibas a ejecutar en Docker, que es la regla del proyecto — cambia solo el último tramo:\n` +
      `  docker run --rm --user "$(id -u):$(id -g)" -v "$PWD":/repo -w /repo/frontend -e HOME=/tmp \\\n` +
      `    node:22-alpine npx vitest run          # o: npx playwright test, npm run build, …`,
  );
}

// Configuración SvelteKit — SSR con adapter-node (igual que sgdINTI).
// El servidor Node renderiza HTML; sigue siendo capa de presentación, no un
// microservicio de dominio (ver ADR-011 y ADR-001).
//
// Desde SvelteKit 3 la configuración se pasa al plugin `sveltekit(...)`;
// `svelte.config.js` ya no se admite.
/** @type {import('@sveltejs/kit/vite').Config} */
const svelteKitConfig = {
  preprocess: vitePreprocess(),
  adapter: adapter({
    out: "build",
    precompress: false,
    envPrefix: "",
  }),
  // SvelteKit 3 retiró `$lib` en favor de `#lib`; se conserva el alias para no
  // reescribir cada import.
  alias: {
    $lib: "src/lib",
  },
  prerender: {
    handleMissingId: "warn",
  },

  // ── Content-Security-Policy ───────────────────────────────────────────
  //
  // No había ninguna. La única barrera contra XSS es el saneador de la app
  // (`document/core/html_sanitizer.py`; antes `sanitizeHtml.js` en el frontend,
  // retirado con ADR-056), del que salen las superficies que hacen `{@html}`:
  // las observaciones del radicado en el drawer de la bandeja y el cuerpo de
  // los borradores y las plantillas. Es una lista de permitidos y funciona —
  // pero es una sola capa, escrita a mano, sobre contenido que puede venir de
  // otra persona (el remitente de un documento). Un fallo del
  // saneador es ejecución de guion con la sesión del funcionario, y las
  // cookies son `httpOnly` pero el guion no las necesita: puede pedirle al
  // gateway lo que quiera desde el propio navegador.
  //
  // La CSP es la segunda capa: aunque un guion se cuele en el HTML, el
  // navegador se niega a ejecutarlo por no llevar el `nonce`.
  //
  // Se declara aquí y no en `hooks.server.js` porque SvelteKit inyecta el
  // script de hidratación en línea y necesita añadirle su propio `nonce`;
  // una cabecera escrita a mano obligaría a `unsafe-inline`.
  csp: {
    mode: "auto",
    directives: {
      "default-src": ["self"],
      // Sin `unsafe-inline`: SvelteKit añade el `nonce` a sus scripts.
      "script-src": ["self"],
      // CON `unsafe-inline`, y es deliberado: Svelte emite atributos
      // `style="..."` para los bindings de estilo, y un atributo en línea no
      // se puede firmar con hash ni con nonce. Declararlo es lo que impide
      // que SvelteKit meta un nonce aquí — si lo metiera, el navegador
      // IGNORARÍA `unsafe-inline` y la interfaz se rompería en silencio.
      "style-src": ["self", "unsafe-inline"],
      // `data:` para los iconos embebidos; `blob:` para las vistas previas
      // generadas en el cliente.
      "img-src": ["self", "data:", "blob:"],
      "font-src": ["self", "data:"],
      // El navegador NUNCA llama al gateway directamente: todas las llamadas
      // pasan por los proxies del propio SSR (regla D-05). Por eso `self`
      // basta y no hay que enumerar el dominio del API.
      "connect-src": ["self"],
      "object-src": ["none"],
      "base-uri": ["self"],
      // Los formularios envían solo a este origen, login y logout incluidos:
      // la identidad la emite la app detrás del SSR (ADR-048).
      "form-action": ["self"],
      "frame-ancestors": ["none"],
    },
  },
};

export default defineConfig({
  plugins: [sveltekit(svelteKitConfig)],
  server: {
    host: true,
    port: 5173,
  },
  build: {
    target: "esnext",
  },
  resolve: {
    alias: {
      // Alias para importar estilos desde componentes sin rutas relativas largas.
      // Uso: @use '$styles/tokens' as *;
      $styles: resolve(process.cwd(), "src/styles"),
    },
    // Bajo Vitest, el resolvedor de módulos usa por defecto las condiciones
    // "ssr" (sin "browser"), así que `import ... from "svelte"` resuelve a
    // `svelte/ssr.js` — ahí `onMount`/`beforeUpdate`/`afterUpdate` son NO-OPs
    // (solo `onDestroy` es real, ver D-16: por eso onDestroy sí corre en SSR).
    // Con `environment: "jsdom"` los componentes SÍ necesitan el `onMount`
    // real (p. ej. Modal/Drawer registran su trampa de foco ahí) — forzamos
    // la condición "browser" solo bajo Vitest; el build/dev real de
    // adapter-node no pasa por aquí (VITEST no está seteada) y sigue
    // resolviendo SSR normalmente.
    conditions: process.env.VITEST ? ["browser"] : undefined,
  },
  css: {
    preprocessorOptions: {
      scss: {
        // Permite @use '$styles/tokens' en bloques <style lang="scss"> de .svelte
        loadPaths: [resolve(process.cwd(), "src/styles")],
      },
    },
  },
  // Edición colaborativa (TipTap + Yjs + Hocuspocus) es opcional/futura;
  // pre-bundle solo si se habilita (ver optionalDependencies en package.json).
  optimizeDeps: {
    include: [],
  },
  test: {
    // Por defecto los tests de componentes/stores corren con DOM (jsdom).
    // `src/lib/server/**` es código server-only (D-05: nunca se bundlea al
    // cliente) y corre en entorno 'node', igual que en producción.
    setupFiles: ["./vitest-setup.js"],
    // El suite Playwright (e2e/) vive fuera de src/ y NUNCA debe ser recogido
    // por Vitest (son procesos de test distintos con runners distintos).
    exclude: ["node_modules/**", ".svelte-kit/**", "build/**", "e2e/**"],
    projects: [
      {
        extends: true,
        test: {
          name: "dom",
          environment: "jsdom",
          include: ["src/**/*.{test,spec}.js"],
          exclude: ["src/lib/server/**"],
        },
      },
      {
        extends: true,
        test: {
          name: "server",
          environment: "node",
          include: ["src/lib/server/**/*.{test,spec}.js"],
        },
      },
    ],
  },
});
