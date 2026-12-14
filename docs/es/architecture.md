# Arquitectura

## Visión general

Docuboto es **un proceso** ([ADR-047](adr/ADR-047-un-proceso-y-cuatro-contenedores.md),
que enmienda a [ADR-001](adr/ADR-001-microservices-architecture.md)): una sola aplicación
**FastAPI**, el contenedor `app`, monta los routers de nueve paquetes de dominio, cada uno
responsable de un *bounded context*, y corre sus bucles de fondo. No hay `api-gateway` ni
contenedor `worker`. Los paquetes se hablan de dos formas:

- **Síncrona, por llamada a función**: cada paquete expone su puerta en `<paquete>/api.py` y
  los demás la importan. No hay saltos HTTP entre dominios.
- **Asíncrona (bus de eventos en PostgreSQL, ADR-049)**, para eventos de dominio (un radicado creado, un flujo
  asignado, un documento firmado, etc.).

```mermaid
graph TB
    Cliente["Navegador / Frontend / Postman"]

    subgraph borde["Borde (producción)"]
        EDGE["edge — nginx<br/>TLS + límite de tasa por IP"]
    end

    subgraph app["app — un proceso FastAPI"]
        MW["middleware<br/>request id · cabeceras · identidad del JWT · cuota por persona"]
        DOM["paquetes de dominio<br/>auth · tenant · document · archive · storage ·<br/>workflow · notification · signature · knowledge"]
        BG["tareas de fondo<br/>consumidores · renovación LTA · migración de formato · colas"]
        MW --> DOM
    end

    subgraph infra["Infraestructura"]
        PG[("PostgreSQL 15")]
        MINIO[("Nube S3 de la entidad<br/>réplica y sellos (RustFS en dev)")]
        MAIL["Mailpit<br/>(solo dev)"]
    end

    Cliente --> EDGE
    EDGE -->|JWT Bearer| MW
    DOM --> PG
    BG --> PG
    BG <-.->|eventos: LISTEN/NOTIFY| PG
    DOM --> MINIO
    DOM --> MAIL
    DOM -.->|PPI, solo con PPI_PROVIDER_URL| PPI["Proveedor de inteligencia<br/>(opcional)"]
```

El objetivo de ADR-047 son cuatro contenedores (`app`, `postgres`, `edge`, `frontend`).
**En producción se alcanza**: Keycloak salió ([ADR-048](adr/ADR-048-identidad-emitida-por-docuboto.md):
la identidad la emite la app), Redis también ([ADR-049](adr/ADR-049-eventos-en-postgresql-sin-redis.md):
los eventos viven en PostgreSQL) y el almacén de objetos local con
[ADR-050](adr/ADR-050-bytes-en-disco-y-archivo-sellado.md): los archivos de trabajo viven en disco
(volumen `app-data`), y la réplica y el archivo sellado van a la nube S3 de la entidad. RustFS
queda solo en desarrollo y CI.

Docuboto no llama a ningún modelo de lenguaje
([ADR-046](adr/ADR-046-conocimiento-sin-modelos.md)) y **no es un servidor de herramientas
para agentes** ([ADR-051](adr/ADR-051-ppi-reducido-vive-en-la-app.md) §5): no hay capa MCP.
Un agente que deba actuar sobre Docuboto usa la API HTTP con una cuenta de servicio de
alcance acotado, o el proveedor por PPI. Que un cliente MCP externo (Claude Desktop, un IDE)
opere el SGDEA **no está disponible**.

La única salida hacia inteligencia es PPI v1.4.0 (contrato congelado en
`contracts/ppi/v1.4.0/`): el consumidor de ingesta arranca en el `lifespan` único de la app
solo con `PPI_PROVIDER_URL` fijado; vacío, no se registra nada y ninguna llamada sale. La
entidad empieza en `intelligence_provider = 'local'`, que no envía nada.

La identidad se resuelve **una vez por petición** en `UsuarioActualMiddleware`, contra el JWT,
y viaja en `request.state`; las cabeceras de identidad que mande el cliente se borran. Se
retiraron la identidad firmada con nonce, los `X-Internal-Token`, el registro de entidades por
HTTP, los estados de ciclo de vida de la entidad y su veto en el borde (ADR-047 §1 y §3).

