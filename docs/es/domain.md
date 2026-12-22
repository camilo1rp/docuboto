# Dominio Documental

Esta sección documenta las entidades, reglas de negocio y flujos del SGD Orfeo que OrpycaMCP reimplementa. Es la referencia obligatoria antes de implementar cualquier funcionalidad.

> Las reglas aquí descritas provienen del análisis del código fuente del Orfeo original (múltiples instalaciones: ICETEX, Bogotá Limpia, Argoik, Veeduría, FondeCund). Usar el agente `orfeo-domain-analyst` para profundizar en cualquier comportamiento antes de codificarlo.

---

## Marco normativo

OrpycaMCP implementa la gestión documental según las normas colombianas del AGN (Archivo General de la Nación):

| Norma | Qué regula |
|---|---|
| **Ley 594 de 2000** | Ley General de Archivos — obliga a organizar documentos por TRD |
| **Acuerdo AGN 060/2001** | Comunicaciones oficiales — radicación, distribución, numeración |
| **Decreto 1080/2015** | Normativa archivística unificada (Decreto Único Sector Cultura) |
| **NTC-ISO 15489** | Estándar internacional de gestión de documentos |

Estas normas definen directamente cómo deben funcionar la radicación, los expedientes y la TRD en el sistema.

---

## Ciclo de gestión documental

```
Producción/Recepción → Radicación → Distribución → Trámite → Archivo → Disposición final
```

Cada etapa tiene entidades y reglas específicas en OrpycaMCP.

---

## Entidades del dominio

### Radicado

El documento registrado oficialmente. Es la entidad central del SGD.

**¿Qué hace?** Asigna un número oficial único e inmutable al documento, registra su entrada al sistema institucional y lo vincula a un tipo documental, dependencia y responsable.

**¿Por qué existe?** El Acuerdo AGN 060/2001 obliga a que toda comunicación oficial que ingresa o sale de una entidad pública quede numerada, fechada y trazada. Sin radicado, el documento no tiene existencia legal en el sistema.

**¿Cómo se usa?**
```bash
POST /api/v1/documents/
{
  "subject": "Solicitud de información pública - Decreto 2232",
  "document_type_id": "uuid-tipo-documental",
  "dependencia_id": "uuid-dependencia-destino",
  "sender_name": "Juan García",
  "sender_entity": "Ciudadano",
  "pages": 3
}
# Respuesta:
# { "tracking_number": "2024-DEMO-E-000001", "id": "uuid", ... }
```

**¿Qué puede salir mal?**
- Conflicto de consecutivo: la asignación es atómica (`SELECT FOR UPDATE`), el sistema reintenta
- Tipo documental inválido para la TRD del tenant: error 422
- El número asignado **nunca puede modificarse ni reasignarse**

**¿Cómo contribuir?** `services/document-service/document/services/tracking_service.py`

#### Tipos de radicado

| Código | Nombre | Descripción | Norma |
|---|---|---|---|
| **E** | Entrada | Comunicación recibida de terceros externos | AGN 060 Art. 3 |
| **S** | Salida | Comunicación enviada a terceros externos | AGN 060 Art. 3 |
| **I** | Interno | Comunicación entre dependencias de la misma entidad | Ley 594 |

#### Formato del número de radicado

```
{AÑO} - {CÓDIGO_ENTIDAD} - {TIPO} - {CONSECUTIVO:06d}

Ejemplo: 2024-ICETEX-E-001234
         2024-ICETEX-S-000087
         2024-ICETEX-I-002341
```

- El consecutivo es **por año + tipo + entidad** — nunca se comparte entre tipos
- Se reinicia en 000001 cada 1 de enero
- La asignación es **atómica** (transacción con bloqueo en tabla `tracking_sequences`)

#### Estado del radicado: lo mueve el flujo (ADR-028)

`registered → distributed → in_progress → closed`, más `anulado`. **El estado no se edita**: lo escribe el workflow-service en la misma transacción que el paso, igual que en Orfeo, donde repartir es un cambio de estado.

| Acto | Estado resultante |
|---|---|
| Radicar (sin reparto) | `registered` |
| Asignar, trasladar, devolver, revertir, reasignar (el paso queda `pending`) | `distributed` |
| `marcar_leido` **del poseedor** del paso | `in_progress` |
| Completar un paso sin marcarlo leído | `distributed` (se conserva; declarado) |
| **Finalizar trámite** (acto explícito del poseedor, con comentario) | `closed` |
| Anulación (la escribe document-service) | `anulado` |

`closed` y `anulado` son **terminales**: ningún acto de trámite los mueve (`409 radicado_terminal`). El único cierre es «Finalizar trámite»; completar el último paso no cierra. **Poseedor** = tiene el paso asignado, o el paso es de su dependencia y nadie lo tiene. Las **salidas** e **internos** no tienen reparto fuera: su estado solo se mueve cuando un paso los toca. **La anulación cancela el paso activo** en la misma transacción (un anulado no deja pasos zombi). Asignar o trasladar exige **tenencia** (solo el poseedor del paso activo) y **clearance** sobre el radicado; «Finalizar» exige nivel 3 y un **motivo de cierre** (`respondido`, `nrr`, `traslado_competencia`, `otro`). Completar un paso `in_progress` deja el radicado `in_progress` (declarado); reabrir un cerrado queda fuera por ahora. Ver [ADR-028](adr/ADR-028-el-flujo-mueve-el-estado-del-radicado.md).

#### Ubicación actual del radicado (ADR-029)

