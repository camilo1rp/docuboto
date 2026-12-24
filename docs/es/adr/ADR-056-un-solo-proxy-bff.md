# ADR-056: Un proxy BFF, no doscientos setenta y seis

**Estado**: **Implementado** (2026-12-15). Siete PR retiraron los proxies por endpoint: PR 1 (2026-12-14), el proxy único, la lista blanca generada desde el OpenAPI y sus guardianes, con las pantallas del archivo sellado como piloto; PR 2 a PR 6 (2026-12-14 y 15), el resto de `(app)` por áreas (33, 59, 53, 55 y 63 proxies menos); PR 7 (2026-12-15), las cinco rutas de las páginas públicas, el límite de tasa de las altas anónimas en el host del frontend y la limpieza. Queda un solo `+server.js` en todo el frontend, `routes/api/[...ruta]`. Ver «Implementación» al final.
**Fecha**: 2026-11-07
**Autores**: Camilo Romero
**Relacionados**: [ADR-011](ADR-011-frontend-sveltekit-monorepo.md) (SvelteKit SSR; **se conserva**), [ADR-020](ADR-020-sistema-diseno-orpyca-asistente.md) (sistema de diseño), [ADR-047](ADR-047-un-proceso-y-cuatro-contenedores.md), [ADR-048](ADR-048-identidad-emitida-por-docuboto.md), [ADR-051](ADR-051-ppi-reducido-vive-en-la-app.md), [ADR-055](ADR-055-publicacion-publica-de-instrumentos.md)

---

## Contexto

El frontend es SvelteKit renderizado en el servidor y actúa como BFF: el navegador nunca llama al API. La forma en que lo hace es el problema.

- **276 archivos `+server.js`**, 22.533 líneas, mediana de 73 líneas cada uno.
- **248 de ellos** repiten el mismo bloque: leer `locals.accessToken`, si no hay sesión devolver 401, `fetch(API_V1 + ruta)`, mapear el error, devolver JSON.
- Existe **un** helper `_proxy` en todo el árbol de rutas; el resto no lo usa.
- Los archivos más grandes pasan de 200 líneas y contienen lógica de negocio (normalización de respuestas, recorte de campos, decisiones de qué mostrar).

La consecuencia no es solo el volumen. Es que **cambiar un endpoint del API no obliga a cambiar nada visible**: hay un archivo por endpoint, y cada uno puede haber divergido en cómo trata los errores. Cuando se retira `/knowledge/search` (ADR-051) hay que tocar tres proxies; cuando se añade un prefijo nuevo hay que crear un archivo.

Las 54 páginas Svelte suman 50.506 líneas y algunas pasan de 900. Eso es un problema distinto y este ADR no lo resuelve: la fusión y el proxy no convierten una pantalla grande en pantallas pequeñas.

## Decisión

### 1. Un único endpoint BFF con lista blanca de rutas

Un solo `+server.js` que atiende `/api/[...ruta]` y reenvía a la app:

```
frontend/src/routes/api/[...ruta]/+server.js
```

Reglas:

1. **Lista blanca explícita**: una tabla `RUTAS` que declara método y patrón. Lo que no está, es 404. Un `[...ruta]` abierto convertiría el frontend en un proxy de todo, incluidos los endpoints que hoy no se exponen.
2. **Sesión obligatoria por defecto**: si la ruta no está marcada `publica: true`, exige `locals.accessToken` y devuelve 401 sin llamar a la app.
3. **Método y cuerpo pasan tal cual.** Sin traducción de esquemas: el contrato ya está en OpenAPI y duplicarlo en el BFF es de donde vienen las divergencias.
4. **Errores traducidos una sola vez**: el formato `{error, detail, status}` que ya usa la app pasa con su código; lo inesperado se convierte en 502 con un mensaje en español, en un solo sitio.
5. **Timeout único** configurable, en lugar de un valor por archivo.