## El proceso y sus contenedores

`services/docuboto/docuboto/` es la raíz de composición:

| Módulo | Qué hace |
|---|---|
| `main.py` | `create_app()`: único sitio con middleware y manejadores; monta los `DOMAIN_ROUTERS` de cada paquete, `/health` y `/metrics` |
| `config.py` | `CommonSettings` (base, pool, log) y una clase `Settings` por dominio; los nombres de las variables de entorno no cambian ni llevan prefijo |
| `core/lifespan.py` | Un pool de base de datos y el arranque de las tareas de fondo |
| `core/tasks.py` | `BackgroundTasks`: consumidores, renovación LTA, migración de formato y las colas `trabajo_fuera` (`app`, ligera; `worker`, pesada, que conserva el nombre en el esquema). Lo pesado toma plaza de `heavy_slot()`, un semáforo de `HEAVY_JOBS_CONCURRENCY` (1 por defecto) |
| `core/security.py` | `SecurityHeadersMiddleware` (`X-Request-Id`, `nosniff`, `DENY`, `no-referrer`) y `UserRateLimitMiddleware` (`RATE_LIMIT_PER_USER`, 120/min por persona) |

Los nueve paquetes viven al lado (`services/docuboto/<paquete>/`), con sus pruebas en
`services/docuboto/tests/<paquete>/`. El `main.py` de cada paquete solo exporta
`DOMAIN_ROUTERS`.

| Contenedor | Puerto interno (Docker) | Puerto publicado (host) | Responsabilidad |
|---|---|---|---|
| `app` | 8000 | **19000** (solo `127.0.0.1`) | El proceso: API, tareas de fondo, consumidores de eventos |
| `migrate-docuboto` | — | — | Aplica la cadena de migraciones (ADR-053) y termina; `app` lo espera |
| `frontend` | 3000 | **19300** | SvelteKit SSR — capa de presentación (E22) |
| PostgreSQL | 5432 | **15432** | Base de datos única, multi-schema |
| RustFS (`minio`) | 9000 | **19900** | Solo desarrollo y CI: hace de la nube S3 de la entidad (réplica `-blobs` y archivo sellado `-sealed`, ADR-050); los archivos de trabajo están en el volumen `app-data`. Sin consola web: se inspecciona con `aws-cli` |
| Mailpit | 1025 (SMTP) / 8025 (web) | 1025 / 8025 | Captura de correos en desarrollo (perfil `dev`) |
| `edge` | 80 / 443 | 80 / 443 | Solo producción: nginx con TLS, límite de tasa por IP y proxy a `app` y `frontend` |

> El rango 19xxx/15432/16379 evita chocar con otras pilas de desarrollo en la misma máquina.

| Paquete | Responsabilidad |
|---|---|
| `auth` | Emisor de identidad (login, sesiones, JWT ES256, JWKS y `client_credentials`, ADR-048), RBAC, clearance (RF-SEG-08), TOTP, custodia de llaves de firma |
| `tenant` | Configuración de la entidad de la instalación, dependencias, catálogos, PINAR |
| `document` | Radicación E/S/I, anexos, respuestas, anulación, import/export, ingesta IMAP, OAI-PMH/CMIS |
| `archive` | Expedientes, TRD/CCD, índice electrónico, archivo físico, transferencias, eliminación |
| `storage` | Subida y lectura de archivos en disco, direccionados por contenido (`storage/core/blobs.py`, ADR-050); réplica y sellado (Object Lock y manifiesto firmado) en la nube S3 de la entidad |
| `workflow` | Flujos de distribución, vistos buenos, reglas, dead-letter |
| `notification` | Correo/alertas, webhooks salientes, dead-letter |
| `signature` | Firma electrónica XAdES-B/T/LT/LTA verificable por terceros (ADR-034): personal, sello institucional del índice/acta y renovación del sello de archivo LTA |
| `knowledge` | Pasarela de conocimiento sin modelos: buscar y antecedentes por texto completo, como el usuario (ADR-046) |