`dest_dept` / `dest_dept_code` son la dependencia **de radicación**: a quién iba dirigido el documento, una instantánea legal que se fija al radicar y no cambia. **Dónde está el radicado ahora** es otra cosa —en Orfeo, `radi_depe_actu` / `radi_usua_actu`— y la escribe el flujo.

| Situación | Ubicación actual |
|---|---|
| Sin pasos (recién radicado) | La dependencia de radicación (destino; a falta de él, origen) |
| Hay paso activo | La dependencia (y el poseedor) del paso de mayor número |
| Sin paso activo | El paso que **se cerró más recientemente**, en cualquier estado (no el de mayor número: tras un rollback el cancelado tiene el número más alto pero se cerró antes) |
| `closed` | La dependencia donde se finalizó (se congela) |
| `anulado` | La dependencia donde estaba al anularse (la anulación no la reescribe) |

El paso guarda el **código** de la dependencia (`to_dept_code`, ADR-032) y el nombre de ese momento como instantánea: la ubicación sale del código del paso, así que renombrar la dependencia no la mueve. (Antes el paso guardaba solo el nombre y el código se adivinaba si el nombre casaba con **una** dependencia activa.) La ubicación **no es pública**: ni la verificación por código, ni OAI-PMH, ni CMIS la exponen, y quién posee el trámite (`flujo_usuario`) solo sale en el detalle autenticado. Se puede filtrar y contar por ella (`?ubicacion_dept_code=`; reporte «Ubicación actual», que excluye cerrados y anulados). Ver [ADR-029](adr/ADR-029-ubicacion-actual-del-radicado.md).

**Reclasificación de seguridad (E08).** El `nivel_seguridad` (1=PUBLICA, 2=RESERVADA, 3=CLASIFICADA) se fija al radicar pero puede **reclasificarse** después vía `PATCH /documents/{id}/security-level` (paridad con el *Cambio Nivel de Seguridad* de Orfeo). Es un cambio del **control de acceso**, no del contenido ni del número: la inmutabilidad del radicado queda intacta. Exige `PERM_RECLASIFICAR` (crud 3), respeta *no-read-up* (el gate de *clearance* va en el `WHERE` de la lectura bloqueante: lo que no se puede leer no se puede reclasificar → `404` neutro) y *no-write-up* (no se fija por encima del propio *clearance* → `403`), y **el acto debe motivarse** (motivo + causal + fundamento), registrándose en el `audit_log` inmutable. El cambio se propaga por evento (outbox) al `signature-service`, que re-sincroniza el nivel de las cadenas de firma del objeto. **Nivel del expediente**: hoy no se reclasifica tras crearse (lo vigila `shared/tests/test_el_nivel_del_expediente_no_cambia_en_silencio.py`); si algún día se permite, cada radicado queda con el **mayor** de los dos niveles —el suyo y el del expediente— y nunca baja por heredar (decisión del triage C5, 2026-10-20).

**Causales de reserva: un catálogo cerrado (C12, [ADR-039](adr/ADR-039-desclasificacion-segunda-persona-y-catalogo-de-reserva.md)).** La Ley 1712/2014 enumera las únicas excepciones al acceso: art. 18 (información **clasificada**, nivel 3: intimidad, vida/salud/seguridad, secretos) y art. 19 (información **reservada**, nivel 2: defensa, seguridad pública, relaciones internacionales, investigación de delitos, debido proceso, administración de justicia, infancia, estabilidad macroeconómica, salud pública, proceso deliberativo). Son trece causales y no las edita la entidad: viven en una constante, en un `CHECK` de la base y en el `enum` de la tool MCP, y un guardián exige que digan lo mismo. Una causal art. 19 lleva un **plazo de 1 a 180 meses** (15 años, art. 22; DUR 1081 art. 2.1.1.4.2.3) contado desde la **generación** de la información, no desde `clasificado_at`; re-motivar **no reinicia** el reloj (si no, una reserva se perpetuaría). Una art. 18 no lleva plazo (Ley 1712 art. 18 parágrafo: duración ilimitada mientras subsista el derecho). `fundamento_juridico` es la norma *especial* concreta (p. ej. la Ley 1581) y es interno. Lo que quedó clasificado sin causal (filas anteriores, paquetes importados con texto libre) es `por_clasificar`: se publica así, «pendiente de motivar», y se resuelve **re-motivando** (`PATCH` al mismo nivel con la causal correcta, sin evento: el acceso no cambia). El vencimiento automático del plazo (desclasificación de oficio) está declarado como pendiente.

**Desclasificar lo clasificado exige una segunda persona (C4, ADR-039).** Bajar el nivel de un radicado desde el **3** no lo decide una sola persona: una **solicita** (`POST /documents/{id}/desclasificacion`, con motivo y, si el destino es reservada, causal art. 19, fundamento y plazo) y **otra aprueba** (`POST /desclasificaciones/{id}/aprobar`, `PERM_RECLASIFICAR` crud 4, con *clearance* suficiente), y aprobar **ejecuta**: el nivel baja, se asientan dos entradas y se emite `reclassified`, todo en una transacción. La solicitud caduca a los 15 días; solo quien la pidió puede retirarla; una resuelta no se reescribe. El `PATCH` directo desde el 3 responde `409 desclasificacion_requiere_aprobacion` y un trigger de la base cierra cualquier otra vía. **Bajar de 2 a 1 (reservada, art. 19) sigue siendo directo**: el umbral es la constante `NIVEL_DOBLE_FIRMA = 3` y, para cambiarlo, hay que tocar la constante, el `CHECK` de la tabla de solicitudes y el trigger (el guardián los compara).

