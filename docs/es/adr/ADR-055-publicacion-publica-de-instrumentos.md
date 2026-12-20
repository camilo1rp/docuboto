# ADR-055: Lo que la Ley 1712 obliga a publicar se publica

**Estado**: **Implementado**. PR 1 (2026-12-17): la publicación de los instrumentos (§1): índice, CCD en JSON, CSV y XML, TRD y TVD convalidadas por código y PINAR vigente, sin sesión. PR 2 (2026-12-17): la pantalla pública que los enlaza, en `/instrumentos`. PR 3 (2026-12-17): buscar asistido y antecedentes en `document` (§7). PR 4 (2026-12-17): la TCA (§2), administrada con la serie, en el índice firmado y publicada. PR 5 (2026-12-19): metadatos mínimos por serie (§4). PR 6 (2026-12-20): foliado escrito (§3). PR 7 (2026-12-20): citas normativas verificadas o retiradas (§5). PR 8 (2026-12-20): `conformidad.md` sustituye al roadmap (§6). Ver «Plan de implementación» al final.
**Fecha**: 2026-11-07
**Autores**: Camilo Romero
**Relacionados**: [ADR-015](ADR-015-trd-ccd-modelo.md) (TRD/CCD), [ADR-022](ADR-022-indice-electronico-v2-metadatos.md) (índice electrónico), [ADR-025](ADR-025-trd-instrumento-convalidado-versionado.md) (TRD convalidada), [ADR-040](ADR-040-cuadro-de-clasificacion-derivado-y-fases-de-la-trd.md) (CCD derivado), [ADR-038](ADR-038-antirrobots-altcha-y-ficha-provisional.md) (antirrobots), [ADR-054](ADR-054-la-firma-dice-la-verdad.md)

---

## Contexto

La Ley 1712 de 2014 obliga a publicar los instrumentos archivísticos: el art. 9 y el art. 13 (esquema de publicación y cuadro de clasificación) y el art. 12 (información mínima obligatoria). El Decreto 1080 de 2015 art. 2.8.2.5.8 obliga a publicar el PINAR.

El sistema implementa los instrumentos y no los publica. Verificado:

- **TRD/CCD**: `archive/routers/trd.py` gatea todas sus rutas con `require_permission("USUA_PERM_TRD")`. Los routers públicos de `archive` son dos: `public_indice.py` (índice de clasificados y reservados, art. 20) y `public_eliminacion.py` (publicidad previa de la eliminación). **No hay ruta pública del cuadro de clasificación.** El código documenta la obligación de publicar como *justificación* para abrir la lectura a usuarios autenticados, que no es la misma cosa.
- **PINAR**: `tenant/routers/pinar.py:78` gatea el router completo con `USUA_PERM_ADMIN`. `docs/es/api.md:378-380` dice que la publicación *«es un acto hacia fuera —una pantalla pública—»*, y esa pantalla no existe.
- **Folios**: `GET /api/v1/expedientes/{id}/foliado` **calcula** los folios por posición sobre los ítems vinculados. No hay ningún endpoint que escriba el número de folio: el campo `folios` de un vínculo es una cantidad que declara quien lo crea. Es una vista, no un acto de foliación. El propio `docs/es/api.md:1248` aclara que *«el índice electrónico normativo es E15»*.
- **Metadatos mínimos**: las plantillas son opt-in por tipo documental y por serie. Un tipo sin plantilla activa guarda `metadata` sin validar. La obligación de metadatos mínimos (Acuerdo AGN 001/2024) no está garantizada hasta que cada serie declare la suya — y nada obliga a declararla.
- **Tabla de control de acceso (TCA)**: la política vive dentro del índice firmado como `<listaControlAcceso>` con `modelo="no-read-up"`. No existe como instrumento administrable. La única aparición de «tabla de control de acceso» en el código es el nombre de una serie sembrada en `archive/migrations/seeds/fondecund_trd.sql:122`.