## Inventario de recursos por paquete

Cada paquete sigue el layout estándar (`<paquete>/routers/`, uno por recurso). Resumen de
lo que expone cada uno:

### `auth`
| Router | Qué gestiona |
|---|---|
| `auth` | Login, refresh, logout y cambio de contraseña (ADR-048) |
| `oidc` | Descubrimiento OIDC, JWKS y `POST /oauth/token` (`client_credentials`) para cuentas de servicio |
| `clearance` | Niveles de seguridad (clasificación de usuarios/documentos) |
| `rbac` | Roles y permisos (admin) |
| `urd` | Gestión de usuarios (admin) |
| `context` | Contexto de sesión (tenant, roles, permisos del usuario actual) |
| `audit` | Consulta de `audit_log` (admin) |
| `totp` | Segundo factor TOTP |
| `signing_key` | Custodia de llaves de firma personal (Epic firma PKI). El certificado emitido offline se activa con `python -m auth.ops.activar_certificado` dentro del contenedor |

### `tenant`
| Router | Qué gestiona |
|---|---|
| `config` | Configuración de la entidad |
| `dependencias` | Unidades organizacionales |
| `catalogos` | Catálogos generales (tipos documentales, etc.) |
| `pinar` | Plan Institucional de Archivos (Ac. 003/2015) |

La entidad se da de alta con `scripts/init-tenant.sh`; no hay ruta HTTP para ello.

### `document` (el más grande — núcleo de radicación)
| Router | Qué gestiona |
|---|---|
| `documents` | CRUD de radicados E/S/I, anexos |
| `anulacion` | Anulación de radicados |
| `respuesta` | Respuestas a radicados (antecedente E↔S) |
| `signatures` | Estado de firma del radicado |
| `borradores` | Borradores previos a radicar |
| `import_` / `export` | Interoperabilidad (E11 INT-01/INT-05) — paquetes ZIP con fixity |
| `ingest` | Ingesta por correo (IMAP) |
| `batch` | Operaciones masivas |
| `search` / `reports` | Búsqueda FTS y reportes |
| `public` | Endpoints de consulta pública (Ley 1712) |
| `metadata` / `metadata_elements` | Plantillas de metadatos documentales |
| `postal` | Envíos/operador postal (webhook entrante E20) |
| `cmis` / `oai` | Interoperabilidad CMIS y cosecha OAI-PMH |

### `archive`
| Router | Qué gestiona |
|---|---|
| `expedientes` | Ciclo de vida del expediente (abrir/cerrar/transferir) |
| `indice` | Índice electrónico XML firmado (E15) |
| `fisico` | Archivo físico: ubicaciones, unidades de conservación, préstamos |
| `transferencias` | Transferencias documentales + FUID |
| `tipos_documentales` / `trd` | TRD/CCD (series, subseries, retención, disposición) |
| `metadata` | Plantillas de metadatos de expediente |
| `oai` | Cosecha OAI-PMH multinivel (fonds→series→file) |

### `storage`
| Router | Qué gestiona |
|---|---|
| `storage` | `POST /upload` (lo usa el frontend); la lectura de bytes es `storage/api.py`, sin ruta |
| `preservacion` | Estado de la instancia, plan y eventos PREMIS, migración de formato |

### `workflow`
| Router | Qué gestiona |
|---|---|
| `workflow` | Pasos de flujo, distribución, tracking |
| `visto_bueno` | Vistos buenos (cadena de aprobación) |
| `rules` | Reglas de enrutamiento de flujos |

### `notification`
| Router | Qué gestiona |
|---|---|
| `notifications` | Notificaciones (correo/alertas); el envío lo piden los demás paquetes por `notification/api.py` |
| `webhooks` | Suscripción y entrega de webhooks salientes firmados (HMAC) |

### `signature`
| Router | Qué gestiona |
|---|---|
| `signature` | Firma XAdES personal (`/sign-personal`), verificación; el sello institucional solo es alcanzable por `signature/api.py` |
| `cadena` | Cadena/lote de firmas |