**Índice público por serie (C12).** El art. 20 pide publicar el índice de información clasificada y reservada. El DUR 1081 art. 2.1.1.5.2.2 lo exige **para cada información** calificada. Agruparlo **por serie documental** es una decisión de producto (ADR-039). archive-service, dueño del cuadro de clasificación, lo compone con lo que document-service entrega sin número, asunto ni fundamento, y lo publica sin autenticar en `GET /api/v1/public/archive/indice-clasificados/{tenant}`: serie, subserie, causal (artículo y literal), fecha de calificación, plazo y dependencia productora de la serie. No lleva conteos ni identificadores: la existencia de un documento concreto no se deduce de él.

---

### Expediente

Agrupación lógica de radicados relacionados al mismo asunto o caso.

**¿Qué hace?** Organiza los documentos de un trámite completo en una unidad documental única, permitiendo ver toda la historia de un caso en un solo lugar.

**¿Por qué existe?** La Ley 594/2000 y las normas del AGN exigen que los documentos se organicen en unidades documentales coherentes (expedientes) para facilitar la consulta y disposición final.

**Estados del expediente:**
```
Abierto ──► Cerrado ──► Transferido al archivo central
```

**Reglas:**
- No se puede cerrar un expediente sin TRD configurada para su serie
- La transferencia requiere el inventario documental (formato E-7 del AGN)
- Un radicado puede pertenecer a un solo expediente activo

---

### TRD — Tabla de Retención Documental

Instrumento archivístico que clasifica los documentos y define su tiempo de retención y disposición final.

**¿Qué hace?** Organiza jerárquicamente los documentos de la entidad y determina cuánto tiempo se conservan y qué pasa con ellos al vencimiento.

**¿Por qué existe?** La Ley 594/2000 Art. 24 obliga a todas las entidades públicas a elaborar y aplicar TRD aprobada por el AGN o la autoridad archivística competente.

**Estructura jerárquica:**
```
Entidad
└── Sección (ej: Dirección General)
    └── Subsección (ej: Subdirección Administrativa)
        └── Serie documental (ej: Contratos)
            └── Subserie (ej: Contratos de prestación de servicios)
                └── Tipo documental (ej: Contrato, Acta de inicio, Informe)
```

**El cuadro de clasificación se deriva, no se captura dos veces (C-4, [ADR-040](adr/ADR-040-cuadro-de-clasificacion-derivado-y-fases-de-la-trd.md)).** Fondo = la entidad; sección y subsección = el **organigrama** (E14, las dependencias); serie y subserie = la **TRD vigente**. Lo único que las une es la **dependencia productora** que declara cada versión de la serie (una o varias, por `dependencias.codigo`): es contenido de la versión —se escribe en `borrador`, y aprobar o convalidar sin ella responde `409 trd_serie_sin_productora`—, y al convalidar se **congela la ruta** del organigrama (raíz → productora) que el Consejo aprobó. `GET /api/v1/trd/cuadro` arma el cuadro y **dice** lo que cambió desde entonces (productora inactiva, organigrama reorganizado tras convalidar, series que no se pueden ubicar) en vez de reescribir la versión convalidada. El organigrama es un **árbol**: no admite ciclos (409 `dependencia_ciclo`). La jerarquía serie > subserie se limita a **dos niveles** en el motor.

**La retención tiene una sola fuente: las dos fases.** `archivo_gestion_years` y `archivo_central_years` son obligatorias al crear una serie (0 es válido, ausente no); el total de retención (gestión + central) lo **deriva** la respuesta y no se escribe. Una TVD no tiene fase de gestión: su total es su fase central, también obligatoria.

**Publicar de oficio y recibir por la ventanilla son decisiones distintas.** El tipo documental lleva dos marcas independientes y opt-in: `admite_ventanilla_publica` («se recibe del público», Ley 1755) y `publicable` («entra en el esquema de publicación», Ley 1712 art. 12). Un radicado solo se publica de oficio si su tipo es `publicable` (un radicado sin tipo no se publica) y no entró por la ventanilla (información de terceros, Ley 1581).

**Disposición final:**
| Código | Nombre | Descripción |
|---|---|---|
| CT | Conservación Total | Se conserva permanentemente |
| E | Eliminación | Se destruye al vencer la retención |
| MT | Microfilmación + Eliminación | Se microfilma antes de eliminar |
| S | Selección | Se selecciona una muestra representativa |

**Regla crítica:** Sin TRD configurada para una serie, no se puede cerrar el expediente que la usa.

**La TRD es un instrumento convalidado, no una tabla de configuración ([ADR-025](adr/ADR-025-trd-instrumento-convalidado-versionado.md)).** Cada versión de una serie es una fila **append-only**: una modificación sustantiva (retención, disposición, nombre…) nunca se aplica en sitio salvo sobre una versión en `borrador` — crea una versión nueva (`version+1`). El expediente fija, al **cerrarse**, la versión concreta que lo gobierna (`trd_serie_id` se congela para siempre en ese instante); versiones posteriores de la misma serie **nunca** alteran retroactivamente el calendario de disposición de un expediente ya cerrado.

Circuito del Acuerdo AGN 001/2024 (que compila el 004/2019), modelado como estado del instrumento:

```
[ nueva serie ] ──► borrador ──aprobar──► aprobada ──convalidar──► convalidada
                        ▲                    │                          │
                        └────devolver────────┘   (deroga la vigente     │
                          (motivo obligatorio,     previa, re-apunta    │
                           el acta del Comité      huérfanas)           │
                           queda VOID)                                  ▼
   [ series preexistentes ] ──► migrada ──ratificar (acto real)──► convalidada
                                    │                                    │
                                    └────────── derogar ─────────────────┴──► derogada
```

