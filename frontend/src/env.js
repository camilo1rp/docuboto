// Docuboto — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
// Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
// Contacto: aurigadl@gmail.com
//
// Software libre: este archivo se distribuye bajo la Licencia Pública General
// Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
// conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
// SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.

/**
 * env.js — Variables de entorno de la app (SvelteKit 3).
 *
 * SvelteKit 3 retiró `$env/dynamic/*`: cada variable se declara aquí y se lee
 * de `$app/env/public` o `$app/env/private`. Todas son dinámicas (`static`
 * omitido): se leen al arrancar el servidor, así un operador las cambia en el
 * compose sin reconstruir la imagen.
 */
import { defineEnvVars } from "@sveltejs/kit/env";

export const variables = defineEnvVars({
  INTERNAL_API_URL: {
    description: "URL del api-gateway en la red Docker (solo SSR), ej. http://app:8000.",
    schema: (value) => value ?? "http://app:8000",
  },
  PORTAL_TENANT_SLUG: {
    description:
      "Entidad de las pantallas públicas. Sin valor por defecto: vacía, las pantallas públicas se declaran no habilitadas.",
    schema: (value) => value ?? "",
  },
  PUBLIC_API_URL: {
    public: true,
    description: "URL base del api-gateway para el navegador, ej. http://localhost:19080.",
    schema: (value) => value ?? "",
  },
});