Había además cuatro citas normativas marcadas como no verificadas en los propios ADR: Decreto 103 de 2015 arts. 29 y 40 (ADR-039, con `[confirmar campos]`), Ley 1448 de 2011 art. 144 (ADR-043, `[confirmar]`), la correspondencia de artículos del Acuerdo AGN 002 de 2004 con el 001 de 2024 (ADR-026), y el Acuerdo AGN 004 de 2013 que ADR-015 citaba aunque está derogado. El PR 7 las resolvió contra el texto oficial (ver «PR 7»).

## Decisión

### 1. Publicación de los instrumentos, como superficie propia

Se añade un prefijo público de instrumentos, hermano de `/api/v1/public/archive/`:

| Ruta | Contenido | Norma |
|---|---|---|
| `GET /api/v1/public/archive/instrumentos/{tenant}` | Índice de instrumentos publicados de la entidad | Ley 1712 art. 9 |
| `GET /api/v1/public/archive/instrumentos/{tenant}/ccd` (`.xml`, `.csv`) | Cuadro de clasificación derivado del organigrama (ADR-040) | Ley 1712 art. 13 |
| `GET /api/v1/public/archive/instrumentos/{tenant}/trd/{code}` | Una TRD/TVD convalidada, versión vigente y sus series | Ley 1712 art. 9, Acuerdo AGN 001/2024 |
| `GET /api/v1/public/archive/instrumentos/{tenant}/pinar` | PINAR vigente y su estado | Decreto 1080/2015 art. 2.8.2.5.8 |

Reglas:

- **Solo lo convalidado y vigente.** Una TRD en `borrador`, `aprobada` o `devuelta` no se publica: publicar un borrador es publicar información que no rige. La condición es `estado='convalidada'` y la versión que gobierna.
- **Sin contenido documental.** Publica estructura (series, subseries, códigos, retención, disposición, productor), nunca radicados.
- **Marcado `_PUBLIC`**, que es el chokepoint que ya usan `oai.py` y `public_indice.py` para impedir que una ruta pública herede el `search_path` de una entidad equivocada.
- **Sin ALTCHA y sin sesión**: es publicación, no formulario.
- **`GET /api/v1/public/archive/instrumentos/{tenant}/ccd` es el que responde al art. 13**, y es el que un ciudadano puede enlazar.

### 2. La TCA se vuelve un instrumento administrable

Se modela como una tabla, no como un elemento del índice:

`tca (serie_id, categoria_acceso, fundamento_legal, plazo, autoridad, version, convalidada_en)`

- Se administra en `/admin/trd` junto a la serie.
- El índice electrónico **sigue** llevando `<listaControlAcceso>`, pero generado desde esta tabla, no escrito a mano.
- Se publica en `GET …/instrumentos/{tenant}/tca` — una TCA que no se publica no sirve al ciudadano que quiere saber quién puede ver qué.

### 3. Foliado: se escribe, no se calcula

- Se añade `POST /api/v1/expedientes/{id}/foliado` que **asigna** folios con una secuencia por expediente, en una transacción, escribiendo `folio_desde`/`folio_hasta` en cada vínculo y un asiento de auditoría por acto.
- `GET /{id}/foliado` deja de inferir por posición: lee lo escrito. Un expediente sin foliar responde `409 expediente_sin_foliar`, no una lista inventada.
- La re-foliación (corregir un folio mal puesto) es un acto propio, auditado, que exige `USUA_PERM_EXPEDIENTE` a nivel 3 y no toca el índice firmado sin reconstruirlo.

### 4. Metadatos mínimos: obligatorios por serie, no por plantilla

- Se invierte la condición: una serie TRD **debe** declarar su plantilla de metadatos antes de poder convalidarse. El convalidation circuit ya existe y ya bloquea; se le añade esta condición.
- Un tipo documental sin plantilla activa deja de aceptar radicados (`422 metadatos_no_declarados`) en vez de guardar sin validar.
- Los radicados importados o históricos se admiten con una marca `metadatos_heredados` visible en la ficha, para que la deuda sea explícita en lugar de invisible.