| Estado | Gobierna un **cierre** | Gobierna la **eliminación efectiva** | Contenido mutable |
|---|---|---|---|
| `borrador` | No | No | Sí (único estado editable en sitio) |
| `aprobada` | No (aprobación del Comité, condición necesaria pero no suficiente) | No | No |
| `convalidada` | Sí | Sí | No (el acto es inmutable a nivel de motor — migración 038) |
| `migrada` | Sí, **declarándolo** (`serie_estado: "migrada"` en el snapshot; expediente marcado `trd_revision_requerida`) | No | No |
| `derogada` | No | Solo si el snapshot congelado muestra que **fue convalidada** antes de derogarse (`acto_administrativo` presente) — nunca si derogó una `migrada` que jamás pasó por el circuito | No |

`migrada` es el estado honesto de backfill: "esta serie existía antes del modelo de convalidación; el sistema no sabe si fue convalidada ni bajo qué acto" — nunca se afirma una convalidación que nadie hizo (RF-FIR-15). La **ratificación** (`migrada → convalidada`, con el acto administrativo real) no crea versión nueva y limpia la marca `trd_revision_requerida` de los expedientes cerrados bajo ella. `aprobada` tiene ahora una salida honesta además de `convalidar`: **`devolver`** (migración 038) regresa a `borrador` con motivo, para el caso ordinario de "la instancia convalidante pide ajustes" — antes la única puerta era declarar una convalidación que quizá no correspondía.

La eliminación efectiva (disposición final; hoy sin job que la ejecute) exige que el **snapshot congelado** que quedó en `expedientes.disposition` al cerrar describa un instrumento convalidado: `serie_estado == "convalidada"`, o `"derogada"` con `acto_administrativo` presente (D5, gate corregido en la migración 038 — el criterio original leía la fila VIVA y habría bloqueado eliminaciones legítimas de expedientes cuyo instrumento fue convalidado y luego derogado por una actualización posterior).

#### TVD — Tabla de Valoración Documental de fondo acumulado ([ADR-026](adr/ADR-026-tvd-fondo-acumulado.md), Increment 1)

**¿Por qué existe?** Una entidad con **fondo acumulado** — documentación ya producida, acumulada sin criterio archivístico, típicamente de dependencias suprimidas o entidades liquidadas — no tiene TRD que aplicar (la TRD ordena la producción **futura**; el fondo acumulado ya está producido). El Ac. AGN 001/2024 (que compila el 004/2019) somete la TVD al **mismo circuito** que la TRD: elaboración, aprobación del Comité, convalidación del Consejo, RUSD, publicación.

**Es el mismo instrumento, otro contenido.** La TVD **no** es una tabla propia: es un discriminador `tipo_instrumento ∈ {TRD, TVD}` sobre la misma `trd_series` (razón: `expedientes.trd_serie_id` es el seam único por el que nueve puntos derivan consecuencias jurídicas, siete de ellos alimentando `retain_until` WORM COMPLIANCE — irreversible; bifurcar ese seam es el diseño que el ADR descarta). Comparte con la TRD: el circuito de convalidación completo, los estados, el append-only, el gate de disposición final. Se diferencia en: no tiene fase de **archivo de gestión** (ya está en central/histórico), sus fechas extremas (`fecha_extrema_inicial`/`fecha_extrema_final`) son del **fondo**, no de un cierre, y su `justificacion_valoracion` **es el objeto** del instrumento — el fundamento que se citaría en un acta de eliminación.

**Propiedad que define el Increment 1 (lo único implementado hoy): una TVD todavía no gobierna ningún expediente.** El motor lo garantiza con un trigger que rechaza **cualquier** expediente amarrado a una fila TVD — riesgo WORM cero por construcción. La entidad puede registrar, aprobar, convalidar, inscribir en RUSD y publicar su TVD desde ya; amarrar expedientes de fondo acumulado a ella y calcular su calendario de retención (desde la fecha extrema, **nunca** desde `closed_at` — calcular desde hoy volvería imborrable durante décadas documentación cuya retención ya venció) es el Increment 2, todavía sin construir.

---

### Anexo

Archivo binario adjunto a un radicado, almacenado en el almacén de objetos S3.

**¿Qué hace?** Preserva el documento físico (PDF, imagen, oficio escaneado) vinculado al radicado, con garantía de integridad por checksum.

**¿Por qué existe?** El documento electrónico tiene el mismo valor legal que el físico cuando cumple los requisitos de integridad y autenticidad (Ley 527 de 1999 — Comercio Electrónico).

**¿Cómo se usa?**
```bash
POST /api/v1/storage/annexes/
Content-Type: multipart/form-data

radicado_id: uuid
file: [archivo.pdf]

# Respuesta:
# { "annexe_id": "uuid", "filename": "oficio_123.pdf",
#   "sha256": "a1b2c3...", "size_bytes": 204800,
#   "download_url": "..." }
```

**Integridad:** El SHA-256 se calcula en el momento del upload y se almacena. Cualquier descarga puede verificarse contra este valor para detectar corrupción.

---

### Dependencia

Unidad organizacional de la institución (departamento, área, oficina).

**¿Qué hace?** Representa la estructura organizacional de la entidad. Cada radicado tiene una dependencia origen y una destino.

**¿Por qué existe?** La distribución de documentos ocurre entre dependencias. La TRD también se organiza por secciones que corresponden a dependencias.

