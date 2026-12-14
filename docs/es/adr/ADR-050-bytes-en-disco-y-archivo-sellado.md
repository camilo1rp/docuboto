# ADR-050: Los bytes viven en disco; el archivo sellado vive en la nube de la entidad

**Estado**: **En implementación**. PR 1 (2026-11-28): los bytes de trabajo viven en disco, direccionados por contenido (`storage/core/blobs.py`, volumen `app-data`); el bucket `-documents` desaparece; las columnas que guardaban una clave del almacén (`minio_key*`) pasan a `*_file_id uuid`. PR 2a (2026-11-30): réplica de cada blob en un bucket versionado y verificación periódica de fixity. PR 2b-1 (2026-12-01): el sellado y el manifiesto firmado; el cierre del expediente sella el índice y sus anexos, y el AIP (BagIt/PREMIS) desaparece. PR 2b-2 (2026-12-02): cada artefacto firmado que quedaba bajo WORM (actas y actos de la transferencia, acta y lápidas de la eliminación, renovaciones LTA) pasa a un sello, y el WORM desaparece; producción apunta a la nube de la entidad. PR 2b-3 (2026-12-14): la pantalla de sellos y el reintento manual de una petición de sello agotada; `trd_series.pdfa_profile` desaparece. Ver «Implementación» al final.
**Fecha**: 2026-11-07
**Autores**: Camilo Romero
**Relacionados**: [ADR-023](ADR-023-worm-object-lock-preservacion.md) (WORM / Object Lock; **se reubica**), [ADR-027](ADR-027-sustitucion-almacen-objetos-rustfs.md) (sustitución del almacén; **deja de aplicar al almacén local**), [ADR-042](ADR-042-el-aip-se-versiona-no-se-reescribe.md) (el AIP se versiona; **se conserva la regla**), [ADR-043](ADR-043-retencion-legal-por-motivo-prestamo-identificado-y-soporte-citado.md) (retención legal; **se conserva**), [ADR-047](ADR-047-un-proceso-y-cuatro-contenedores.md)

---

## Contexto

`storage-service` son 13.405 líneas de producción y 19.495 de pruebas para mediar bytes contra un almacén S3: subida, descarga mediada, *presign*, bucket por entidad, réplica y preservación. Su cliente obligatorio es `miniopy-async` y su endpoint está **hardcodeado** (`minio_endpoint: str = "minio:9000"`): no hay respaldo en disco, así que sin el almacén no arranca.

Ese almacén es un contenedor RustFS en la misma máquina, con un volumen propio. La réplica que ADR-023 describe es un segundo bucket, y el propio código la documenta como *«local, no entre sitios»*. Con eso, la promesa de preservación depende de que sobreviva la misma máquina que guarda el original — que es exactamente el fallo que la preservación debe cubrir.

ADR-023 y ADR-027 eligieron Object Lock en modo **COMPLIANCE** porque el verbo «eliminado» de Acuerdo AGN 001/2024 art. 4.3.2.4 P1 tiene que ser auditable: borrar una versión retenida debe fallar **incluso con credenciales de raíz**. La batería de conformidad (`services/storage-service/tests/integration/test_worm_object_lock_real_s3.py`, 7/7 contra RustFS y MinIO, 0/7 contra Garage) mide precisamente eso.

Al mismo tiempo, la norma no pide que **todo** sea inmutable: pide que lo que se conserva no se pueda destruir sin el procedimiento. Un radicado en trámite se corrige, se anula, se reclasifica. La inmutabilidad es una propiedad de lo que ya está cerrado.

Y la residencia importa: la Ley 1581 de 2012 (arts. 26–27) restringe la transferencia internacional de datos personales a países con protección adecuada. Un archivo de una alcaldía colombiana en un almacén colombiano evita el problema entero.

## Decisión

### 1. Dos niveles, no uno

```mermaid
graph TD
    U["Subida"] --> H["Caliente: disco local<br/>direccionado por contenido<br/>sha256"]
    H -->|"asíncrono, tras el commit"| R["Nube: réplica versionada<br/>mutable"]
    H -->|"al cerrar / firmar índice /<br/>transferir / eliminar"| S["Nube: sellado<br/>regla de retención bloqueada"]
    R -->|"sellado en el sitio"| S
    S -.->|"verificación semanal de fixity"| V["Recalcular sha256<br/>+ asiento de auditoría"]
```