### 5. Las citas normativas se verifican o se retiran

Cada cita marcada se resuelve con el texto de la norma a la mano, y se corrige el ADR que la sostiene:

| Cita | Acción |
|---|---|
| Decreto 103/2015 arts. 29 y 40 (hoy DUR 1081/2015) — ADR-039 | Verificar artículo y campos; corregir `[confirmar campos]` |
| Ley 1448/2011 art. 144 — ADR-043 | Verificar; si el artículo no sostiene el hold, elegir el que sí |
| Acuerdo AGN 002/2004 ↔ 001/2024 — ADR-026 | Verificar correspondencia; si no es verificable, citar solo el 001/2024 |
| Acuerdo AGN 004/2013 — ADR-015 | Marcar como derogado en el texto, como ya hizo ADR-025 |

Regla: **una cita con `[confirmar]` no puede sostener una función de cumplimiento.** O se verifica, o la función se describe como decisión de producto y no como obligación.

### 6. El roadmap se sustituye por una lista de conformidad con pruebas

`docs/es/roadmap.md` tiene 36 marcas «Pendiente» dentro de casillas marcadas como hechas, y afirma que las rutas batch dan 404 cuando `api-gateway/app/routers/proxy.py:128-129` las registra. Una lista cuya casilla contradice su texto no informa.

Se sustituye por `docs/es/conformidad.md`: una fila por obligación normativa, con la norma, el archivo que la implementa y **el nombre de la prueba que la demuestra**. Sin prueba, la fila dice «no demostrado», aunque el código exista. Una prueba de arquitectura comprueba que cada fila que dice «demostrado» nombra un test que existe.

### 7. Las rutas de conocimiento que se retiran con ADR-051 tienen destino

`/knowledge/search` y `/knowledge/antecedentes` se convierten en rutas de `document` (`GET /api/v1/search` ya existe y es la implementación real; se añade `/api/v1/search/antecedentes`). El frontend cambia de prefijo en el proxy único (ADR-056). Buscar y ver antecedentes **no desaparecen**; lo que desaparece es la capa que solo los reempaquetaba.

## Alternativas consideradas

- **Publicar los instrumentos desde el frontend, con datos servidos por el API autenticado y una cuenta de servicio.** Descartado: haría que la publicación dependiera de una credencial de servicio y de la salud de un login, y sería imposible de enlazar desde un portal de transparencia externo. La publicación es anónima por definición.
- **Publicar también las TRD en borrador para mostrar el trabajo en curso.** Descartado: publicar un instrumento que no rige induce a error sobre cuáles son las reglas de la entidad.
- **Dejar el foliado como vista.** Descartado: el foliado es un acto archivístico, y una vista que finge folios numerados es peor que no tener foliado, porque produce un número que no consta en ningún sitio.
- **Metadatos mínimos por plantilla global.** Descartado: cada serie tiene campos propios (Acuerdo AGN 001/2024), y una plantilla global produciría campos irrelevantes y ausentes a la vez.
- **Mantener el roadmap y corrigiéndolo.** Descartado: el problema no es una entrada desactualizada, es el formato. Una casilla no puede probar que algo existe; una prueba sí.

## Consecuencias

- **Se cierran cuatro brechas que un ciudadano puede observar hoy.** La publicación del CCD es la más visible: hoy el sistema no puede responder a «¿cuál es el cuadro de clasificación de esta alcaldía?».
- **Cuatro superficies públicas nuevas** que hay que limitar por tasa y por tamaño de respuesta.
- **La TCA obliga a poblar una tabla por serie.** Es trabajo de la entidad, no del sistema, y el convalidation circuit lo hace visible al convalidar.
- **El foliado cambia el modelo de datos** (`folio_desde`/`folio_hasta` en el vínculo) y toca el índice electrónico. Es el cambio más invasivo de este ADR y va después de la fusión.
- **Metadatos obligatorios pueden bloquear una entidad nueva** hasta que declare sus plantillas. Es intencional y tiene que estar en el runbook de alta.
- **El roadmap desaparece como documento.** Se archiva como histórico y `conformidad.md` toma su lugar; el guardián que compara casillas abiertas ES/EN se retira con él.
- **Cuatro ADR se corrigen en su texto**, no solo en este. Es trabajo de documentación con impacto en la credibilidad del resto.