**Atributos clave:**
- Código único dentro de la entidad (`depe_codi`) — **inmutable** y **llave de correlación** de todo el sistema (ADR-032)
- Nombre (≤ 100 caracteres) — **editable**: es solo texto para mostrar; cada acto guarda además la instantánea del nombre de ese momento
- Responsable (jefe de dependencia)
- Dependencia padre (para jerarquía orgánica)
- Estado: activa / inactiva

**Código inmutable, nombre editable (B5, ADR-032).** Igual que en Orfeo, donde todo lo operativo se une por `DEPE_CODI` y el nombre solo se muestra, el flujo, las reglas, la bandeja, los eventos y los borradores usan el **código**. Por eso renombrar una dependencia es libre, incluso con trámite vivo; el nombre anterior queda en un historial de solo inserción que sirve para reprocesar eventos viejos. El código **no se puede cambiar** (el legado lo dejaba abierto por descuido, no por regla; aquí se hace regla, con un trigger en la base): para corregir un código mal tecleado se crea la dependencia nueva y se desactiva la vieja. Dos divergencias deliberadas del legado: **desactivar** exige que la dependencia no tenga trámite vivo (la bandeja solo muestra dependencias activas y el trámite quedaría invisible; Orfeo desactiva sin comprobar) y **una dependencia usada no se elimina** (Ley 594/2000: trazabilidad) — se desactiva. Dos dependencias con el mismo nombre no se confunden: un nombre ambiguo nunca se resuelve «a la de menor código», se rechaza o lo decide una persona (mapeo manual).

---

### Flujo (Distribución)

Registro de cada movimiento del documento entre dependencias.

**¿Qué hace?** Traza el recorrido completo del documento desde su radicación hasta su archivo, registrando quién lo tuvo, cuándo, qué acción tomó y a quién lo envió.

**¿Por qué existe?** El Acuerdo AGN 060/2001 exige trazabilidad completa de las comunicaciones oficiales. También permite medir tiempos de respuesta y detectar cuellos de botella.

**Ciclo típico de un flujo:**
```
Radicado E-000001
  → Ventanilla (radicado) 2024-01-15 09:00
  → Dirección General (distribuido) 2024-01-15 09:05
  → Subdirección Jurídica (enviado para concepto) 2024-01-16 10:30
  → Dirección General (con concepto, para respuesta) 2024-01-18 14:00
  → Ventanilla (respuesta radicada como S-000042) 2024-01-19 11:00
```

---

### Destinatario

Persona o entidad que recibe un radicado de salida.

**Regla:** Un radicado de salida puede tener **múltiples destinatarios** (copia a varios). Cada destinatario tiene su propio registro de envío y confirmación.

---

### Remitente anónimo y ficha provisional (C17, [ADR-038](adr/ADR-038-antirrobots-altcha-y-ficha-provisional.md))

La ventanilla pública es anónima: nadie ha comprobado que quien escribe la cédula sea el dueño de esa cédula. Por eso **el sistema nunca asocia por número** al remitente de la ventanilla con la ficha que ya exista para ese documento (habría atado el radicado a los datos de contacto de otra persona, y la respuesta delataría qué cédulas están en el directorio).

- Cuando el remitente aporta documento nace **siempre** una ficha **provisional** nueva (`identidad = provisional`), atómica con el radicado y atada como su remitente. Lo declarado queda en `documento_declarado_*` —**inmutable**, es evidencia— y **no ocupa** el documento: no choca con la unicidad de `(tipo, número)` ni aparece en la búsqueda, en el correo de la ingesta ni en los duplicados.
- Sin documento no hay ficha (denuncia anónima, Ley 1755/2015 art. 16).
- Un funcionario con `PERM_RADI` nivel 3 **concilia** cada ficha desde `/admin/terceros`: **vincular** a la ficha existente (el radicado y su número no se tocan; la existente hereda el historial al leer), **confirmar** como ficha nueva (el documento declarado pasa a ser su identidad) o **descartar** (queda como copia del remitente, con motivo). Cada acto deja asiento atómico con el autor (`auth_users.id`); estados terminales no se rehacen.
- La cola respeta el _clearance_ (RF-SEG-08): una provisional atada a un radicado reservado no se ve ni se cuenta para quien no puede leerlo.

---

## Entidades de conformidad y ciclo de vida (F3–F6)

### Índice electrónico (E15)
Equivalente funcional de la **foliación + hoja de control** (Acuerdo AGN 001/2024). Documento **XML versionado append-only** por expediente, con la huella SHA-256 de cada documento (`valor_huella`), su orden original inmutable y la huella del propio índice (`xml_sha256`). Se crea en **versión 0** al abrir el expediente y se regenera automáticamente al vincular/excluir radicados. **Regla:** firmado el índice al cierre, el expediente es inmutable. La verificación del índice contrasta cada `valor_huella` con el hash actual del documento, **re-hashea el XML almacenado contra `xml_sha256`** (`huella_indice_ok`, detecta alteración del propio índice) **y** valida la firma del índice contra el `signature-service` (XAdES-B con sello institucional, ADR-016 Inc.1). La firma **XAdES-T/LT/LTA** (TSA, CRL/OCSP) sigue diferida (F4).

