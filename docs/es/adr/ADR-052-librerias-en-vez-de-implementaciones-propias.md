# ADR-052: Lo estándar se implementa con una librería, no a mano

**Estado**: Aceptado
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

- **~12.000 líneas menos** de código propio, y cada pieza sustituida queda con el mantenimiento de otro.
- **Aparecen dependencias nuevas** (`pyotp`, `rfc3161ng`, `imap-tools`, `filetype`, `argon2-cffi`, `prometheus_client`). Todas son pequeñas y con licencia compatible; ninguna arrastra un servicio.
- **Cada sustitución mueve pruebas.** Las pruebas existentes se escribieron contra el comportamiento propio; algunas codifican decisiones legítimas (el consumo del paso de tiempo, el mensaje de error en español) y hay que conservarlas al cambiar de librería.
- **El orden importa**: hacer la sustitución antes de la fusión multiplicaría el conflicto. Va al final, por piezas, después de que la topología esté quieta.
- **Riesgo declarado**: cambiar `tsa.py` u `ocsp.py` toca la cadena de firma, que es lo que un tercero verifica. Cada cambio de esa zona exige pasar la batería contra DSS antes de mezclar.

## Plan de implementación

Censo al empezar (2026-12-15), contra la tabla del contexto: las migraciones ya tienen **un** runner (`services/docuboto/migrations/runner.py`, ADR-053) y el enrutado, el límite de tasa y la caché del gateway se fueron con él (ADR-047). `bagit` ya no está declarado. `argon2-cffi` sí se usa (`auth/core/passwords.py`, ADR-048). `pypdf` no tiene ninguna importación de producción: lo usa una sola prueba (`tests/storage/test_render_documento.py`) para leer el texto del PDF renderizado. Siguen escritos a mano TOTP (`auth/core/totp.py`), TSA (`signature/core/tsa.py`), OCSP (`signature/core/ocsp.py`), IMAP (`document/clients/imap_adaptador.py`), las métricas (`shared/orpycamcp_common/metricas.py` y `docuboto/routers/metrics.py`), el dead-letter (`shared/orpycamcp_common/deadletter.py` y `docuboto/core/dead_letter.py`) y las tablas de bytes mágicos. `services/docuboto/requirements.txt` declara 23 dependencias con `>=`, y su `requirements.lock` se compiló contra un archivo de restricciones temporal que no está en el árbol, así que no se puede regenerar igual.

Un PR por pieza, de menor a mayor riesgo. Cada uno conserva las pruebas que codifican decisiones (mensajes de error en español, consumo del paso de tiempo, la regla de no etiquetar métricas por entidad ni usuario) y entra con la dependencia nueva ya fijada.

1. **Guardián y fijaciones exactas (§4).** Una prueba de arquitectura falla si un `requirements*.txt` declara algo sin `==`, si una dependencia de producción no se importa en producción o una de pruebas no se importa en las pruebas, si el `.txt` y el `.lock` discrepan, o si el `.lock` cita un archivo fuera del árbol. `requirements.txt` pasa a `==`, y `requirements.lock` es el archivo de restricciones de la imagen: con él se instala también `shared/` (en la imagen y en `test-unit-shared`). La imagen de guiones y la plantilla de servicio fijan exacto, en las versiones del lock. `pypdf` pasa al bloque de pruebas. No hay dependencias de producción sin uso que retirar.
2. **`filetype`** para el tipo por bytes mágicos de la ventanilla pública (`document/core/anexos_publicos.py`). Se conserva que el tipo se decide por el contenido y nunca por el `mime_type` declarado; el MIME que se guarda es el del reconocedor que coincide.
   - Se llama a `filetype.match()` solo con los reconocedores de PDF, JPEG, PNG y TIFF, no a `filetype.guess()`: en la lista completa, `Apng` va antes que `Png`, y un PNG animado dejaría de admitirse.
   - Diferencias con la tabla anterior, aceptadas: el PDF se reconoce por `%PDF` (antes `%PDF-`) y admite un BOM UTF-8 delante; el PNG, por sus 4 primeros bytes (antes 8); el TIFF exige al menos 10 bytes y deja fuera el CR2 de Canon, que no es un formato de digitalización.
   - **Excepción por la regla del §1** (el comportamiento debe ser distinto del estándar): `looks_like_pdf()` de `storage/services/pdfa_ingest_service.py` se queda a mano. Busca `%PDF-` en el primer KiB, como admite ISO 32000 (anexo H), y no solo al principio (AREA-08-02). `filetype` solo mira el principio, así que con él un PDF con prefijo volvería a saltarse la validación PDF/A.
3. **`prometheus_client`** para el exportador (`shared/orpycamcp_common/metricas.py`, `docuboto/routers/metrics.py`). Se conserva la regla de no etiquetar por entidad ni por usuario, con su guardián (`shared/tests/test_metricas_frontera.py`).
4. **`pyotp`** para el RFC 6238 de `auth/core/totp.py`. Se conservan el cifrado del secreto en reposo (`orpycamcp_common.kek`) y el consumo del paso de tiempo (un código no vale dos veces).
5. **`imap-tools`** para la lectura IMAP de `document/clients/imap_adaptador.py`. Se conservan el tiempo de espera del socket y la marca de fecha del servidor. El envío sigue con `aiosmtplib`.
6. **Una sola función de conservación** en el paquete compartido. `archive/services/retention_math.py` ya reúne el lado de archivo (ADR-050); falta verificar y absorber las copias que queden, empezando por la validación de `retain_until` de storage.
7. **Dead-letter sobre las tablas de ADR-049.** Se reduce a uno el par `shared/orpycamcp_common/deadletter.py` y `docuboto/core/dead_letter.py`. El sobre y su firma se conservan.
8. **`bagit`**, solo si el camino de exportación del AIP lo necesita (ADR-023 lo difiere). Si no, este PR no existe.
9. **TSA con `rfc3161ng`** (`signature/core/tsa.py`), en un PR propio.
10. **OCSP con `certvalidator`** (`signature/core/ocsp.py`), en un PR propio.

Los PR 9 y 10 tocan la cadena de firma, que es lo que verifica un tercero. Ninguno se fusiona sin pasar antes la batería contra **EU DSS**: `tests/signature/test_dss_smoke.py` con `DSS_URL` apuntando a un DSS 6.x en marcha, con el sello y el OCSP del perfil LT/LTA incluidos (ADR-034). Esa batería no corre en CI.

Fuera de esta tanda (§3): la capa de perfil XAdES. Alembic sigue descartado.