## Plan de implementación

Censo al empezar (2026-12-17): nada de este ADR está en el código. Las rutas públicas de `archive` siguen siendo dos (`public_indice.py` y `public_eliminacion.py`), el PINAR solo se lee con `USUA_PERM_ADMIN`, el foliado se calcula por posición, no hay tabla TCA, los metadatos siguen siendo opt-in, `knowledge` conserva `/search` y `/antecedentes`, y `roadmap.md` sigue vivo. El texto del contexto es anterior a ADR-047 y ADR-056: ya no hay `api-gateway` ni proxies por endpoint, y donde dice «convalidation circuit» se entiende el circuito de convalidación de ADR-025.

**Nombres.** Las rutas y los identificadores nuevos van en inglés (CONTRIBUTING, regla 1): el prefijo del §1 es `/api/v1/public/archive/instruments/{tenant}`, no `…/instrumentos/…`. Las siglas archivísticas (CCD, TRD, TVD, PINAR, TCA) se quedan como están.

Un PR por pieza, de menor a mayor riesgo:

1. **Publicación de los instrumentos (§1).** `archive/routers/public_instruments.py`: el índice, el CCD (`/ccd`, `/ccd.csv`, `/ccd.xml`), `/trd/{code}`, `/tvd/{code}` y `/pinar`. Cada respuesta tiene su esquema de lista blanca, no el de la API autenticada, y una prueba fija sus claves. Límite por IP en `edge` como la cosecha OAI/CMIS.
2. **La pantalla pública** en `(public)/` que enlaza esos documentos, por el proxy único (ADR-056).
3. **Buscar y antecedentes en `document` (§7)**, y fuera las rutas de `knowledge` que solo los reempaquetaban.
4. **La TCA (§2)**: tabla, administración junto a la serie, `<listaControlAcceso>` generada desde ella y `/tca` público.
5. **Metadatos mínimos por serie (§4)**: condición de convalidación, `422 metadatos_no_declarados` y la marca de heredados.
6. **Foliado escrito (§3)**: el cambio de modelo, el acto, la re-foliación y el `409`.
7. **Citas (§5)**: con el texto de cada norma a la mano. Lo que no se pueda verificar se describe como decisión de producto.
8. **`conformidad.md` (§6)** con su guardián; `roadmap.md` pasa a histórico.

### PR 1 — los instrumentos se publican

- **`archive/routers/public_instruments.py`**, prefijo `/api/v1/public/archive/instruments/{tenant}`: el índice (`/`), el CCD (`/ccd`, `/ccd.csv`, `/ccd.xml`), `/trd/{code}`, `/tvd/{code}` y `/pinar`. Sin sesión, sin ALTCHA, sin `public_interop_enabled` (es obligación legal, como el índice de clasificados) y con `Cache-Control: no-store`.
- **Solo lo que rige.** Las series se leen por `v_trd_series` o `v_tvd_agrupaciones` con la condición de `ux_trd_series_vigente` (`convalidada` o `migrada`, sin `valid_to`): un código TRD no devuelve una agrupación TVD, y un borrador, una versión aprobada, una devuelta o una derogada no existen para estas lecturas. El PINAR publicado es el que está en ejecución o, si no hay, el último aprobado (`PinarRepository.get_published_plan`), y llega a archive por `tenant.api.published_pinar`.
- **Un solo cuadro.** El CCD público es el mismo `get_cuadro_clasificacion` de la pantalla autenticada, según lo convalidado y sin borradores; se le quitan los `avisos`, que son indicaciones para quien administra la TRD. El CSV es una fila por dependencia, serie y subserie, con las fórmulas neutralizadas; el XML (`urn:orpycamcp:ccd:v1`) es el árbol sección > dependencia > serie > subserie.
- **Listas blancas propias** (`archive/schemas/public_instruments.py`), no los esquemas de la API autenticada. No salen ids, autoría, el acta del Comité, el radicado del RUSD, la justificación de valoración de una TVD ni, del PINAR, el responsable, el recurso y el seguimiento de cada proyecto (texto libre que puede nombrar a una persona).
- **Sin oráculo de entidades.** Una entidad inexistente responde lo mismo que una sin nada publicado: el índice vacío o `404 instrument_not_published`. Si el PINAR no se puede leer, `503 instruments_unavailable`, nunca un índice incompleto.
- **Límite.** En `edge`, el cubo por IP de la cosecha OAI/CMIS (`cosecha_ip`, 30/min con ráfaga de 10).
- **Desviación declarada.** El §1 dice «`estado='convalidada'`»; se publica también `migrada`, que es la versión que rige de una TRD heredada (ADR-025 D6) y la que ya cuentan el cuadro y la lista sin circuito.