### `knowledge`
| Router | Qué gestiona |
|---|---|
| `knowledge` | `/search` y `/antecedentes` (texto completo, o delegados a PPI con la entidad en `ppi`) |
| `retorno` | Callback `content` de PPI: el proveedor pide el contenido de un documento |

## Enrutado y borde

El enrutado por prefijo lo hace el router del propio FastAPI: cada paquete monta sus rutas con
`include_router`. Lo que hacía el gateway se repartió así:

- **Límite de tasa por IP** → `edge` (nginx `limit_req`, sin almacén externo): general, login, altas
  anónimas de ventanilla/PQRS y cosecha OAI-PMH/CMIS, con los presupuestos que tenía el gateway
  (`infra/nginx/orpyca.conf.template`).
- **Cuota por persona** → `UserRateLimitMiddleware` en la app (`RATE_LIMIT_PER_USER`).
- **`X-Request-Id` y cabeceras de endurecimiento** → `SecurityHeadersMiddleware`, el más
  externo de la app.

Reglas de seguridad **por diseño** (no accidentales):

- **Descarga de anexos mediada**: la única ruta de storage es `POST /api/v1/storage/upload`.
  La descarga de bytes **siempre** pasa por `document`
  (`GET /api/v1/documents/{id}/anexos/{file_id}/download`), que revalida el clearance del
  usuario antes de leer el archivo por `storage/api.py` — nunca se llega directo al almacén
  de objetos desde afuera.
- **`knowledge` acotado**: solo expone `/search`, `/antecedentes` y el callback de PPI.

## Orquestación asíncrona — el bus en PostgreSQL (ADR-049)

Los eventos viven en la tabla `eventos` del schema de cada entidad; el stream es una
columna (`orpycamcp.{document,workflow,signature}.events`). Publicar es un `INSERT` en la
**misma transacción** que el cambio, con un `NOTIFY eventos` que solo despierta: si la
transacción revierte, el evento no existe. Un solo bucle (`docuboto/core/bus.py`) sirve a
los cuatro grupos consumidores: toma cada evento insertando su fila en `evento_entregas`
(`ON CONFLICT DO NOTHING`), lo procesa y lo confirma solo si tuvo éxito; lo que queda sin
confirmar se reclama a los 60 s (`FOR UPDATE SKIP LOCKED`) y, a la quinta entrega, se
aparca en `evento_dead_letter` (ADR-021). El barrido de document purga lo confirmado de
más de `EVENTOS_RETENCION_DIAS` (30).

Ejemplo real de punta a punta — **radicación de un documento de entrada**:

```mermaid
sequenceDiagram
    participant U as Usuario
    participant DOC as document
    participant R as Bus (tabla eventos)
    participant WF as workflow
    participant SIG as signature
    participant NOT as notification

    U->>DOC: POST /api/v1/documents (radicar entrada)
    DOC->>DOC: asigna tracking number (SELECT FOR UPDATE)
    DOC->>R: INSERT en eventos, en la tx del radicado
    par Consumo en paralelo por grupo
        R->>WF: document.created
        WF->>WF: crea pasos de flujo / asigna dependencia
    and
        R->>SIG: document.created
        SIG->>SIG: verifica si requiere firma
    and
        R->>NOT: document.created
        NOT->>NOT: envía alerta al destinatario
    end
```

**Si un consumidor falla** (ej. `notification` no puede enviar el correo):
la entrega queda sin confirmar, la reclamación la reintenta y, a la quinta, se aparca
en `evento_dead_letter` con su último error. Un administrador con
`PERM_DLQ_ADMIN` puede inspeccionar, reintentar (`replay`) o descartar
(`discard`) esas entradas en la consola única `/api/v1/admin/deadletter/{grupo}`
(`docuboto/routers/admin_deadletter.py`, ADR-021, ADR-049 §4), también las de inteligencia.

## Multi-tenancy: aislamiento por schema

```mermaid
graph LR
    subgraph pg["PostgreSQL — una sola base de datos"]
        PUB["schema public<br/>fila de la entidad"]
        T1["schema tenant_demo"]
    end
    JWT["JWT claim: tenant_slug"] -->|resuelve search_path| T1
```

