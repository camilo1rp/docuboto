# Frontend — Docuboto

Capa de **presentación** de Docuboto: SvelteKit con render en el servidor
([ADR-011](../docs/es/adr/ADR-011-frontend-sveltekit-monorepo.md)). No es un dominio:
no tiene base de datos ni migraciones, y no publica eventos. Es un cliente HTTP de la
app (`services/docuboto`), por eso vive en `frontend/` y no bajo `services/`.

## Cómo encaja

La instalación es un proceso y cuatro contenedores
([ADR-047](../docs/es/adr/ADR-047-un-proceso-y-cuatro-contenedores.md)): `edge`
(nginx), `frontend`, `app` y `postgres`. Ya no hay `api-gateway` ni microservicios.

```
navegador → edge (nginx: TLS, límite de tasa) → frontend (SvelteKit SSR, :3000)
                                                   └─ /api/v1/… → app (FastAPI, :8000)
```

- **Identidad** ([ADR-048](../docs/es/adr/ADR-048-identidad-emitida-por-docuboto.md)):
  la emite la app, no Keycloak. `/login` es un formulario propio que el servidor del
  frontend envía a `POST /api/v1/auth/login`; `src/lib/services/auth.server.js`
  refresca y cierra la sesión contra `/auth/refresh` y `/auth/logout`. Los tokens
  viven en cookies `httpOnly` (`op_access_token`, `op_refresh_token`): el JavaScript
  del navegador **nunca** ve el JWT (D-05). Esas tres rutas quedan fuera del proxy.
- **Un solo proxy BFF** ([ADR-056](../docs/es/adr/ADR-056-un-solo-proxy-bff.md)): el
  navegador llama `/api/v1/…` en el host del frontend, y
  `src/routes/api/[...ruta]/+server.js` lo reenvía a la app (`src/lib/server/bff.server.js`)
  con el token de la cookie, si y solo si el método y la ruta están en la lista blanca.
  Lo que no está es un 404 sin tocar la app; una ruta no pública sin sesión, un 401.
  El cuerpo y la respuesta pasan tal cual, con el sobre `{error, detail, status}` de la
  app. No hay ningún otro `+server.js`: `bff.test.js` lo vigila. Las reglas de negocio
  y las validaciones viven en la app, no en el proxy.
- **La identidad la saca la app del JWT**: el proxy no manda cabeceras de inquilino ni
  de persona, y la app descarta las que lleguen de fuera.
- **RBAC espejo**: la navegación y las acciones visibles reflejan los permisos reales,
  pero la app siempre los vuelve a validar. La UI es defensa en profundidad, no el
  control.

### La lista blanca del proxy

`src/lib/server/rutasBff.generated.js` no se edita a mano. La genera
`services/docuboto/docuboto/rutas_bff.py` desde el OpenAPI de la app: entran las rutas
`/api/v1/*`, y cada una se marca pública con la misma regla que aplica la app. Quedan
fuera, aunque la app las publique, las que entregan o revocan tokens, las que llama un
tercero (devolución postal, OAI-PMH, CMIS) y la radicación heredada `POST /public/{tenant}/pqrs`,
que ninguna pantalla llama.

Después de añadir, quitar o cambiar una ruta en la app, regenera la tabla y súbela con
el cambio:

```bash
npm run rutas:bff   # python -m docuboto.rutas_bff, con el entorno Python de la app
```

`tests/docuboto/test_rutas_bff.py` (en la suite unitaria de la app) falla si la tabla
no está al día, y `bff.test.js` fija el conjunto exacto de rutas públicas: añadir una
es una decisión, no un ajuste.

## Stack

| Área               | Herramienta                                             |
| ------------------ | ------------------------------------------------------- |
| Framework          | **SvelteKit 3** + **Svelte 5**                          |
| Render             | **SSR** con `@sveltejs/adapter-node`                    |
| Bundler / dev      | **Vite 8**                                              |
| Estilos            | **Bulma** + **Sass (SCSS)**, tokens de diseño `--op-*`  |
| Iconos             | FontAwesome Free                                        |
| Arrastrar y soltar | `svelte-dnd-action`                                     |
| Tests              | **Vitest** (unitarios, jsdom) + **Playwright** (`e2e/`) |
| Calidad            | **ESLint** + **Prettier** + `svelte-check`              |

## Estructura

```
frontend/
├── src/
│   ├── lib/
│   │   ├── components/    # editor, features por área, layout, ui, workflow
│   │   ├── server/        # solo servidor: el proxy BFF y su lista blanca generada
│   │   ├── services/      # auth.server.js: login, refresh y logout contra la app
│   │   ├── stores/        # estado (sesión, notificaciones…)
│   │   ├── types/         # tipos JSDoc compartidos
│   │   └── utils/         # helpers (mensajes de error, permisos, fechas…)
│   ├── routes/
│   │   ├── (app)/         # pantallas autenticadas
│   │   ├── (public)/      # login, logout, ventanilla, consulta y portal público
│   │   ├── api/[...ruta]/ # el único proxy BFF (ADR-056)
│   │   └── 403/           # acceso denegado
│   └── hooks.server.js    # sesión SSR, guard de autenticación, cabeceras
├── e2e/                   # pruebas Playwright
├── static/                # favicon, assets estáticos
├── vite.config.js         # SvelteKit (adapter-node, CSP) + Vitest
└── Dockerfile             # build de producción (multi-stage)
```

## Pantallas

El propósito, el rol y los endpoints de cada vista están en
[Pantallas del sistema](../docs/es/pantallas.md). Autenticadas, en `(app)`: `/dashboard`,
`/bandeja`, `/radicar`, `/borradores`, `/busqueda`, `/expedientes`, `/archivo-fisico`,
`/transferencias`, `/firmas`, `/envios`, `/anulaciones`, `/desclasificaciones`,
`/correo`, `/reportes`, `/perfil` y `/admin/*` (TRD, TVD, PINAR, usuarios, grupos,
dependencias, plantillas…). Públicas, en `(public)`: `/login`, `/logout`,
`/radicacion` (ventanilla), `/consulta`, `/firma`, `/eliminacion` e
`/indice-clasificados`.

## Ejecución

En Docker, junto al resto de la instalación:

```bash
docker compose up -d --build frontend   # http://localhost:19300
docker compose logs -f frontend
```

El servidor SSR alcanza la app por la red Docker (`INTERNAL_API_URL=http://app:8000`);
`PORTAL_TENANT_SLUG` elige la entidad de las pantallas públicas. Las dos son privadas
del servidor (`src/lib/utils/config.server.js`).

## Verificación

Lo mismo que el trabajo `test-frontend` de CI:

```bash
cd frontend
npm ci
npm run lint        # prettier + eslint
npm run check       # svelte-check
npm run test:unit   # vitest
npm run build
```

## Convenciones

- Código y comentarios en inglés; términos de dominio en español (`radicado`, `expediente`).
- Licencia **AGPL-3.0-or-later** (igual que el backend; conviven en el monorepo).
- Ningún archivo `*.server.js` se importa desde un `.svelte` ni desde código que llegue
  al navegador (D-05).