- **Nivel caliente — disco local.** Un árbol de directorios por entidad, con el contenido direccionado por su hash: `{DATA_DIR}/{slug}/{aa}/{sha256}`. PostgreSQL guarda `sha256`, tamaño, tipo de medio, nombre original y la traza de auditoría. Un archivo repetido ocupa un solo bloque (la deduplicación ya existía en `files.dedup_hit_at`; aquí sale gratis).
- **Nivel nube — réplica versionada.** Cada blob que entra se replica de forma asíncrona al almacén de objetos de la entidad (S3 compatible; Oracle Cloud en Bogotá por defecto). Es mutable y versionado: sirve para recuperar de la pérdida del disco, no para probar nada.
- **Nivel nube — sellado.** Al ocurrir un hecho que la norma considera definitivo, el artefacto se **sella**: se le fija una regla de retención que no se puede levantar antes de la fecha calculada. Los hechos que sellan son cuatro y solo cuatro:

| Hecho | Qué se sella |
|---|---|
| Cierre del expediente | El índice electrónico firmado y sus anexos |
| Firma del índice | El XML firmado y el manifiesto de fixity |
| Transferencia (primaria o secundaria) | El acta FUID congelada y el paquete de entrega |
| Ejecución de la eliminación | El acta firmada y las lápidas |

### 2. La interfaz del almacén son dos operaciones

```python
async def put(blob: bytes, *, slug: str, media_type: str) -> str: ...   # devuelve sha256
async def get(sha256: str, *, slug: str) -> bytes: ...
```

Todo lo demás —lifecycle, réplica, retención, proveedor— queda detrás. Eso permite apuntar a Oracle hoy y a cualquier S3 compatible después sin tocar el dominio, y permite probar el almacén con el sistema de archivos.

### 3. `storage-service` se convierte en un módulo

| Pieza | Destino |
|---|---|
| `storage-service` (13.405 líneas) | Un módulo de ~500 líneas: `put`, `get`, `seal`, `verify_fixity`, más el cliente S3 |
| Mediated download vía `document-service` con `X-Internal-Token` | Se retira: en un proceso, la comprobación de permiso y la lectura del blob son dos llamadas en la misma función |
| Bucket por entidad (`…-{slug}-documents`, `…-preservation`, `…-preservation-replica`) | Un prefijo por entidad en el almacén de la entidad |
| `aip_builder.py` (843), `aip_wiring_service.py` (890), `preservation_worm_service.py`, `aip_replica_service.py` | Se reducen a: sellar, verificar fixity, conservar el manifiesto |
| PDF/A con veraPDF (JVM + ghostscript en la imagen) | Se retira de la imagen. Queda como validación opcional contra un validador externo |
| `pronom.py` (tabla MIME→PUID) | Se retira. El tipo de medio declarado basta para lo que el SGDEA necesita hoy |
| `render/` con WeasyPrint | Se conserva WeasyPrint (se usa para generar documentos), se retira su envoltorio |

### 4. BagIt y PREMIS pasan a ser un manifiesto firmado

ADR-023 empaquetaba AIPs BagIt con PREMIS. Para una alcaldía, la parte que la norma mira es **qué se conserva, con qué hash, bajo qué regla y hasta cuándo**; BagIt es un envoltorio para intercambio entre repositorios, no un requisito de conservación interna.

Se conserva: un manifiesto JSON firmado por artefacto sellado, con `sha256`, tamaño, tipo, fecha, serie TRD, retención calculada, hash del índice y `pid` del asiento de auditoría. Ese manifiesto es el AIP mínimo y es verificable por un tercero con el certificado del sello.

Se difiere: empaquetado BagIt, PREMIS v3 completo y migración de formato contra obsolescencia. Si una entidad necesita exportar a otro repositorio, se genera el BagIt en ese momento desde el manifiesto.

### 5. La regla de retención es la que ya calcula la TRD

`Retention(COMPLIANCE, retain_until)` sale de `retention_math.py`, que ya existe y ya está probado contra las series. No se reimplementa: se aplica al sellar en vez de al subir.

## Alternativas consideradas