Una instalación sirve a **una entidad** (ADR-047 §3), y esa entidad conserva su schema
`tenant_{slug}`. En cada request, `get_tenant_conn` (`orpycamcp_common.database`) fija el
`search_path` de la conexión asyncpg según el `tenant_slug` del JWT — nunca se recibe el tenant
desde el body ni desde un header manipulable por el cliente. `public.tenants` es la fila de
configuración de la entidad, sin estados de ciclo de vida. Los archivos viven en un
árbol por entidad, `{DATA_DIR}/{slug}/{aa}/{sha256}` (ADR-050); la réplica y el archivo sellado
usan buckets prefijados por entidad (`orpycamcp-{slug}-blobs` y `orpycamcp-{slug}-sealed`).

## Flujo de autenticación

```mermaid
sequenceDiagram
    participant U as Usuario/Frontend
    participant L as app — POST /api/v1/auth/login
    participant MW as app — UsuarioActualMiddleware
    participant R as router del paquete

    U->>L: usuario + contraseña + entidad (desde el SSR)
    L-->>U: access JWT ES256 (sub = auth_users.id, tenant_slug) + refresh opaco
    U->>MW: request + Authorization: Bearer <JWT>
    MW->>MW: borra X-User-Id, X-Username, X-User-Roles, X-Canal, X-Tenant-Slug del cliente
    MW->>MW: verifica firma, iss y aud con las claves propias; deja el usuario en request.state; repone X-Tenant-Slug
    MW->>R: request
    R->>R: search_path = tenant_{slug}; valida permiso/clearance en BD
```

La autorización se decide en cada ruta: el permiso y el nivel de clearance (RF-SEG-08) se
revalidan contra la base de datos en el momento del request (ADR-013), con los gates de
`orpycamcp_common.clearance` (`require_permission`, `require_actor_permission`,
`require_vetted_permission`). La misma comprobación (`enforce_permission`) vale para una ruta y
para una función de `<paquete>/api.py`.

## Comunicación entre paquetes — resumen

| Tipo | Mecanismo | Cuándo se usa |
|---|---|---|
| HTTP | API REST de la app | Operaciones de usuario que requieren respuesta inmediata |
| Llamada a función | `<paquete>/api.py` (argumentos por nombre, `tenant_slug` y actor explícitos) | Un paquete necesita algo de otro: bytes (`storage/api.py`, el único cliente del almacén), sello (`signature/api.py`), envío de correo (`notification/api.py`), días hábiles (`tenant/api.py`)… Un paquete solo puede importar el `api` de otro (`shared/tests/test_contrato_api.py`) |
| Asíncrona | Bus de eventos en PostgreSQL (`orpycamcp.{servicio}.events`) | Eventos de dominio consumidos por uno o más paquetes |

## Librería compartida — `orpycamcp_common`

Instalada en la imagen de la app (`pip install /shared`, build con contexto en la raíz del
repo). Lo que más de un paquete necesita se define una sola vez aquí; entre otros:

- **`audit.py`** — único punto de escritura de `public.audit_log`, con cadena de hash
  por tenant (ADR-008): `compute_hash`, `append`, `append_denial`, `verify_chain`.
- **`events.py`** — sobre canónico de eventos y su bus en PostgreSQL (ADR-010, ADR-049):
  `build_event`, `publish`, `emit`, `leer`, `ack`, `reclaim_stale`, `purgar`.
- **`database.py`** — un pool; `get_conn`, `get_vetted_conn`, `get_tenant_conn`,
  `acquire_tenant` para lo que corre fuera de una petición.
- **`clearance.py`** — los gates de permiso: `require_permission`,
  `require_actor_permission`, `require_vetted_permission`, `enforce_permission`.
- **`usuario.py`** — `UsuarioActualMiddleware`: el llamante, una vez por petición.

## Ver también

- [Pantallas del sistema](pantallas.md) — cómo el frontend consume esta arquitectura.
- [Multi-tenancy](multi-tenancy.md) — detalle de aislamiento por schema.
- [Decisiones de arquitectura (ADRs)](adrs.md) — el porqué de cada decisión aquí resumida.