**Perfil v4 del índice — "conforme completo" (E15, [ADR-022](adr/ADR-022-indice-electronico-v2-metadatos.md)):** los índices nuevos se generan en `urn:orpycamcp:indice:v4`, que **cierra los 4 residuales de v3** a nivel de capacidad. Añade, **por documento**, la **dependencia productora** (aportada al vincular — el build de firma es determinista y no llama a document-service; se omite en documentos legacy sin dato) y la **fecha de declaración** (= fecha de incorporación al expediente, equivalencia Orfeo `SGD_EXP_FECH`); y en **cabecera**, una **política de acceso** (`no-read-up` + permiso + clearance mínimo — estable y portable en transferencias, a diferencia de un volcado de roles) junto al nivel de seguridad, una **atestación de la pista de auditoría** (referencia a `public.audit_log`, no incrusta entradas vivas) y un **marcador de conformidad** per-instancia. Las **lecturas** del expediente/índice quedan **registradas** en la pista de acceso (`audit_log`), cerrando el historial de acceso que Orfeo nunca tuvo. El **content_hash v4 canonicaliza el árbol completo** (v3 solo `<documentos>`). Es "conforme completo" a nivel de **perfil/capacidad**; la completitud es **per-instancia** (un expediente legacy puede omitir productora y su pista arranca en la instrumentación) y cada índice **la auto-declara** en `<conformidad>` — RF-FIR-15, no sobre-declarar. El dato **vivo** de qué roles pueden acceder se consulta aparte (`GET /expedientes/{id}/roles-autorizados`), **fuera** del artefacto firmado.

**Perfil v3 del índice — "conforme extendido" (E15, [ADR-022](adr/ADR-022-indice-electronico-v2-metadatos.md)):** los índices nuevos se generan en `urn:orpycamcp:indice:v3` con, por documento: metadatos RT-15 (formato/tamaño/foliación/fecha de incorporación, capturados al vincular), **orden documental ESTABLE** (asignado al vincular con `MAX+1` atómico, **inmutable**, nunca renumerado — principio de orden original AGN 001/2024 art. 4.3.2.3), **lista de control de acceso** (nivel de seguridad del expediente) y, en cabecera, **contexto** (`fechaPrimerUso` + serie/subserie por nombre). La **exclusión** de un radicado es **soft-delete** (`estado='excluido'`): el ordinal no se reutiliza y el índice emite el documento excluido marcado (`excluido="true"` + fecha/causal) → **hueco trazable**. Los índices **v1/v2/v3 ya firmados quedan inmutables**. Es **"conforme extendido"**, **no** "conforme completo": faltan **historial de acceso** por documento, **fecha de declaración**, **ACL por roles** (viven en auth-service) y **dependencia productora** (sin campo) — no se rotula conformidad total mientras falten (RF-FIR-15).

### Firma electrónica (E06)
Constancia verificable de quién suscribió un radicado/anexo y cuándo: identidad (JWT del firmante, RF-FIR-11) + **hash SHA-256** del contenido + sello de tiempo del servidor + `firma_blob` HMAC con secreto de servicio (RF-FIR-12). Una firma verifica si su HMAC recomputado coincide (detección de alteración). Es firma **electrónica básica** (Ley 527/1999; DUR 1074/2015 Cap. 47); la firma **digital** PKI/X.509 (XAdES/PAdES/TSA) está prevista en el `signature-service` (ADR-016, diferida F4).

**Cadena de firma** (`firma_solicitud` + `firma_cadena`): una solicitud agrupa los turnos ordenados (`orden` 1..N) de firma de un objeto documental. El **turno activo** es el de menor orden pendiente; el firmante N+1 solo puede actuar tras firmarse el turno N (RF-FIR-04). Estados de turno y solicitud: `pendiente → firmado` o `rechazado` (un rechazo detiene toda la cadena). La «bandeja del firmante» lista, cross-documento, las solicitudes cuyo turno activo es del usuario. Cada acto (crear/firmar/rechazar) se registra en `audit_log` (RF-FIR-12).

**Renovación del sello de archivo (B10, ADR-034).** Una firma XAdES-LTA lleva un sello de tiempo de archivo (`ArchiveTimeStamp`) que solo prueba mientras el certificado de su TSA esté vigente. Antes de que caduque, el sistema añade el material de validación y un sello nuevo que cubre todo lo anterior (EN 319 132-1 §5.5.2); cada renovación es un objeto nuevo bajo WORM que hereda la retención del anterior y deja el evento PREMIS `RENOVACION`. La firma original no se toca: la verificación acepta cualquier versión de la cadena de sellos, y la cadena se rompe si un sello se renovó después de caducar el anterior. **Sello caducado**: el último sello se juzga a la fecha actual; si el certificado de su TSA ya caducó sin un sello posterior, la cadena deja de probar (`lta_vigente=false`, el nivel baja a XAdES-LT) y ya no se puede renovar —renovar tarde rompería la cadena—, así que es una pérdida de prueba que solo se evita renovando a tiempo. Por eso la renovación **no se detiene con la entidad suspendida**: la suspensión detiene la operación, no la obligación de conservar (Ley 594/2000 art. 46; ADR-035 §8), y la retención WORM y la fixity siguen corriendo. El empaquetado de un AIP **nuevo** sí espera a la reactivación (necesita los anexos y document-service los veta a una entidad suspendida).

**El AIP se versiona (C-6, [ADR-042](adr/ADR-042-el-aip-se-versiona-no-se-reescribe.md)).** Un AIP embebe el XML vigente del índice al empaquetarse; si después se renueva el sello, el AIP queda con el sello viejo. No se reescribe (está bajo COMPLIANCE y es evidencia): una fase diaria de archive compara la huella del XML embebido con la del vigente y, si difieren, storage construye una **versión nueva** a partir del bag anterior —mismo contenido, solo cambia el índice— con PREMIS que declara `derivation / has source` y el evento `packing`. Cada versión conserva su objeto; la retención de la cadena entera se extiende desde la **raíz** (la primera versión) y la nueva nunca queda con menos que la anterior. Es conservación, no operación: corre también con la entidad suspendida (no pide nada a document-service). La renovación del sello necesita además la revocación del certificado de la TSA anterior —CRL u OCSP de su CA— y `/verify` la evalúa; un administrador ve los sellos por vencer, vencidos o sin revocación en `/admin/preservacion` (`GET /signature/admin/sellos-archivo`).