- **Todo en disco, sin nube.** Descartado. Es lo que el responsable sugirió inicialmente y no sobrevive a la pregunta de la auditoría: un disco no demuestra integridad ante un tercero, y perder la máquina pierde la entidad entera. Además, «no se puede borrar» pasaría a ser una promesa del código, no una propiedad del almacén.
- **Todo en la nube, incluidos los borradores.** Descartado: cada lectura de un radicado en trámite sería una llamada de red, y el costo de egreso se vuelve impredecible. El disco local es el conjunto de trabajo; la nube es la prueba.
- **Sellar todo al subir.** Descartado: una entidad que sella un radicado mal radicado no puede corregirlo nunca. La inmutabilidad debe empezar cuando el documento queda cerrado.
- **Guardar el objeto de Oracle en un formato propio.** Descartado: Decreto 2609/2012 art. 32 pide estándares abiertos, y el valor de la nube es que el byte sea el byte.
- **Copiar todo a la nube solo como respaldo.** Descartado: un respaldo no tiene regla de retención; cualquiera con las credenciales lo borra. La diferencia entre réplica y archivo es justamente la regla.

## Consecuencias

- **~12.900 líneas menos** y un contenedor menos.
- **La preservación mejora de verdad.** Hoy la réplica es local y se pierde con la máquina; con este ADR, el artefacto sellado está fuera de la máquina por definición.
- **Aparece una dependencia cloud con credenciales, coste y egress.** Se acota a dos operaciones para que sea sustituible.
- **El costo es bajo**: a ~16 GB al año y diez años de retención, del orden de 160 GB; el almacén de objetos es una partida menor frente al servidor.
- **Sin red, el nivel caliente sigue sirviendo; el sellado no.** Un cierre de expediente sin conexión queda encolado y se sella cuando vuelve. Hay que decidir si eso bloquea el cierre (ver preguntas abiertas).
- **Se pierde PDF/A automático.** Una alcaldía que necesite PDF/A para transferencia tendrá que convertirlo antes de radicar o esperar la validación externa. Se declara.
- **La verificación de fixity deja de ser opcional.** Un job semanal recalcula el hash de los artefactos sellados y escribe el resultado en auditoría; sin él, el sello es una promesa sin comprobación.

## Preguntas abiertas

1. **¿Bloquea el cierre de un expediente cuando la nube no responde?** Recomendación: sí para el sello (el cierre se completa, el sello queda pendiente y el estado lo dice), no para el cierre en sí. Necesita confirmación del responsable de producto porque cambia lo que ve el funcionario.
2. **Verificar las garantías reales de retención de Oracle Object Storage.** Que una regla de retención bloqueada resista a un administrador de la cuenta es la afirmación que hay que probar antes de escribirla en una declaración de conformidad, igual que se hizo con la batería WORM contra RustFS. Sin esa prueba, este ADR deja la conformidad sin evidencia.
3. **Confirmar región y residencia por defecto.** Bogotá es la razón de elegir Oracle; hay que verificar que el tipo de cuenta que se va a usar la incluye y que los datos no salen del país por defecto.

## Implementación

### PR 1 — los bytes en disco

- **`storage/core/blobs.py`.** `put`/`get` como fija §2, más `stream`, `exists`, `recolectar` y `huerfanos`. Escritura atómica (temporal en el mismo directorio, `fsync`, `os.replace`); el slug y el hash se validan antes de formar la ruta. `DATA_DIR` (por defecto `/data/blobs`), un volumen `app-data` en los dos manifiestos.
- **Filas y bloques.** Cada subida sigue creando su fila en `files` y la deduplicación por autor (AREA-08-09) no cambia; dos filas con el mismo contenido comparten un bloque en disco. Por eso un blob solo se borra cuando ninguna fila lo nombra: la purga borra la fila, confirma y recolecta después; un blob más joven que una hora no se recolecta (cierra la carrera con una subida del mismo contenido cuya fila aún no ha confirmado), y el barrido recoge lo que quede.
- **Claves → ids.** `firmado_file_id`, `firmado_personal_file_id`, `sobre_file_id` y `xml_file_id` (antes `minio_key*`, texto `{file_id}/{nombre}`) son `uuid`, y están en la lista de referencias que impide purgar un archivo citado. `storage_api.read_object`/`read_signed_*` toman `file_id`; `upload_signed_xml` lo devuelve.
- **Respaldo.** `backup.sh` saca `archivos.tar` del volumen y exige el directorio de cada entidad activa; `restore.sh` lo repone con la app parada.
- **Hallazgo de paso.** `auth/ops/registrar_restauracion.py` remapeaba versiones solo en buckets `-documents`, pero las filas de `preservacion_worm_objeto` apuntan al bucket `-preservation`: el remapeo nunca alcanzaba un objeto protegido. Ahora reconoce `-preservation` y `-preservation-replica`.