Las páginas dejan de tener proxies por endpoint y llaman `fetch('/api/v1/…')` desde el servidor (o desde el navegador, cuando el dato no es sensible: el proxy es delgado y ya no hay motivo para que todo pase por `+page.server.js`).

### 2. La lista blanca se deriva, no se escribe a mano

La tentación es mantener 276 entradas. En su lugar:

- La tabla se **genera** desde el inventario de rutas que la app publica (su OpenAPI), con una marca por ruta de si es pública.
- Un script (`npm run rutas:bff`) la regenera, y un guardián en CI falla si hay una llamada del frontend a una ruta que no está en la tabla — que es el error real que se comete hoy, y que ahora se detecta en el build en lugar de en producción.

### 3. Lo que se retira con los proxies

| Pieza | Destino |
|---|---|
| 276 `+server.js` (22.533 líneas) | 1 archivo + la tabla generada |
| Guardián «todo proxy exige sesión» (vitest) | Se sustituye por el guardián de la lista blanca, que es la misma afirmación pero sobre una tabla |
| Proxies huérfanos de `/knowledge/*` (12 llamadas) | Apuntan a `document` (ADR-055 §7) o desaparecen con la UI que los usaba |
| Cualquier normalización de respuesta duplicada | Una sola, o ninguna |

### 4. La UI que se retira con esto

- **«Preguntar»** en la bandeja (llamaba a `/knowledge/rag`, que responde 503 por diseño).
- **«Sugerir con antecedentes»** en radicar y borradores (mismo endpoint).
- El panel de **disponibilidad de inteligencia** por entidad.

Se **ocultan**, no se dejan apuntando a un 404. «Buscar» y «antecedentes» por texto completo se conservan con su ruta nueva.

## Alternativas consideradas

- **Mantener los proxies por endpoint y consolidar con un helper.** Descartado: reduce líneas pero no cambia la propiedad dañina, que es que cada endpoint tiene un archivo que puede divergir, y que añadir un endpoint obliga a crear un archivo.
- **Que el navegador llame a la app directamente con CORS y un token en memoria.** Descartado: el proyecto eligió no exponer el API al navegador y almacenar tokens en cookies `httpOnly` (ADR-011); revertir eso reabre XSS como robo de token.
- **Un `[...ruta]` abierto sin lista blanca.** Descartado: expondría rutas internas y de administración que hoy no están proxeadas, y convertiría un error de configuración en una superficie de ataque.
- **Servir el API y el frontend desde el mismo origen sin BFF, con la sesión en una cookie que la app lee.** Descartado: hoy funciona precisamente porque el frontend es el que renueva el token; mover eso a la app significa llevar la lógica de cookies y refresh a Python, que es más trabajo que un proxy de 200 líneas.

## Consecuencias

- **~22.500 líneas menos** y un solo sitio donde un error se traduce mal.
- **Añadir un endpoint deja de requerir un archivo de frontend.** La lista blanca se regenera.
- **El BFF pierde la posibilidad de recortar respuestas por endpoint.** Donde hoy un proxy devuelve 5 campos de 30, devolverá 30 y la página elegirá. Es aceptable: el payload ya viaja dentro de la red local, y el recorte en el BFF no era un control de seguridad sino una comodidad.
- **La lista blanca es una lista de seguridad y hay que tratarla así.** Una ruta marcada `publica: true` por error expone datos sin sesión; el guardián tiene que probar que las públicas son exactamente las esperadas, no solo que las privadas exigen sesión.
- **El guardián de la lista blanca sustituye a un guardián existente.** Hay que conservar la afirmación («toda ruta no pública exige sesión») y no solo cambiar la implementación.
- **Las pantallas grandes siguen grandes.** Este ADR no toca 50.506 líneas de Svelte; si el dolor fuese la UI y no la plomería, el rediseño sería otro.

## Implementación

### PR 1 — el proxy, la tabla y los guardianes