### PR 2 — la pantalla pública

- **`(public)/instrumentos`**: el índice (`/instrumentos`), el cuadro (`/instrumentos/ccd`), una serie o agrupación (`/instrumentos/trd/{code}`, `/instrumentos/tvd/{code}`) y el PINAR (`/instrumentos/pinar`). La landing enlaza el índice junto a la eliminación y el índice de clasificados.
- **Una lectura común** (`$lib/server/publicInstruments.server.js`), en el servidor y sin sesión, con el tenant del portal (`PORTAL_TENANT_SLUG`). Distingue tres casos que las páginas no confunden: sin tenant (no se llama a nada), no publicado (404) y no se pudo consultar (503 o red). En el índice, el fallo se anuncia y no se presenta como «no hay instrumentos»; en las demás, 404 y 503.
- **El cuadro** se aplana con `aplanarCuadro`, el mismo de la pestaña «Cuadro» de `/admin/trd`. Las descargas CSV y XML van por el proxy único (ADR-056), que ya tenía las rutas desde el PR 1.
- **`[kind]`** solo admite `trd` o `tvd`; otro valor es 404 sin llamar a la app.
- La ruta de la pantalla va en español (`/instrumentos`), como las demás páginas públicas (`/eliminacion`, `/consulta`, `/indice-clasificados`): es la dirección que un ciudadano escribe o comparte. Las rutas del API siguen en inglés. Se entregó como `/instruments` y el PR 3 la renombró, por decisión del usuario.

### PR 3 — buscar y antecedentes en `document` (§7)

- **`POST /api/v1/search/semantic`** y **`POST /api/v1/search/precedents`** (`document/routers/assisted_search.py`) sustituyen a `/knowledge/search` y `/knowledge/antecedentes`, con el mismo cuerpo, la misma respuesta y los mismos gates: la bandera de la entidad primero y `PERM_CONOCIMIENTO` nivel 1 después (ADR-037). Los nombres van en inglés (regla de identificadores nuevos); el ADR proponía `/api/v1/search/antecedentes`.
- **Desviación declarada.** El texto de §7 llamaba a esas rutas una capa que «solo los reempaquetaba». No era así: con la entidad en `ppi`, buscar y antecedentes se delegan al proveedor y cada cita se rechequea (ADR-045 §5). Eso se conserva. La delegación sigue en `knowledge` y document la pide por `knowledge.api.delegated_search`; lo que desaparece es el viaje de vuelta a `document.api.search`, porque el respaldo local ya es la búsqueda de document con la conexión de la petición.
- **Fail-closed intacto**: si el texto completo no responde, `503 search_unavailable`, nunca una lista vacía.
- `knowledge/routers/knowledge.py` se borra; a `knowledge` le quedan la ingesta y el retorno del proveedor. El frontend (`/busqueda` y las sugerencias de clase documental) cambia de ruta en el proxy único, y la tabla del BFF se regenera.
- Las pruebas de las dos rutas pasan a `tests/document/test_assisted_search.py` y `test_assisted_search_gates.py`, con una nueva para antecedentes delegados que excluyen el pivote; `tests/knowledge/test_knowledge.py` comprueba que las rutas viejas ya no responden.
- La pantalla pública del PR 2 pasa de `/instruments` a `/instrumentos`.