### PR 2a — réplica de blobs y verificación de fixity

- **`storage/core/cloud.py`.** La réplica: `replicate`, `check`, `delete` y `listed`. Cada blob va al bucket versionado `orpycamcp-{slug}-blobs` con el sha256 como clave y como metadato (`x-amz-meta-sha256`). Usa el almacén de `MINIO_ENDPOINT`; el PR 2b lo apunta a la nube de la entidad.
- **Bucle `blob-replica`** (`storage/jobs/blob_replica.py`, `BLOB_REPLICA_ENABLED`). Sube los sha256 distintos con `files.replicated_at IS NULL` y marca todas las filas que los nombran (`replicated_at`, `replica_version_id`). Sin backoff: la subida es idempotente.
- **La eliminación alcanza la réplica.** Cuando la recolección borra un blob del disco, `StorageService._recolectar` borra también su réplica, versión a versión: un bucket versionado conserva lo borrado como versión anterior, y una eliminación ejecutada no puede dejar el documento en la nube.
- **Bucle `fixity`** (`storage/jobs/fixity.py`, `FIXITY_CHECK_ENABLED`, un `heavy_slot`). Por entidad, cada `preservacion_plan.periodicidad_fixity_dias` (o `FIXITY_DEFAULT_PERIOD_DAYS`, 7, sin plan): rehash de cada blob en disco (`missing`/`corrupt`), comprobación de la huella y el tamaño declarados por la réplica (si falta o no coincide, la fila vuelve a la cola de réplica) y borrado de lo que está en la nube sin fila que lo nombre, con la edad mínima del disco. Deja una fila en `fixity_run` y un asiento `fixity.checked`. Informa; no repara el disco.
- **Desviaciones declaradas.** (1) La verificación de la réplica no descarga el objeto: compara la huella y el tamaño que declara el almacén; la durabilidad de los bytes es del proveedor. (2) En producción la réplica queda apagada hasta el PR 2b: hoy `MINIO_ENDPOINT` es el almacén de la misma máquina, y una copia en el mismo disco no protege de perderlo. La verificación de fixity sí corre. (3) Los artefactos bajo WORM no entran en esta verificación: el PR 2b los sustituye por el sellado.

### PR 2b-1 — el sellado y el cierre del expediente

- **Tablas `seal` y `seal_object`** (`tenant/330_seal.sql`). Un sello por hecho y dueño (`event`, `owner_type`, `owner_id`), `pending` o `sealed`, con la retención que fija la TRD (o `deferred_reason` y hold si el fondo acumulado espera valoración). Nunca se borran (triggers). Un `file_id` en `seal_object` impide la purga de huérfanos, y un sello del expediente pendiente, con retención vigente o con hold bloquea su disposición.
- **Bucket `orpycamcp-{slug}-sealed`** con Object Lock, clave = sha256 (`cloud.seal_blob`). El mismo documento sellado por dos hechos es un solo objeto: la retención solo se extiende. Retención y hold se releen antes de dar el objeto por sellado.
- **Dos pasos.** `storage_api.seal` solo registra el sello `pending`; el bucle `seal-pending` (con `PRESERVATION_ENABLED`) sella cada objeto, arma el manifiesto, lo firma y lo sella, con backoff que nunca se rinde. Así el cierre no espera a la nube ni falla por ella (pregunta abierta 1, resuelta: el cierre se consuma y el sello queda pendiente a la vista).
- **El manifiesto es XML, no JSON** (desviación declarada de §4). Lo firma el sello institucional (`objeto_tipo='seal_manifest'`, XAdES), el mismo del índice: reutiliza su asiento y su renovación LTA. Un JSON firmado habría necesitado una clave que no es el sello legal de la entidad. Enumera rol, `file_id`, nombre, tipo, tamaño y huella de cada objeto, la retención y los metadatos del dueño (código del expediente, serie TRD, fecha de cierre, versión del índice).
- **Cierre del expediente.** `IndexService.sellar_expediente` pide el sello `expediente_closed` con el índice firmado y los anexos de los radicados vigentes; `run_once_seal_request` reintenta lo que el cierre no pudo pedir (sin TRD, document caído). Las columnas WORM de `expediente_indice` pasan a `seal_requested_at`, `seal_id` y `seal_request_*`. El cierre y la firma del índice son el mismo hecho en el código: un sello, no dos.
- **Retención después de sellar.** Fijar o levantar un hold lleva el hold a los sellos del expediente (`sync_legal_hold`; no suelta un blob que otro sello con hold contiene); el bucle repara cualquier diferencia con el registro de holds. La valoración de un fondo acumulado fija la fecha de sus sellos diferidos. `run_once_seal_renovacion` extiende los sellos de series de conservación total en ventana rodante.
- **Fixity** comprueba además cada objeto sellado (huella, tamaño, retención o hold); uno que falte devuelve su sello a `pending`.
- **Fuera:** el AIP entero (`aip_builder`, `aip_service`, `aip_replica_service`, `aip_wiring_service`, tablas `aip`, `expediente_aip`, `expediente_aip_version`, el reempaquetado, `bagit`), las rutas `/expedientes/{id}/aip` (sustituida por `GET /expedientes/{id}/seals`) y `/aip/reintentar`, y el almacén secundario de la réplica del AIP (`MINIO_SECONDARY_*`, `PRESERVATION_REPLICA_ENABLED`). El paquete de entrega de la transferencia exige ahora el sello del cierre (`409 expediente_sin_sello`) y lo referencia por su manifiesto.
- **Pendiente** (resuelto en el PR 2b-3). Un sello cuya petición se agotó no tenía reintento manual (el del AIP, AREA-07-14, se fue con él); `trd_series.pdfa_profile` no tenía lector.