### Archivo físico: Ubicación, Unidad de conservación, Signatura (E17)
Patrón ArchivesSpace (ADR-017): la **Ubicación** (dirección física, jerarquía recursiva sede→…→gaveta) se separa de la **Unidad de conservación** (contenedor móvil: caja/carpeta/legajo…). La **signatura topográfica** (`DEP01-E05-C0124`) localiza la unidad y es el puente intelectual↔físico. Un expediente híbrido se vincula a sus unidades con rango de folios. Las unidades se **prestan** (`prestado→devuelto→vencido`) con historial de movimientos append-only.

### FUID — Formato Único de Inventario Documental (E17/E12)
Inventario canónico (Acuerdo 042/2002) derivado de expediente↔unidad↔signatura↔serie; entregable de toda transferencia.

#### Custodia, retención legal y soporte (C-5, [ADR-043](adr/ADR-043-retencion-legal-por-motivo-prestamo-identificado-y-soporte-citado.md))

- **Préstamo**: la unidad se presta a un **prestatario identificado**, interno (`auth_users.id`) o externo (nombre y documento, instantánea en la fila). Una unidad, su ancestro o su descendiente no se prestan dos veces; el prestatario necesita el clearance del contenido (un externo, solo contenido público); no se presta lo que sale por transferencia o lote de eliminación, y no se transfiere, elimina ni se vincula nada a lo que está prestado. Quién entrega lo resuelve el servidor y la traza no se borra.
- **Retención legal por motivo**: judicial, disciplinaria, fiscal o administrativa (con fundamento y acta), más la de sistema `valoracion_pendiente`. Levantar una no libera las demás; exige repetir el motivo. Un expediente con retención activa no entra a un lote de eliminación.
- **Fondo acumulado vencido**: no recibe retención WORM irreversible; queda bajo el hold `valoracion_pendiente` hasta que el Comité registre la valoración de la TVD (CT fija la retención y luego libera; E/S/M solo libera).
- **Soporte de una constancia de firma inobtenible**: el anexo que cita una constancia vigente no se destruye. Al llegar la disposición TRD, el Comité avala la **baja de soporte** al aprobar el lote; la constancia firmada no se toca.

### Transferencia documental (E12)
Paso del expediente entre los tres archivos del ciclo vital: **primaria** (gestión→central) y **secundaria** (central→histórico). Ciclo `preparada→enviada→recibida|rechazada`. Al **recibir**, el expediente pasa a `transferred` y queda **congelado** (no admite documentos). Lleva el FUID como entregable.

### Preservación digital (E10)
**Plan de Preservación Digital** versionado (formatos destino, nº de copias, periodicidad de fijación) + registro inmutable de **eventos PREMIS** (ingesta/fijación/migración/validación/WORM). Garantiza las cinco cualidades a largo plazo (ISO 14721 OAIS). El **WORM real (S3 Object Lock)** está implementado sobre el **índice electrónico firmado** ([ADR-023](adr/ADR-023-worm-object-lock-preservacion.md), Increment A): `proteger-indice` lo sube a un bucket de preservación por tenant bajo `Retention(COMPLIANCE, retain_until)` **derivada de la TRD**, previa verificación de fixity. **Invariante nuevo**: mientras el índice esté bajo WORM (retención vigente o *legal hold*), la **disposición final del expediente queda bloqueada** — la eliminación no puede ocurrir antes de expirar la retención (Ley 594/2000, Acuerdo AGN 060/2001). El **empaquetado AIP real** (Increment B, ADR-023 addendum) ya está implementado: `POST /preservacion/aip` arma un **Bag BagIt RFC 8493** (ZIP) con los bytes reales de los documentos y **fixity recalculada**, un **PREMIS v3** (validado contra el `premis.xsd` **oficial** de la Library of Congress — conformidad plena, Increment C1a: `object` con `xsi:type="premis:file"`, eventos ingestion/fixity, agent) y el índice firmado embebido, lo sube al bucket WORM bajo retención TRD y lo deja cubierto por el gate de disposición. La **réplica** del AIP (C1b) da una segunda copia inmutable para durabilidad (OAIS *multiple copies*): si el plan declara `num_copias≥2`, el AIP se copia a un segundo bucket WORM (default local en el mismo almacén, honestamente "no cross-site"; cross-site real vía config), best-effort no-fatal (un fallo no revierte el AIP primario). La **validación PDF/A** en la ingesta del AIP (C2a) está cableada de forma honesta: cada documento PDF se valida y se registra un evento `VALIDACION_PDFA` + un evento PREMIS `validation` (**advisory** — un PDF no conforme no bloquea el AIP; el remedio archivístico es migrar el formato). Por defecto usa un validador *stub* que reporta `no_evaluado` sin fingir conformidad; el validador **veraPDF** real (C2b, requiere runtime Java en la imagen de despliegue) queda pendiente.

### Envío postal (E20)
Despacho de un radicado de salida por un **operador postal** (4-72/Servientrega) con número de **guía** y estado de entrega (`registrado→en_transito→entregado|devuelto|fallido`), con historial.