### PR 4 — la TCA (§2)

- **`trd_series_tca`** (`500_trd_series.sql`): una fila por versión de serie o agrupación, con `access_level` (1 pública, 2 reservada, 3 clasificada), `reserve_cause`, `legal_norm` y `reserve_term_months`. Las causales son el catálogo cerrado de ADR-039 (`document.core.causales_reserva`): art. 18 sin plazo para la clasificada, art. 19 con plazo de 1 a 180 meses para la reservada, la norma con el mismo patrón de cita, y nada de eso para la pública. Dos CHECK lo fijan en la base, y una prueba los compara con el catálogo.
- **Va con la versión.** Se escribe solo mientras la versión es borrador: el trigger `trg_trd_tca_append_only` lo niega fuera de borrador aunque se salte el servicio, y la API responde `409 trd_version_inmutable`. Se convalida con la serie, y una versión nueva (TRD o TVD) nace con una copia de la TCA de la vigente.
- **Administración** en `/admin/trd` y `/admin/tvd`, botón «Acceso» de cada versión: `GET`, `PUT` y `DELETE /api/v1/trd/{serie_id}/tca`, con `USUA_PERM_TRD` (nivel 3 para escribir) y asientos `archive.tca_updated` y `archive.tca_removed`. Fuera de borrador o sin nivel 3 se muestra y no se edita.
- **En el índice firmado**, `<listaControlAcceso>` lleva un `<tablaControlAcceso>` opcional con la serie, su versión, el nivel, la categoría y, si aplica, la causal, la norma y el plazo. Una subserie sin TCA propia hereda la de su serie. El acceso al expediente lo sigue decidiendo su `nivel_seguridad` (`<politicaAcceso>`); la TCA es la política declarada de la serie y no se aplica sola. El XSD del índice v4 la admite y se valida antes de sellar.
- **Publicación.** `GET /api/v1/public/archive/instruments/{tenant}/tca` lista la TCA de lo que rige (convalidada o migrada, sin `valid_to`), sin ids. El índice la enlaza solo si hay al menos una, y la pantalla pública está en `/instrumentos/tca`.
- **Desviaciones declaradas.**
  - El §2 proponía `tca (serie_id, categoria_acceso, fundamento_legal, plazo, autoridad, version, convalidada_en)`. La versión y la convalidación ya son de la serie, y duplicarlas abría la puerta a que no coincidieran. Quién puede ver es el RBAC vivo, no un dato que se firme. Por eso la tabla es `trd_series_tca`, con columnas en inglés y sin esas tres.
  - «Generada desde esta tabla» no sustituye a `<politicaAcceso>`: la TCA se añade al lado. Hacerla cumplir cambiaría el acceso a expedientes que ya existen, y queda para una decisión aparte.
  - Declarar la TCA de una TRD ya convalidada exige abrir una versión nueva: es lo mismo que cambiar su retención.

### PR 5 — metadatos mínimos por serie (§4)

- **Convalidar exige plantilla.** Una serie TRD, subserie o agrupación TVD sin plantilla activa de expediente responde `409 trd_serie_sin_plantilla`. El gate corre dentro de la transacción, después del re-apunte de `expediente_metadata_templates`, para que una versión nueva herede la plantilla de la que sustituye.
- **Radicar exige plantilla del tipo.** `POST /documents`, el lote, el borrador y la respuesta rápida responden `422 metadatos_no_declarados` si el `doc_class` no tiene plantilla activa. Abrir un expediente con serie, también. El lote de expedientes falla el ítem.
- **Importación.** `POST /import` sigue admitiendo el paquete y marca `inherited_metadata`. La ficha de la bandeja lo muestra. Un `PATCH` de un alta nativa sin plantilla responde el mismo 422; uno de un radicado heredado puede seguir sin plantilla. Si más tarde se valida contra una plantilla, la marca se apaga.
- **Desviación declarada.** El §4 nombra la marca `metadatos_heredados`. La columna nueva va en inglés (`inherited_metadata`), como el resto de identificadores nuevos.