### PR 2b-2 — todo lo firmado se sella; el WORM desaparece

- **Un sello por artefacto firmado**, todos con `expediente_id` cuando lo hay (el hold y la renovación los alcanzan sin leer tablas de archive):

  | Artefacto | `event` | Dueño | Objetos | Retención |
  |---|---|---|---|---|
  | Acta de transferencia | `transfer_received` | `transferencia/{id}` | `acta` | total TRD desde la firma del acta (base de instrumento) |
  | Firma personal del acta | `transfer_signature` | `transferencia/{id}:{rol}` | `signature` | ídem, desde la firma |
  | Constancia de firma inobtenible / revocación | `transfer_exception` | `acto/{id}` o `acto/revocacion:{id}` | `acta`, `signature`, `envelope` | ídem, anclada al último acto de la cadena del rol; pedir uno extiende los anteriores (`renew_seal`) |
  | Acta de eliminación firmada | `elimination_act_signed` | `lote/{id}` | `acta` | 100 años, sin expediente |
  | Lápidas del lote ejecutado | `elimination_executed` | `lote/{id}` | `tombstones` | 100 años, sin expediente |
  | Renovación LTA de una firma | `signature_renewed` | `firma/{firma_id}:{ordinal}` | el XML renovado | hereda la mayor retención y el expediente de los sellos del XML anterior |