- **`frontend/src/routes/api/[...ruta]/+server.js`** delega en `lib/server/bff.server.js`. El navegador llama `/api/v1/…` en el host del frontend (el API vive en otro host en `edge`, así que no hay choque de rutas). Método, query, cuerpo en flujo y respuesta pasan tal cual; de la petición solo viajan `accept`, `accept-language`, `content-type`, `range` y las condicionales, más el token si la ruta no es pública. De la respuesta se quitan las cabeceras de salto, `set-cookie` y `content-encoding`/`content-length` (fetch ya descomprimió). 502 si la app no contesta, 504 si no responde a tiempo (el tope es el de `fetchTimeout.js`, el único). La identidad no la manda el BFF: la app la saca del JWT (ADR-047).
- **Lista blanca generada** (`lib/server/rutasBff.generated.js`) por `npm run rutas:bff` (`python -m docuboto.rutas_bff`) desde el OpenAPI: 390 operaciones `/api/v1/*`, con `publica` según la misma regla que aplica la app (`usuario._es_publica`). Quedan fuera las que entregan o revocan tokens (`/auth/login`, `/refresh`, `/logout`: el token iría al JavaScript del navegador) y las que llama un tercero (devolución postal, OAI-PMH, CMIS). `tests/docuboto/test_rutas_bff.py` falla en CI si la tabla no está al día.
- **Guardianes del frontend.** `bff.test.js`: las públicas son exactamente las 12 esperadas; toda ruta no pública sin sesión es 401 sin leer el cuerpo ni llamar a la app (las ~380, una a una); segmentos codificados (`%2f`, `%2e`, `%5c`), vacíos o de punto no se resuelven. `bff-llamadas.test.js`: todo literal `/api/v1/…` del código del frontend lo acepta alguna ruta de la tabla. `todo-proxy-exige-sesion.test.js` sigue mientras queden proxies por endpoint.
- **Piloto.** «Archivo sellado» (`/admin/preservacion`) y la lista de sellos del expediente llaman a `/api/v1/seals…` y `/api/v1/expedientes/{id}/seals`; se borran sus seis proxies y `sellosProxy.server.js`.
- **Pendiente para los PR siguientes.** Pasar el resto de áreas por lotes (bandeja, expedientes, transferencias, firmas, admin…), retirando sus proxies y su lógica (los 50 que combinan varias llamadas necesitan que la página o la app hagan esa composición). Con las páginas públicas, `edge` tiene que aplicar en el host del frontend la zona `radicacion` a `/api/v1/public/{tenant}/(pqrs|ventanilla)`, como hoy hace con `/radicacion`. Al quedar cero proxies, `todo-proxy-exige-sesion.test.js` y `bffProxyGuards.test.js` se retiran.

### PR 2 — siete áreas pequeñas

- **Pasan al proxy único** perfil, correo, envíos, anulaciones, desclasificaciones, reportes y búsqueda: 33 `+server.js` fuera (quedan 235). Las páginas llaman a `/api/v1/…` con la ruta del backend escrita entera y leen la respuesta tal como la da la app (`hits` y no `results`, la lista y `X-Total-Count` y no `{shipments, total}`…).
- **Las reglas que solo vivían en un proxy pasan a la app.** Aprobar o rechazar una anulación exige `observacion` (no vacía, ≤ 2000): es un acto con efectos jurídicos y el backend la tenía opcional. El motivo de rechazo de una desclasificación cuenta sus 10 caracteres sin los espacios de los lados. `GET /auth/me/totp` y `GET /auth/me/signing-key` responden `Cache-Control: no-store`.
- **Lo que solo era comodidad del proxy se queda en la página o desaparece**: validaciones de forma que el formulario ya hacía, recortes de `page`/`size` que el backend ya acota, listas de campos que los esquemas `extra="forbid"` ya rechazan, UUID que el backend tipa.
- **Composición en la página.** Crear un envío resuelve el número de radicado con `GET /documents/by-tracking/{número}` (coincidencia exacta) y crea con `POST /documents/{id}/envios`.
- **El proxy único conserva el cuerpo de un `DELETE`** (revocar el TOTP lleva el código de step-up).
- Las rutas `/knowledge/search` y `/knowledge/antecedentes` siguen vivas (ADR-051 retiró solo `/rag`, `/availability` y `/transmission`): las pestañas Semántica y Antecedentes de `/busqueda` se quedan.