### PR 6 — foliado escrito (§3)

- **El acto.** `POST /api/v1/expedientes/{id}/foliado` (`USUA_PERM_EXPEDIENTE`, `crud≥2`) asigna rangos en una transacción: recorre los vínculos vigentes por `orden_documental`, escribe `folio_from`/`folio_to`, marca `expedientes.foliated_at`, regenera el índice y deja asiento `archive.expediente_foliated`. Un conteo `folios` ausente o 0 ocupa un folio.
- **La lectura.** `GET /{id}/foliado` lee lo escrito. Sin foliar, o con un vínculo vigente sin rango, responde `409 expediente_sin_foliar`.
- **Re-foliación.** `POST /{id}/foliado/refoliate` (`crud≥3`) reescribe una secuencia completa y deja `archive.expediente_refoliated`. Un vínculo nuevo después de foliar deja el expediente incompleto: `GET` vuelve a 409 y `POST /foliado` completa la secuencia. El índice firmado no se toca: el acto exige el expediente abierto.
- **Índice.** El snapshot `expediente_indice_item` guarda `folio_from`/`folio_to`; el XML v4 emite `<folioDesde>`/`<folioHasta>` cuando existen.
- **Desviación declarada.** El §3 nombra `folio_desde`/`folio_hasta`. Las columnas nuevas van en inglés (`folio_from`/`folio_to`, `foliated_at`).

### PR 7 — citas normativas verificadas o retiradas (§5)

Contrastadas el 2026-12-20 contra Función Pública, el AGN y el texto del Acuerdo 001 de 2024.

| Cita | Resultado |
|---|---|
| Decreto 103/2015 arts. 29 y 40 — ADR-039 | El Decreto 103 está compilado. El tope de 15 años desde la generación es el DUR 1081 art. 2.1.1.4.2.3. Los campos del índice están en el art. 2.1.1.5.2.2, **para cada información** calificada; el art. 2.1.1.5.2.1 (ex art. 39) no lista campos. Agrupar por serie queda como decisión de producto. La clasificada sin plazo es la Ley 1712 art. 18 parágrafo. |
| Ley 1448/2011 art. 144 — ADR-043 | El art. 144 no sostiene el hold. La conservación permanente es el Acuerdo 001/2024 art. 9.1.2.2 y la Ley 594 arts. 19 parágrafo 2 y 49. El levantamiento solo por acto de autoridad competente queda como decisión de producto. |
| Acuerdo AGN 002/2004 ↔ 001/2024 — ADR-026 | El 002/2004 está derogado por el 001/2024 art. 10.1. No hay tabla de correspondencia; se cita solo el 001/2024 Título 5 Capítulo 2. |
| Acuerdo AGN 004/2013 — ADR-015 | Derogado por el Acuerdo 004/2019 art. 29; el 004/2019, por el 001/2024 art. 10.1. El fundamento vigente es la Ley 594 art. 24 y el Acuerdo 001/2024 Título 5. |

### PR 8 — `conformidad.md` sustituye al roadmap (§6)

- **`docs/es/conformidad.md`**: una fila por obligación, con la norma, el archivo y el nombre de la prueba. Sin prueba, la fila dice `no demostrado`.
- **Guardián** `shared/tests/test_conformidad_nombra_pruebas_que_existen.py`: cada prueba nombrada existe; cada archivo citado existe.
- **`roadmap.md`** queda como remisión. El texto anterior vive en `docs/es/historia/roadmap.md` y `docs/en/historia/roadmap.md`. Se retira el guardián que comparaba casillas abiertas ES/EN.