**Aviso de devolución (B10).** Cuando un envío pasa a `devuelto` —por el operador o a mano— se avisa por correo a la **dependencia productora** del radicado y a **quien lo radicó**. El contenido depende del nivel que cada destinatario puede ver: quien alcanza el nivel del radicado recibe número, asunto, destinatario, dirección y motivo (como correo sensible si el radicado es reservado); quien no lo alcanza recibe solo el aviso con operador y guía, sin nada del radicado. Si la entidad está suspendida, las notificaciones del operador se guardan y se aplican al reactivarla, con la fecha en que llegaron. Lo que manda el operador es un **aviso del operador**, no una prueba de entrega: cada evento distingue la **recepción del aviso** (`ts`, cuándo lo recibió el sistema) de la **fecha del hecho según el operador** (`ocurrido_operador_at`, el campo firmado `ocurrido_at`, si lo envía). El aviso de devolución llega también a quien tiene hoy el radicado y, si la salida responde a una entrada, a quien tiene la entrada.

### Webhook (E11)
Suscripción por tenant a eventos de dominio: OrpycaMCP entrega el evento a sistemas externos por **POST firmado HMAC-SHA256** (ADR-018).

---

### Capa de conocimiento (E21, [ADR-037](adr/ADR-037-asistente-activable-por-entidad.md), [ADR-046](adr/ADR-046-conocimiento-sin-modelos.md))

La capa de conocimiento (búsqueda y antecedentes sobre texto completo; generación solo cuando un proveedor PPI exista) es una **decisión de la entidad** (atributo `asistente_habilitado` de `public.tenants`; el nombre es histórico; las entidades nuevas nacen apagadas, la cambia su administrador y el cambio queda asentado) y, dentro de ella, un **permiso de la persona**: `PERM_CONOCIMIENTO` (nivel 1 consulta; nivel 2 aceptaría una sugerencia propia cuando haya generación). Las dos condiciones se suman al clearance (no-read-up), que aplica document-service en la consulta. Apagarlo cierra la consulta; Docuboto no indexa embeddings ni llama a modelos (ADR-046).

## Reglas de negocio críticas (resumen)

| # | Regla | Consecuencia si se viola |
|---|---|---|
| 1 | El número de radicado es **inmutable** | Pérdida de trazabilidad legal |
| 2 | La asignación del número es **atómica** | Números duplicados |
| 3 | Un radicado de salida puede tener **N destinatarios** | Pérdida de destinatarios |
| 4 | Todo anexo tiene **SHA-256** calculado en el upload | No se puede garantizar integridad |
| 5 | Sin TRD configurada, **no se cierra el expediente** | Incumplimiento Ley 594 |
| 6 | El expediente tiene **ciclo de vida** open→closed→transferred | Archivo sin control |
| 7 | Cada entidad tiene su **schema aislado** en PostgreSQL | Fuga de datos entre instituciones |
| 8 | El **índice electrónico** es versionado append-only; tras el cierre es inmutable | Pérdida de validez legal del expediente |
| 9 | La **disposición** del expediente se deriva de su serie TRD al cerrar | Eliminación/conservación indebida |
| 10 | Recibida una **transferencia**, el expediente queda **congelado** | Alteración del acervo transferido |
| 11 | Todo radicado nace con **tipo documental y dependencia** (E/I → destino; S → origen; Ac. 060 §5.2) | Documento sin serie TRD ni bandeja |
| 12 | Todo radicado **clasificado o reservado** lleva su fundamento (nunca NULL: lo sostiene la base) | Fila sin motivo en el índice del art. 20 |
| 13 | El evento de **cambio de nivel** nace en la misma transacción que el cambio (tabla `eventos`, ADR-049) | Índice semántico sirviendo un nivel obsoleto |
| 14 | Publicar un radicado **no publica sus anexos**; lo recibido por la ventanilla pública no se publica de oficio | Difusión de datos de terceros (Ley 1581) |
| 15 | La radicación pública deja **constancia de la autorización de tratamiento** y es **idempotente** por clave | Radicado sin consentimiento; dos consecutivos por un reintento |

---

## Glosario

| Término | Definición |
|---|---|
| **AGN** | Archivo General de la Nación — ente rector de la política archivística en Colombia |
| **CCD** | Cuadro de Clasificación Documental — antecede a la TRD |
| **FUID** | Formato Único de Inventario Documental — requerido en transferencias |
| **PGD** | Programa de Gestión Documental — plan institucional obligatorio |
| **Radicación** | Acto de asignar un número oficial a un documento |
| **Serie documental** | Conjunto de documentos del mismo tipo producidos por la misma función |
| **Subserie** | Subdivisión de una serie documental |
| **Transferencia primaria** | Paso del archivo de gestión al archivo central |
| **Transferencia secundaria** | Paso del archivo central al archivo histórico |
| **Índice electrónico** | XML versionado con la huella de cada documento del expediente; equivalente a foliación + hoja de control (Acuerdo 001/2024) |
| **Signatura topográfica** | Código que localiza inequívocamente una unidad de conservación en el archivo físico |
| **OAIS** | Open Archival Information System (ISO 14721) — modelo de preservación a largo plazo (SIP/AIP/DIP) |
| **PREMIS** | Estándar de metadatos de preservación (objetos, eventos, agentes, derechos) |
| **WORM** | Write Once Read Many — almacenamiento inmutable (S3 Object Lock) para preservación |
| **PDF/A** | Perfil de PDF para archivo a largo plazo (validable con veraPDF) |
| **Webhook** | Entrega HTTP firmada de eventos de dominio a sistemas externos |