### PR 3 — transferencias, firmas, archivo físico, borradores y radicación

- **Pasan al proxy único** las cinco áreas: 59 `+server.js` fuera (quedan 176). También `SignAssistant`, `CadenaFirmaModal`, `CertificadoDrawer`, `ExcepcionesFirma`, `ActorPicker`, `TrdSuggestChips` y `divipola.js`, que llamaban a esos proxies desde fuera de su área.
- **Reglas que solo vivían en un proxy, a la app:**
  - **Saneamiento del HTML del editor.** Solo lo hacían los proxies de radicación y de borradores: la API, el MCP y `/documents/{id}/respuesta` guardaban el HTML tal cual. Ahora `document/core/html_sanitizer.py` (allowlist sobre el tokenizador de la biblioteca estándar; reconstruye la salida en vez de dejar pasar la entrada) sanea `observations` de Salida e Interno en `DocumentCreate`, y `cuerpo` de `BorradorCreate`, `BorradorUpdate` y `CombinarResponse`.
  - El `fundamento` de una firma inobtenible y de su revocación cuenta sus 20 caracteres sin los espacios de los lados (antes `"x"` y 19 espacios pasaba).
  - El `motivo` de rechazo de una firma no puede ser solo espacios.
- **Composición en la página:** resolver el código de un expediente a su UUID (`lib/utils/expedientePorCodigo.js`, común a transferencias y archivo físico; coincidencia exacta), etiquetar el listado de transferencias con el código de cada expediente (sin repetir, a lo sumo 60), las sugerencias de clase documental por antecedentes (`docClassSuggestions.js`) y el cuerpo de la solicitud del circuito de firmas de un borrador (`circuitRequest.js`).
- **Defectos que el cambio destapó y quedan corregidos:** la firma en lote mandaba `{solicitud_ids}` y la app pide `{items:[{solicitud_id}]}` (no funcionaba); la lista blanca del proxy de borradores tiraba `radicado_padre_id`.
- **Plazo propio para extraer campos.** El proxy único espera 95 s las cabeceras de `POST /knowledge/ingesta/extract` (el proveedor tiene 90 s, `PLAZO_EXTRACT_S`); el resto sigue con los 30 s de `fetchTimeout.js`.
- **Pendiente.** Las plantillas (`PlantillaCreate`, `plantillas/importar`) aún las sanea solo el proxy de `admin/plantillas`: pasan a la app con el lote de admin. `sanitizeHtml.js` del frontend reescapa el `&` de un `href` en cada guardado (`&amp;` → `&amp;amp;`); el saneador de la app no lo hace.

### PR 4 — bandeja y expedientes

- **Pasan al proxy único** las dos pantallas de trabajo: 53 `+server.js` fuera (30 de bandeja, 23 de expedientes). En `(app)` quedan 118, todos de admin; fuera de `(app)`, los 5 de las páginas públicas. También `HojaRuta`, `WorkflowBoard`, los modales de trámite (`Asignar`, `Trasladar`, `Transaccion`, `Revertir`, `FinalizarTramite`), `HistorialAcceso`, los cajones de disposición y publicación, `EditarMetadatosModal`, `RetencionesLegalesPanel` y `VincularRadicadosDrawer`.
- **Reglas que solo vivían en un proxy, a la app:**
  - **El cuerpo se sanea también al leer.** `DocumentResponse.observations_html` (calculado) devuelve el HTML de Salida/Interno pasado por `html_sanitizer.py`; antes lo calculaba el proxy de la bandeja, y el `PATCH`, el lote y la importación guardan sin sanear.
  - **Motivos sin relleno de espacios** (`str_strip_whitespace`): reclasificar, corregir el vencimiento (10), publicar, solicitar la anulación, revertir, finalizar (5) y devolver; en expedientes, el fundamento de publicación y el fundamento (10) y el acta de una retención legal.
  - **Desvincular un radicado de un expediente exige `causal`** (`422 causal_requerida`): la desvinculación queda en el índice como hueco trazable y debe motivarse.
  - **El nombre de un expediente no puede quedar vacío** (el `UPDATE` con `COALESCE` lo sobrescribía con `""`).
  - **Una cadena de visto bueno no repite revisor** (`CadenaCreate`; la base no lo impide).
