# ADR-052: Lo estándar se implementa con una librería, no a mano

**Estado**: **Implementado** (2026-12-17). Cinco PR (#48–#52) y un sondeo. Dos piezas pasan a librería: el tipo por bytes de la ventanilla (`filetype`) y el núcleo TOTP (`pyotp`). Dos se reducen a uno: la suma de años de conservación (`orpycamcp_common.retencion`) y el dead-letter (`orpycamcp_common.deadletter`). Un guardián exige fijaciones exactas y que toda dependencia se use. Tras evaluarlas por la regla del §1 se quedan propias las métricas, BagIt, TSA, OCSP e IMAP; ver «Plan de implementación». El sondeo de IMAP encontró tres defectos del adaptador, que arregla el PR del adaptador IMAP (#53).
**Fecha**: 2026-11-07
**Autores**: Camilo Romero
**Relacionados**: [ADR-003](ADR-003-asyncpg-sin-orm.md) (sin ORM; **se conserva**), [ADR-010](ADR-010-libreria-compartida.md), [ADR-012](ADR-012-migraciones-por-tenant.md) (runner propio; **se revisa**), [ADR-021](ADR-021-reclamacion-deadletter-eventos.md) (dead-letter; **se reimplementa**), [ADR-023](ADR-023-worm-object-lock-preservacion.md) (BagIt/PREMIS; **se difiere**), [ADR-047](ADR-047-un-proceso-y-cuatro-contenedores.md), [ADR-049](ADR-049-eventos-en-postgresql-sin-redis.md)

---

## Contexto

El censo identifica **~19.400 líneas** de implementación propia para problemas estándar, más ~10.700 de duplicación estructural. Varias de esas piezas se escribieron a mano a sabiendas; el código lo dice en su docstring. Otras son accidentales: la dependencia correcta ya está declarada y se usa solo en una prueba.

| Pieza propia | Líneas | Situación |
|---|---:|---|
| Capa de perfil XAdES (LT/LTA, `ArchiveTimeStamp`, `CertificateValues`) | 2.265 | `signxml` ya hace XMLDSig; el perfil encima es propio |
| Dead-letter (módulo compartido + 3 servicios) | 2.510 | Redis Streams ya daba PEL; con ADR-049 hay que rehacerlo igual |
| Migraciones: libro, cerrojo y 10 copias de `runner.py` | 2.505 | 8 copias son exactamente 186 líneas que difieren en una constante |
| Empaquetado AIP/BagIt escrito a mano | 1.733 | `bagit` **ya está declarado** y se importa solo en una prueba |
| Ingesta IMAP | 1.135 | `imap-tools` / `aioimaplib` |
| TOTP (RFC 6238) | 1.055 | `pyotp` son ~10 líneas de uso |
| Token de sello de tiempo RFC 3161 | 961 | `rfc3161ng` |
| Bus de eventos (sobre, grupos, reclamo, trim) | 769 | Con ADR-049 se reduce a sobre + firma |
| Validación PDF/A | 699 | `veraPDF` ya es una librería; lo propio es el envoltorio y la JVM en la imagen |
| Construcción de respuesta OCSP | 587 | `certvalidator`, que ya llega como dependencia transitiva |
| Enrutado y recorrido de rutas del gateway | 554 | Se va con el gateway (ADR-047) |
| Exportador de Prometheus | 404 | `prometheus_client` |
| Límite de tasa | 267 | Se va con el gateway; queda `limit_req` en `edge` |
| Detección de tipo por bytes mágicos (2 tablas) | ~338 | `filetype` |
| Política de conservación triplicada | 311 | Una función |
| ALTCHA | 305 | El widget JS ya es dependencia; el servidor propio se conserva (no hay paquete Python) |

## Decisión

### 1. Regla

Una implementación propia se justifica cuando **no hay librería mantenida**, cuando la librería **impone una dependencia o un servicio** que el cliente no puede operar, o cuando el comportamiento debe ser **demostrablemente distinto** del estándar. En cualquier otro caso se usa la librería, aunque la propia sean 30 líneas menos.

Se conserva a mano lo que ya está justificado en el árbol y este ADR no cambia:

- **SQL a mano con `asyncpg`** (ADR-003). Un ORM cambiaría el modelo de consultas del dominio de archivo, que es donde están las consultas difíciles.
- **Auditoría encadenada por hash** (`shared/audit.py`, 502 líneas). No hay reemplazo directo; `immudb`/`trillian` son servicios.
- **ALTCHA**, porque no existe paquete Python del servidor y el protocolo está fijado a la v1 por el widget.

### 2. Sustituciones, por prioridad

| Pieza | Se sustituye por | Cuándo |
|---|---|---|
| Dead-letter y bus | Implementación propia sobre las tablas de ADR-049 (sobre y firma se conservan) | Fase 4 |
| Migraciones | Se colapsa a **un** runner sobre el libro existente. **Sin Alembic**: ver alternativas | Fase 1 |
| BagIt | `bagit` (ya declarado), solo en el camino de exportación | Fase 8, si se necesita |
| IMAP | `imap-tools` para lectura y `aiosmtplib` (ya presente) para envío | Fase 7 |
| TOTP | `pyotp`, conservando el cifrado del secreto y el consumo de paso de tiempo | Fase 7 |
| TSA RFC 3161 | `rfc3161ng` sobre `asn1crypto` (ya presente) | Fase 7 |
| OCSP | `certvalidator` (ya transitiva de `signxml`) | Fase 1, con la firma |
| Prometheus | `prometheus_client`, conservando la regla de no etiquetar entidad ni usuario | Fase 7 |
| Tipo por bytes | `filetype` | Fase 7 |
| Política de conservación | Una función en el paquete compartido | Fase 3 |
| PDF/A | Validador externo opcional; fuera de la imagen | Fase 5 |
| Enrutado, límite de tasa, caché de validación | Se van con el gateway | Fase 3 |

### 3. La capa XAdES no se sustituye en esta tanda

Es la sustitución más valiosa (2.265 líneas) y la más peligrosa: hoy el perfil LT/LTA está verificado contra **EU DSS**, y reemplazarlo por otra implementación exige repetir esa verificación. Se hace como trabajo propio, con la batería de DSS como puerta, y no se mezcla con el adelgazamiento.

Lo que sí se hace en la fase de firma (ADR-054) es arreglar los defectos de verificación, que son bugs y no decisiones de diseño.

### 4. Guardián

Se añade una prueba de arquitectura que falla si aparece una dependencia declarada y no importada en producción (hoy `pypdf` tiene 0 importaciones y `bagit` solo una de prueba), y si un `requirements.txt` vuelve a declarar `>=` sin fijar. El árbol pasa a tener fijaciones exactas con un archivo de restricciones por imagen.

## Alternativas consideradas

- **Alembic para las migraciones.** Descartado, y conviene dejarlo escrito porque es la respuesta obvia. El proyecto ejecuta migraciones **por esquema de entidad** antes de servir, con un cerrojo global y un libro compartido, y tiene pruebas de arquitectura que leen los archivos SQL. Alembic asume un `search_path` fijo y un `alembic_version` por base; adaptarlo a 266 archivos aplicados en N esquemas es más código que el runner actual, y el guardián del proyecto (`shared/tests/test_la_documentacion_dice_lo_que_hay.py`) ya prohíbe recetar Alembic en la documentación. Se colapsa el runner propio a uno solo.
- **Reescribir la firma con `pyhanko`.** Descartado: `pyhanko` firma PAdES (PDF), no XAdES (XML). El perfil XML exige una implementación XAdES y la que hay ya está verificada contra DSS.
- **Migrar el bus a `arq`/`dramatiq`/`taskiq`.** Descartado tras ADR-049: esas librerías traen su propio broker (Redis), que es justo lo que se retira. La cola en PostgreSQL ya existe y funciona.
- **`passlib` para contraseñas.** Descartado: sin mantenimiento desde 2020; se usa `argon2-cffi` (ADR-048).

## Consecuencias

- **Unos cientos de líneas menos** de código propio, no ~12.000: la mayor parte de lo censado ya se fue con ADR-047, ADR-049 y ADR-053, y lo que queda de la firma y las métricas se conserva por la regla del §1 (ver «Plan de implementación»). Cada pieza sustituida queda con el mantenimiento de otro.
- **Aparecen dos dependencias nuevas**, `filetype` y `pyotp` (`argon2-cffi` ya llegó con ADR-048; `imap-tools` se descartó tras el sondeo). Las dos son pequeñas, sin dependencias propias y con licencia compatible; ninguna arrastra un servicio.
- **Cada sustitución mueve pruebas.** Las pruebas existentes se escribieron contra el comportamiento propio; algunas codifican decisiones legítimas (el consumo del paso de tiempo, el mensaje de error en español) y hay que conservarlas al cambiar de librería.
- **El orden importa**: hacer la sustitución antes de la fusión multiplicaría el conflicto. Va al final, por piezas, después de que la topología esté quieta.
- **Riesgo declarado**: cambiar `tsa.py` u `ocsp.py` toca la cadena de firma, que es lo que un tercero verifica. Cada cambio de esa zona exige pasar la batería contra DSS antes de mezclar. Tras la evaluación de 2026-12-16 ninguno de los dos se cambia en esta tanda.

## Plan de implementación

Censo al empezar (2026-12-15), contra la tabla del contexto: las migraciones ya tienen **un** runner (`services/docuboto/migrations/runner.py`, ADR-053) y el enrutado, el límite de tasa y la caché del gateway se fueron con él (ADR-047). `bagit` ya no está declarado. `argon2-cffi` sí se usa (`auth/core/passwords.py`, ADR-048). `pypdf` no tiene ninguna importación de producción: lo usa una sola prueba (`tests/storage/test_render_documento.py`) para leer el texto del PDF renderizado. Siguen escritos a mano TOTP (`auth/core/totp.py`), TSA (`signature/core/tsa.py`), OCSP (`signature/core/ocsp.py`), IMAP (`document/clients/imap_adaptador.py`), las métricas (`shared/orpycamcp_common/metricas.py` y `docuboto/routers/metrics.py`), el dead-letter (`shared/orpycamcp_common/deadletter.py` y `docuboto/core/dead_letter.py`) y las tablas de bytes mágicos. `services/docuboto/requirements.txt` declara 23 dependencias con `>=`, y su `requirements.lock` se compiló contra un archivo de restricciones temporal que no está en el árbol, así que no se puede regenerar igual.

Un PR por pieza, de menor a mayor riesgo. Cada uno conserva las pruebas que codifican decisiones (mensajes de error en español, consumo del paso de tiempo, la regla de no etiquetar métricas por entidad ni usuario) y entra con la dependencia nueva ya fijada.

1. **Guardián y fijaciones exactas (§4)** — hecho (#48). Una prueba de arquitectura falla si un `requirements*.txt` declara algo sin `==`, si una dependencia de producción no se importa en producción o una de pruebas no se importa en las pruebas, si el `.txt` y el `.lock` discrepan, o si el `.lock` cita un archivo fuera del árbol. `requirements.txt` pasa a `==`, y `requirements.lock` es el archivo de restricciones de la imagen: con él se instala también `shared/` (en la imagen y en `test-unit-shared`). La imagen de guiones y la plantilla de servicio fijan exacto, en las versiones del lock. `pypdf` pasa al bloque de pruebas. No hay dependencias de producción sin uso que retirar.
2. **`filetype`** — hecho (#49) — para el tipo por bytes mágicos de la ventanilla pública (`document/core/anexos_publicos.py`). Se conserva que el tipo se decide por el contenido y nunca por el `mime_type` declarado; el MIME que se guarda es el del reconocedor que coincide.
   - Se llama a `filetype.match()` solo con los reconocedores de PDF, JPEG, PNG y TIFF, no a `filetype.guess()`: en la lista completa, `Apng` va antes que `Png`, y un PNG animado dejaría de admitirse.
   - Diferencias con la tabla anterior, aceptadas: el PDF se reconoce por `%PDF` (antes `%PDF-`) y admite un BOM UTF-8 delante; el PNG, por sus 4 primeros bytes (antes 8); el TIFF exige al menos 10 bytes y deja fuera el CR2 de Canon, que no es un formato de digitalización.
   - **Excepción por la regla del §1** (el comportamiento debe ser distinto del estándar): `looks_like_pdf()` de `storage/services/pdfa_ingest_service.py` se queda a mano. Busca `%PDF-` en el primer KiB, como admite ISO 32000 (anexo H), y no solo al principio (AREA-08-02). `filetype` solo mira el principio, así que con él un PDF con prefijo volvería a saltarse la validación PDF/A.
3. ~~`prometheus_client`~~: descartado, ver abajo.
4. **`pyotp`** — hecho (#50) — para el núcleo RFC 6238 de `auth/core/totp.py`: el código HOTP y el paso de tiempo de `classify_totp_attempt`. Se conservan HMAC-SHA1, 6 dígitos, 30 s y secreto de 20 bytes; el cifrado del secreto en reposo con AES-GCM y su AAD; el consumo del paso de tiempo (un código no vale dos veces), que se calcula con el `timecode` de `pyotp` y no con `verify()`, cuya ventana oculta el paso; y la semántica de `classify_totp_attempt`. Los `otpauth://` salen idénticos byte a byte, así que `build_otpauth_uri` y `base32_encode` se quedan a mano: `provisioning_uri` de `pyotp` omite `algorithm`, `digits` y `period` cuando valen lo de siempre, deja el `:` de la etiqueta sin codificar y escribe los espacios del query como `%20`. `current_timestep` se queda como ayuda sin secreto, con una prueba que la iguala al `timecode` de `pyotp`.
5. **Una sola función de conservación** — hecho (#51) — en el paquete compartido: `orpycamcp_common.retencion`. `archive/services/retention_math.py` ya reunía el lado de archivo (ADR-050); lo que seguía repetido era la suma de años de calendario (el 29 de febrero pasa al 28), escrita cinco veces y sin diferencias entre las copias: `base_retencion` y `_add_years` en archivo, `validate_retain_until` y las dos `resolve_retain_until` de `storage/schemas/preservacion.py`. Todas llaman ahora a `sumar_anios`. El techo de 100 años, que estaba escrito en `total_trd_years`, en los dos `retencion_anios` y como valor por omisión de `PRESERVATION_MAX_RETENTION_YEARS`, y el piso de 1 año pasan a dos constantes del mismo módulo. Un guardián (`shared/tests/test_una_sola_aritmetica_de_retencion.py`) falla si la suma reaparece fuera de allí.
   - **Se queda como está, y se anota**: archivo acota el total de la TRD a la constante y no al techo configurable de storage. Si una entidad baja `PRESERVATION_MAX_RETENTION_YEARS`, archivo sigue enviando totales que storage rechazará (`InvalidRetentionError`). Leer la configuración desde archivo cambiaría el comportamiento, así que no entra en este PR.
6. **Dead-letter sobre las tablas de ADR-049** — hecho (#52). Se reduce a uno el par `shared/orpycamcp_common/deadletter.py` y `docuboto/core/dead_letter.py`. El sobre y su firma se conservan. Los dos módulos no se contradecían: eran dos capas, y el repositorio de `docuboto/core` solo envolvía las lecturas con gate del compartido. Queda uno, `orpycamcp_common/deadletter.py`, porque todo lo que el repositorio usa (`audit`, `database`, `tenant`) ya estaba en `shared/` y las métricas, `/health` y las pruebas compartidas ya lo importaban. Las lecturas con gate (`list_visible`, `get_visible`) pasan a ser métodos del repositorio, que era su único llamante. Son 54 líneas menos (589 → 535); ningún estado, código de error, mensaje ni respuesta de la consola cambia.
7. ~~`imap-tools`~~: descartado tras el sondeo (2026-12-16), ver abajo. El envío sigue con `aiosmtplib`.

**Descartadas tras evaluar librería contra código propio (2026-12-16), por la regla del §1.** En cada caso la librería no sustituye la parte que importa, o lo que trae es peor que lo que hay:

- **`prometheus_client` (antes PR 3).** Solo sustituiría el pintado del texto de `shared/orpycamcp_common/metricas.py` (`render`, unas 27 líneas). El resto es política propia: el registro cerrado de familias, «no verificado no es 0», los *gauges* leídos de la base con caché y la comprobación del proxy. La versión 0.27 no tiene dependencias, así que el motivo no es su peso.
- **`bagit` (antes PR 8).** No queda BagIt escrito a mano: `storage/services/seal_manifest.py` es el manifiesto XML firmado del sello (ADR-050 §4), no una bolsa BagIt. Si un día se exporta a otro repositorio, la bolsa se genera entonces.
- **`rfc3161ng` (antes PR 9).** `signature/core/tsa.py` sobre todo **emite** sellos (la TSA en proceso) y los verifica con `asn1crypto`; `rfc3161ng` es solo un cliente y sustituiría, como mucho, `_request_remote_timestamp` (unas 92 líneas de código). Su última versión es la 2.1.3, de 2020-10, y trae `pyasn1`, `pyasn1-modules`, `requests` y `python-dateutil` junto al `asn1crypto` que ya usamos. Una librería sin mantenimiento en la cadena de firma es peor que el código propio.
- **`certvalidator` (antes PR 10).** `signature/core/ocsp.py` **construye** las respuestas OCSP (somos el respondedor del OCSP grapado) y las verifica con `cryptography.x509.ocsp`, que ya es una librería; `certvalidator` solo valida cadenas. Su última versión es de 2016-07, y no está en `requirements.lock`: la tabla del §2 la daba por transitiva de `signxml`, y no lo es. Su bifurcación mantenida, `pyhanko-certvalidator`, trae `aiohttp`, `oscrypto`, `uritools` y `certifi`.

- **`imap-tools` (antes PR 7), tras un sondeo** con `imap-tools` 1.17.2 contra un Dovecot 2.4.5 real (con XOAUTH2 validado por introspección) y leyendo su código. Conserva siete de los ocho puntos pedidos: operaciones solo por UID, MOVE por UID con el mismo respaldo, XOAUTH2 con la misma cadena que `cadena_xoauth2`, contraseña, el tiempo de espera del socket, EXAMINE y `BODY.PEEK`, y el listado de carpetas con UTF-7 modificado. UIDVALIDITY no lo expone `folder.set()`: habría que seguir leyéndolo de la respuesta del SELECT con `client.response()`, como hoy, o pagar una ida y vuelta más con `STATUS`. **Lo que no puede es lo que importa**: `fetch()` pide siempre `(BODY.PEEK[] UID FLAGS RFC822.SIZE)`, sin INTERNALDATE, y `MailMessage` no guarda los bytes originales, sino un `email.message.Message` que al volver a serializarse no coincide con lo recibido. La fecha de recibo (INTERNALDATE, que fija el inicio de los plazos) y el mensaje en el formato en que se recibió (Ley 527/1999 art. 12) solo saldrían por `client.uid("FETCH", …)`, es decir, por el `imaplib` de siempre. El ahorro sería de unas 25–30 de las 430 líneas de `imap_adaptador.py` (201 de código), en el listado, la rama de mover y la búsqueda de UID; `traer`, la conexión y UIDVALIDITY se quedarían igual. El sondeo destapó tres defectos del adaptador propio (mover purgaba con un EXPUNGE a secas y nunca usaba MOVE, LIST solo entendía nombres citados, y los nombres no ASCII no se codificaban); los arregla el PR del adaptador IMAP (#53), con pruebas contra un Dovecot real.

Sin TSA ni OCSP en esta tanda, la batería de EU DSS deja de ser puerta de ADR-052. Sigue siéndolo para cualquier cambio de la cadena de firma (§3, ADR-034).

Fuera de esta tanda (§3): la capa de perfil XAdES. Alembic sigue descartado.

### Seguimientos abiertos

Lo que se encontró por el camino y no entra en este ADR:

- **El techo de conservación de archivo es fijo y el de storage, configurable.** Archivo acota el total de la TRD a `MAX_ANIOS_RETENCION` (100), y storage rechaza lo que pase de `PRESERVATION_MAX_RETENTION_YEARS`. Si una entidad baja ese valor, archivo seguirá enviando totales que storage rechaza con `InvalidRetentionError` (ver el punto 5).
- **Los 42 errores de `ruff` en `shared/`.** Estaban antes de este ADR, y el lint de CI no los ve: `scripts/lint.sh` solo revisa `services/docuboto`.
- **El drenaje de callbacks postales diferidos y su tabla.** `barrido.drenar_callbacks_diferidos` y `postal_callback_diferido` solo aplican lo que quedara en cola antes de ADR-047. Se pueden retirar, con una migración, una vez confirmado que la cola está vacía.