- **Petición best-effort y barridas.** Cada artefacto pide su sello post-commit; `run_once_transfer_seal_request` y `run_once_elimination_seal_request` repiten lo pendiente con el mismo backoff y agotamiento que el sellado XAdES (`seal_request_*` en `transferencia_acta_firma`, la nueva `transferencia_seal_request`, `eliminacion_acta_firma` y `eliminacion_lotes.tombstones_*`). Un fallo transitorio del almacén cuenta como intento (`storage_error`).
- **Eliminación.** Ejecutar un lote exige el sello del acta `sealed` (`409 acta_sin_sello`). Tras ejecutar, las lápidas se publican como XML canónico (`urn:orpycamcp:eliminacion-lapidas:v1`, sin marca de tiempo de generación: determinista) y se sellan.
- **Cadena de revocación.** El trigger exige ahora que el sello de la revocación anterior se haya **pedido** (`ck_firma_excepcion_revocacion_sin_sello`): archive no lee las tablas de storage, y el sello pedido ya no se pierde.
- **Renovación.** `run_once_seal_renovacion` renueva todo sello con expediente de una serie de conservación total (cierre, acta y firmas de su transferencia, renovaciones LTA); los de un lote de eliminación no se listan. La renovación LTA queda en `pendiente_sello` mientras storage no acepta el sello y pasa a `vigente` al aceptarlo (o directamente si el XML anterior no estaba sellado).
- **Hold.** Fijar y levantar toman un advisory lock exclusivo por expediente (`storage/core/hold_lock.py`); los escritores de sellos, uno compartido. La purga de huérfanos y la disposición consultan solo sellos y el registro de holds.
- **Métrica.** `orpycamcp_worm_exhausted_artifacts{artifact,phase}` (señal `worm`) pasa a `orpycamcp_seal_request_exhausted{artifact}` (señal `seal`), sin la etiqueta `phase`.
- **Fuera:** `PreservationWormService`, su repositorio y `preservacion_tipos`, la tabla `preservacion_worm_objeto`, las tablas `*_worm` de la transferencia, las fases de reconciliación y renovación WORM, `protect_*`/`renew_artifact`/`renew_retention`, las rutas `/indices/pendientes-renovacion` y `.../worm/reintentar`, `PRESERVATION_BUCKET_SUFFIX` y el bucket `-preservation`. En la interfaz, la pestaña «Renovación WORM» y el reintento manual.
- **Producción.** El RustFS local sale de `docker-compose.prod.yml`: `MINIO_ENDPOINT`/`MINIO_ACCESS_KEY`/`MINIO_SECRET_KEY`/`MINIO_USE_SSL` son obligatorios y apuntan a la nube de la entidad, y `BLOB_REPLICA_ENABLED` es `true`. La política IAM cubre `-blobs` y `-sealed` y niega `BypassGovernanceRetention` sobre `-sealed`; respaldo y restauración usan el mismo endpoint, y la restauración remapea `seal_object.version_id`. La batería real pasa a `test_seal_object_lock_real_s3.py` (trabajo `storage-seal-real`).
- **Pendiente.** Puede que el proveedor exija crear los buckets `-sealed` con Object Lock desde su consola. (El reintento manual de una petición agotada llegó con el PR 2b-3.)

### PR 2b-3 — la pantalla de sellos

- **Dos colas a la vista.** Un sello puede quedarse parado en dos sitios: la **petición** (archive no logró registrarlo: TRD sin retención, document caído, sello rechazado; con el tope de intentos queda `agotada` y ninguna barrida la vuelve a tomar) y el **sellado** (registrado, `pending` hasta que `seal-pending` lo pone bajo Object Lock; nunca se rinde, pero su backoff llega a un día). `/admin/preservacion` gana la pestaña «Archivo sellado» con las dos.
- **`/api/v1/seals`** (archive, `USUA_PERM_ADMIN` nivel 3, el gate de los sellos de archivo de C-6): `GET /seals?status=pending|sealed|all` (cabeceras de `seal` con cuántos objetos ya están bajo retención, vía `storage_api.list_seals`), `GET /seals/summary`, `GET /seals/requests[?exhausted=true]` (la unión de las cinco tablas de seguimiento: `expediente_indice`, `transferencia_acta_firma`, `transferencia_seal_request`, `eliminacion_acta_firma`, `eliminacion_lotes.tombstones_*`), `POST /seals/requests/retry` y `POST /seals/{id}/retry`. archive media porque es quien sabe el nivel de cada expediente: las filas no se ocultan, se recorta lo que nombra un expediente reservado (`reserved=true`), igual que los sellos de archivo. Cada lectura deja `archive.seals_admin_viewed`.
- **Reintento de una petición** (`archive.seal_request_retried`): la devuelve al principio del backoff (intentos a cero, no agotada) y la repite en el acto con el MISMO método del acto y la barrida (`origen="manual"`). Si vuelve a fallar queda con backoff y la barrida la sigue. La clave es la de la fila de seguimiento (`request_id`; para el cierre, el id del índice), no el expediente, así que se reintenta sin nombrarlo.
- **Reintento de un sello** (`seal.retry_requested`): solo adelanta `next_attempt_at` a ahora. No sella en la petición: el bucle es el único que firma el manifiesto, y dos manos sobre el mismo sello firmarían dos.
- **Expediente.** La pestaña Preservación enseña sus sellos (`GET /expedientes/{id}/seals`): hecho, estado, retención, hold, huella del manifiesto y objetos.
- **Fuera:** `trd_series.pdfa_profile` y su excepción de «editable en cualquier estado» en TRD y TVD (la leía el AIP).
- **Pendiente.** Una renovación LTA (`signature_renewed`) no pasa por estas colas: su eslabón queda `pendiente_sello` y se reintenta sin tope; se ve en «Sellos de archivo».