- **Defectos que el cambio destapó y quedan corregidos:** la disposición «eliminar» o «marcar para eliminación» fallaba siempre con `422`, porque la lista blanca del proxy tiraba el `fundamento` que la app exige (el cajón pide ahora el fundamento en esa rama); y cinco modales ramificaban por un `err.status` que nunca venía: ahora usan `res.status`.
- **Rutas lentas.** El proxy único espera 185 s a `POST /preservacion/migrar-formato` (Ghostscript y veraPDF) y 600 s a `GET /expedientes/{id}/export.zip` (el ZIP se arma entero antes de responder), además de los 95 s de extraer campos. El `edge` les da 600 s en el host del frontend: con los 60 s generales las cortaba aunque el proxy esperara más (ya le pasaba a extraer campos desde el PR 3). `bff.test.js` comprueba que la regex del `edge` cubre esas rutas y que su plazo no es menor.
- **Se retira `bffProxyGuards.test.js`**: solo muestreaba proxies de bandeja y expedientes. `todo-proxy-exige-sesion.test.js` sigue sobre los de admin.

### PR 5 — instrumentos archivísticos de admin

- **Pasan al proxy único** PINAR, TRD, TVD, eliminación y preservación: 55 `+server.js` fuera, con sus ayudantes `pinarProxy.server.js`, `trdCircuitoProxy.server.js` y `trdFases.server.js`. Quedan 63 en `(app)`, todos de admin. `InstrumentLifecycleActions` pierde la prop `basePath`: las rutas del ciclo de vida van escritas enteras para TRD y TVD.
- **Reglas que solo vivían en un proxy, a la app.** Casi todas son el mismo defecto: el backend contaba los mínimos con los espacios (`min_length` sobre el texto crudo) y solo el proxy recortaba, así que un acto hecho de espacios pasaba llamando a la API. Ahora `str_strip_whitespace` en:
  - el circuito del Ac. AGN 001/2024 de TRD y TVD (aprobar, devolver, registrar en el RUSD, convalidar) y las escrituras de su contenido;
  - valoración y selección de la TVD, la decisión sobre la disposición vencida y el código del lote de eliminación;
  - el aval, la anulación y el acta de un lote de eliminación;
  - el acto que aprueba el PINAR y sus aspectos, objetivos, proyectos e instrumentos.
- **Otras reglas movidas:** el `disposition` de un `PATCH` de TRD o TVD es la lista cerrada (era texto libre sin `CHECK`); el nombre de una serie, agrupación o tipo documental no queda vacío (`COALESCE`); las fechas extremas de una TVD y las de un proyecto PINAR van en orden (`422` en vez del `500` del `CHECK`); una priorización tiene al menos una celda.
- **Defectos que el cambio destapó y quedan corregidos:** guardar la priorización del PINAR y la articulación de un proyecto con sus aspectos fallaba siempre con `422` (el proxy mandaba un objeto donde la app pide una lista). Arreglado eso, el diálogo de articulación habría borrado los vínculos existentes al guardar, porque la respuesta del proyecto no los traía: ahora trae `aspecto_ids`. El plan de preservación ya no guarda en silencio los valores por defecto cuando el número de copias o la periodicidad quedan en blanco: la página lo dice.
- **Ruta lenta:** ejecutar un lote de eliminación (hasta 500 expedientes purgados y sus lápidas selladas antes de responder) espera 600 s en el proxy y en el `edge`. Con 30 s el usuario veía un `504` en un acto irreversible que la app seguía ejecutando.
- **El guardián del contrato de admin lee también las páginas.** `admin-gate-contrato.test.js` solo leía loaders y `+server.js`: con cada lote migrado perdía de vista las llamadas que pasaron al navegador. Ahora lee las páginas, los módulos y `lib/components/features/<área>`, sin los comentarios, y entiende el método de un ayudante (`enviar(url, …)`) o pasado como argumento.

### PR 6 — el resto de admin

- **Pasan al proxy único** grupos, usuarios, dependencias, claves de firma, auditoría, interoperabilidad, correo, notificaciones, inteligencia, colas, parámetros, metadatos, flujos (reglas y reasignación), catálogos, terceros y plantillas: 63 `+server.js` fuera. En `(app)` no queda ninguno, y `bff.test.js` falla si vuelve a aparecer uno. Se retira `todo-proxy-exige-sesion.test.js`: su censo quedó vacío, y la misma afirmación (toda ruta no pública exige sesión) la hace `bff.test.js` sobre la tabla.
- **Las plantillas se sanean en la app.** `PlantillaCreate` sanea el cuerpo con `document.core.html_sanitizer` (el mismo de borradores y documentos) y rechaza el que se queda sin contenido; `PlantillaResponse` sanea también al leer. Con eso se borra `sanitizeHtml.js`, el último saneador del frontend, y su `attachSafeCuerpo`: la vista usa `cuerpo` tal como llega. De paso desaparece su defecto conocido: re-escapaba el `&amp;` del `href` de un enlace en cada guardado.
- **Reglas que solo vivían en un proxy, a la app** (cada una con su prueba):
  - recortar antes de contar mínimos (`str_strip_whitespace`): grupos, usuarios (no la contraseña), dependencias y sus mapeos de nombre, festivos, metadatos, reglas de flujo, catálogos, ítems de carga masiva de documentos y expedientes, comentario de exportación, webhooks e inteligencia;
  - los `PATCH` de dependencias, catálogos, elementos de metadatos y reglas rechazan un `null` explícito en columnas `NOT NULL` (`422` en vez del `500` del `UPDATE`);
  - el `doc_type` de un ítem de carga masiva es la lista cerrada `E`/`S`/`I` y su asunto no queda vacío; el campo libre `dest_dept` se retira (ADR-032);
  - un `secret` de webhook en blanco es «sin secreto»;
  - los booleanos del asistente son estrictos;
  - la reasignación en cascada exige `confirm: "REASIGNAR"`.
- **Frases de confirmación.** La de la reasignación en cascada pasa a la app porque es un acto masivo e irreversible sobre una dependencia entera. La de revocar la clave de firma de otro usuario («REVOCAR») se queda en la pantalla, como «REENROLAR» en el perfil (PR 2): `signingKeyConfirm.js` las define como barreras de la pantalla, y el control real es el permiso administrativo. Desde el CR-001 (UI-63) esas dos frases ya no existen: la pantalla confirma con `ConfirmDialog`, y el control sigue siendo el permiso.
- **Defectos que el cambio destapó y quedan corregidos:**
  - el proxy de catálogos descartaba `ambito`: el ámbito de una causal no se podía fijar ni cambiar desde la pantalla;
  - un `secret: ""` llamando a la API se cifraba, y cada entrega se firmaba con una clave vacía;
  - un ítem de carga masiva con un tipo inventado o un asunto de espacios entraba al lote y fallaba al procesarse;
  - el `PATCH` de una dependencia con `{"sigla": null}` daba `500`;
  - editar un elemento de metadatos con la etiqueta en blanco se ignoraba en silencio;
  - el motivo del asistente admitía 1000 caracteres en la pantalla y 500 en la app;
  - el proxy de inteligencia bloqueaba con `400` un `PUT` válido que solo volvía a declarar la transmisión.
- **Rutas lentas:** la reasignación en cascada, exportar, importar y verificar la cadena de auditoría esperan 600 s; probar una cuenta de correo, 95 s. Las cinco están en `PLAZOS_LARGOS` y en el `location` largo del `edge`.
- **Pendiente para el PR de cierre.** Las cinco rutas de las páginas públicas (`consulta`, `indice-clasificados/csv` y las tres de `radicacion`), el límite de tasa del `edge` para pqrs y ventanilla públicas en el host del frontend, y el estado de este ADR.

### PR 7 — las páginas públicas y el cierre

- **Pasan al proxy único** las cinco rutas de `(public)`: la consulta por código (`/consulta/api`), la descarga del índice de clasificados en CSV (`/indice-clasificados/csv`) y la ventanilla (`/radicacion/api`, `…/politica` y `…/reto`). Las páginas llaman a `/api/v1/public/{entidad}/…`, que ya estaban en la lista blanca como públicas (las 12 de siempre: no cambia ninguna). Queda **un** `+server.js` en todo el frontend, y `bff.test.js` falla si aparece cualquier otro, también bajo `(public)`.
- **El slug de la entidad del portal viaja al navegador.** Las páginas públicas lo necesitan para armar la ruta; lo entrega `(public)/+layout.server.js` desde `PORTAL_TENANT_SLUG` (nunca desde la URL). No es un secreto: es el identificador de las rutas públicas de la app, el mismo que sirve el host del API.
- **El proxy único reenvía `Idempotency-Key`.** La ventanilla pública la manda por envío para que un reintento de red reciba el mismo radicado (AREA-02-07); sin ella en la lista de cabeceras, cada reintento habría gastado otro consecutivo.
- **Reglas que solo vivían en un proxy, a la app:**
  - el código de verificación de `GET /public/{tenant}/verify/{code}` son 32 hexadecimales; otra forma es `400 codigo_invalido` sin consultar la base. Se acepta en mayúsculas (la app lo guarda en minúscula; antes daba un 404);
  - el CSV del índice de clasificados sale con `Cache-Control: no-store`.
  El reto ya salía de la app con `no-store` y solo con sus cinco campos (`RetoAntirrobots`), y el contacto de un `503 antirrobots_no_disponible` ya lo filtraba la página con `normalizarContacto`: lo que el proxy repetía no se mueve.
- **Lo que era presentación se queda en la página:** el 404 neutro de la consulta («No encontramos ningún trámite…»), el 404 de la ventanilla («Esta entidad no tiene ventanilla disponible») y la comprobación de la forma del código antes de salir a la red (un código con `/` ni siquiera llegaría a la app). `politicaVentanilla.js` pasa a `lib/utils` y lo usan la carga SSR y la página al recargar la política tras un `409`.
- **Ruta lenta:** el CSV del índice lee todos los radicados clasificados de la entidad y sus series antes de responder: 120 s en el proxy, dentro del `location` largo del `edge`.
- **Límite de tasa en el host del frontend.** `edge` aplica la zona `radicacion` (5/min por IP, solo `POST`) a `/api/v1/public/{entidad}/(pqrs|ventanilla)` también en el host del frontend: es el mismo cubo que en el host del API. Se retira el `location /radicacion`, que solo frenaba el `POST` al proxy que ya no existe. `bff.test.js` comprueba que las dos altas públicas de la lista blanca caen en esa zona, y que cada ruta con plazo largo cae, en el host del frontend, en un `location` con un `proxy_read_timeout` suficiente.
- **Limpieza de lo que dejaron PR 1–6:** `radicadoRef.js` (su último importador era el proxy de lotes de expedientes), `parseCodigoDependencia` y los tipos `ShipmentStatusUpdate`, `SignatureBatchBody` y `Antecedente`, sin consumidores; los comentarios y la documentación que aún describían un proxy por área (README del frontend, `ARCHITECTURE.md`, `pantallas`, `security-audit`, `technical-reference`, `Dockerfile`, `vite.config.js`, `hooks.server.js`, `clientIp.js`, `securityHeaders.js`).

