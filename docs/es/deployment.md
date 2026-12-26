# Guía de Despliegue en Producción

> **IMPORTANTE**: Esta guía es un punto de partida. Consulte con especialistas en DevOps y seguridad de su institución antes de desplegar en producción.

## Tabla de contenidos

- [Requisitos previos](#requisitos-previos)
- [Configuración de infraestructura](#configuracion-de-infraestructura)
- [Secretos y variables de entorno](#secretos-y-variables-de-entorno)
- [Despliegue con Docker Compose](#despliegue-con-docker-compose)
- [Clustering y escalabilidad](#clustering-y-escalabilidad)
- [Respaldos y recuperación](#respaldos-y-recuperacion)
- [Actualización y vuelta atrás](#actualizacion-y-vuelta-atras)
- [Monitoreo y logs](#monitoreo-y-logs)
- [Seguridad](#seguridad)
- [Troubleshooting](#troubleshooting)

---

## Requisitos previos

### Hardware mínimo

Una sola cifra, para una entidad de **hasta 50 funcionarios** (ADR-053 §6):

**2 vCPU / 4 GB / 20 GB SSD**

más el disco del volumen `app-data` que pida el crecimiento del archivo (los bytes de
los anexos viven ahí, ADR-050) y el espacio en la nube S3 de la entidad para la réplica
y los sellos. Es la única
cifra de hardware de la documentación: cualquier otra es un error.

Un guardián (`shared/tests/test_hardware_figure.py`) suma los `deploy.resources.limits`
del perfil por defecto de `infra/docker-compose.prod.yml` y falla si exceden esta
cifra. **Hoy la exceden** (sin gateway ni worker desde ADR-047, ni Keycloak desde ADR-048, ni Redis desde ADR-049, ni almacén de objetos local desde ADR-050): la cifra es la meta del
rediseño (ADR-050), y el guardián está marcado como fallo esperado
estricto hasta que el manifiesto quepa. Cuando quepa, la marca se quita.

### Software

- Docker 24.0+
- Docker Compose 2.20+
- Linux (RHEL, Ubuntu, Debian). Kubernetes no está soportado todavía (ver [Opción 2](#opcion-2-kubernetes-no-soportado-todavia))
- Certificado TLS válido (Let's Encrypt gratuito o CA corporativa)
- Dominio DNS resuelto

### Conocimientos

- Administración de Linux/Docker
- Seguridad de redes (firewall, VPN)
- Bases de datos PostgreSQL
- Backup y recovery

---

## Configuración de infraestructura

### 1. Preparar el servidor

```bash
# Actualizar sistema operativo
sudo apt update && sudo apt upgrade -y

# Instalar Docker
curl -fsSL https://get.docker.com | sh
sudo usermod -aG docker $USER

# Instalar Docker Compose
sudo curl -L "https://github.com/docker/compose/releases/latest/download/docker-compose-$(uname -s)-$(uname -m)" -o /usr/local/bin/docker-compose
sudo chmod +x /usr/local/bin/docker-compose

# Crear directorio de datos (fuera del árbol del código)
sudo mkdir -p /srv/orpyca/{postgres,certs}
sudo chown $USER:$USER /srv/orpyca -R
```

### 2. Obtener certificados TLS

El servicio `edge` (nginx en contenedor, §4) monta `/etc/letsencrypt` del servidor en solo lectura y
necesita **un certificado por dominio**: `FRONTEND_HOSTNAME` y `API_PUBLIC_HOSTNAME`. Con Let's
Encrypt (gratuito, requiere el puerto 80 libre y los dos nombres
resolviendo al servidor), la **primera emisión** va con `--standalone` y **antes del primer `up`** (el
puerto 80 aún no lo ocupa nadie):

```bash
sudo apt install certbot
sudo certbot certonly --standalone -d app.yourdomain.com
sudo certbot certonly --standalone -d api.yourdomain.com
# Certificados en /etc/letsencrypt/live/<dominio>/{fullchain,privkey}.pem
```

Las **renovaciones** ya no pueden usar `--standalone` (el puerto 80 lo tiene `edge`): van por *webroot*
sobre `infra/certbot-www` (que `edge` sirve en `/.well-known/acme-challenge/`) y recargan nginx al
terminar:

```bash
mkdir -p infra/certbot-www
sudo certbot renew --webroot -w "$PWD/infra/certbot-www" \
  --deploy-hook "docker compose -f $PWD/infra/docker-compose.prod.yml --env-file $PWD/infra/.env exec edge nginx -s reload"
```

Con CA corporativa: deje `fullchain.pem` y `privkey.pem` de cada dominio en
`/etc/letsencrypt/live/<dominio>/` (o monte su propia ruta en el servicio `edge`).

### 3. Configurar firewall

```bash
# Asumir UFW en Ubuntu
sudo ufw default deny incoming
sudo ufw default allow outgoing

# Permitir SSH (CRÍTICO: no bloquee tu acceso)
sudo ufw allow ssh

# Permitir el proxy de entrada (servicio `edge`)
sudo ufw allow 80/tcp
sudo ufw allow 443/tcp

sudo ufw enable
```

> **Docker se salta ufw en los puertos que publica.** Un `ports:` en el compose abre el puerto
> en `iptables` por delante de las reglas de ufw, así que `ufw deny 5432` **no protege** un
> PostgreSQL publicado. La defensa real es no publicarlos: el manifiesto de producción publica
> **solo** `80` y `443`, y solo en el servicio `edge`; un guardián
> (`shared/tests/test_manifiesto_prod_seguro.py`) falla si cualquier otro servicio publica un
> puerto. Compruébelo desde fuera con `scripts/preflight-prod.sh`.

### 4. Entrada de producción: servicio `edge` (nginx en contenedor)

La entrada la hace el servicio `edge` de `infra/docker-compose.prod.yml` (ADR-033): nginx en
contenedor, **el único servicio con `ports:`** (`80:80`, `443:443`). No se instala nginx en el
servidor. La plantilla es `infra/nginx/orpyca.conf.template`; la imagen oficial sustituye
`${FRONTEND_HOSTNAME}` y `${API_PUBLIC_HOSTNAME}` al arrancar, así que **no hay
nada que copiar ni editar**: los dos dominios salen del mismo `infra/.env`.

Por qué en contenedor y no en el servidor:

- Con nginx en el servidor, la app vería como par a la IP del docker-proxy
  (ver `TRUSTED_PROXIES`, abajo).
- `edge` lleva los dos nombres públicos como **alias** en `orpycamcp-net`: dentro de la red el DNS
  de Docker los resuelve al propio `edge`, con certificado válido, sin *hairpin* NAT ni DNS externo.

Qué publica cada dominio:

| Dominio | Destino | Nota |
|---|---|---|
| `FRONTEND_HOSTNAME` | `frontend:3000` | HSTS; el resto de cabeceras las emite el SSR |
| `API_PUBLIC_HOSTNAME` | `app:8000` | `/metrics` responde 404; `/health/ready` solo desde el propio contenedor `edge` (`127.0.0.1`); sondeo: `docker exec <edge> wget --no-check-certificate -qO- --header 'Host: <API_PUBLIC_HOSTNAME>' https://127.0.0.1/health/ready`. La IP del gateway de la red (`172.20.0.1`) **no** se admite: es la que ve nginx para cualquier cliente de internet |

**Límite de tasa (ADR-047).** El cubo por IP vive en `edge` (`limit_req` de nginx, en memoria, sin
almacén externo), con los presupuestos que tenía el api-gateway retirado:

| Zona | Qué cubre | Límite por IP |
|---|---|---|
| `api_ip` | todo lo que entra | 1200/min (`20r/s`) |
| `login_ip` | `/api/v1/auth/login`, `/refresh` y `/password`, `/oauth/token`, y el `/login` del SSR | 20/min |
| `radicacion` | altas anónimas: `POST` a ventanilla/PQRS públicas, en el host del API y en el del frontend (`/api/v1/public/{entidad}/(ventanilla\|pqrs)` por el proxy BFF); un solo cubo para los dos | 5/min, solo `POST` |
| `cosecha_ip` | OAI-PMH y CMIS públicos | 30/min |

Al pasarse responde `429`. nginx no sabe quién es nadie y una oficina entera detrás de un NAT comparte
IP, así que la **cuota por persona** la pone la app (`UserRateLimitMiddleware`,
`RATE_LIMIT_PER_USER`, 120 peticiones por minuto por defecto; `429 rate_limit_exceeded` con
`Retry-After: 60`). La ventana vive en memoria del proceso. Una petición sin persona no cuenta
ahí: la cubre el cubo por IP.

El emisor de identidad (ADR-048) sale por `API_PUBLIC_HOSTNAME`: `/.well-known/openid-configuration`,
`/.well-known/jwks.json` y `/oauth/token`. Es lo que el proveedor PPI declara como emisor.

```bash
cd infra
docker compose -f docker-compose.prod.yml --env-file .env config -q   # valida el manifiesto
docker compose -f docker-compose.prod.yml --env-file .env up -d
docker compose -f docker-compose.prod.yml --env-file .env exec edge nginx -t
```

### IP verificada de la ventanilla pública (`TRUSTED_PROXIES`)

La constancia de autorización de la ventanilla (Ley 1581/2012, ADR-031) guarda la IP del cliente **solo si la app puede afirmarla**. `UsuarioActualMiddleware` la deriva una vez por petición recorriendo `X-Forwarded-For` **desde la derecha** y descartando los saltos de `TRUSTED_PROXIES`, y la deja en `request.state`; ningún dominio vuelve a leer `X-Forwarded-For`. Para que `ip_verificada` sea `true` en producción:

1. `TRUSTED_PROXIES` de la app debe incluir **la red del `edge` y la del frontend SSR** (los dos saltos que encadenan `X-Forwarded-For`: nginx usa `proxy_add_x_forwarded_for` y el SSR reenvía la IP del navegador). El valor por defecto del manifiesto es **`172.20.128.0/17`**: el `ip_range` de `orpycamcp-net` (la subred es `172.20.0.0/16`, pero los contenedores reciben IP solo de la mitad alta). Si falta alguna, la app ve como cliente al propio proxy: la constancia registra la IP del proxy, no la de la persona.

   **Por qué el gateway de la red (`172.20.0.1`) queda fuera.** nginx *añade* `$remote_addr` a lo que mande el cliente en `X-Forwarded-For`. Si `$remote_addr` llegara a ser `172.20.0.1` (un cliente IPv6 servido por el docker-proxy, o un proceso del propio servidor) y esa IP fuera de confianza, la app la saltaría y se quedaría con la entrada **forjada por el cliente**, que acabaría sellada en `audit_log` y en la constancia (ADR-031). Con el gateway de la red fuera del rango de confianza el resultado es *fail-closed*: se registra `172.20.0.1`, nunca una IP inventada. Un guardián (`test_trusted_proxies_excluye_el_gateway_de_la_red`) impide volver a un `/16`. Si cambia la subred de la red en el compose, cambie `TRUSTED_PROXIES` a la par.

   **IPv6.** Docker entrega los clientes IPv6 por su docker-proxy, que oculta la IP real (se vería `172.20.0.1`). Para conservarla active `"ip6tables": true` en `/etc/docker/daemon.json`; sin eso, la IP de un cliente IPv6 queda como `172.20.0.1` (no informa, pero no se puede forjar).
2. Con `TRUSTED_PROXIES` vacío (el valor por defecto) la cabecera se ignora y se usa la dirección del socket: es seguro, pero no informa.

**Importante:** la IP solo es fiable si el frontend es alcanzable **únicamente a través de `edge`**. Un puerto del SSR expuesto directamente (en desarrollo, `19300` con `XFF_DEPTH=1`) acepta un `X-Forwarded-For` forjado por el cliente y lo encadena como si fuera de confianza; en producción ningún servicio salvo `edge` publica puertos (guardián del manifiesto).

Si su `infra/.env` viene de una versión anterior y fija `TRUSTED_PROXIES=172.20.0.0/16`, **cámbielo** a `172.20.128.0/17` (o bórrelo): con el `/16` el gateway de la red vuelve a ser de confianza.

**La app se niega a arrancar si se lo deja así (ARC-B4).** Lo comprueba su `lifespan` (antes lo hacía el api-gateway). El manifiesto de producción define `APP_ENV=production` y `GATEWAY_RED_DOCKER_GATEWAY=172.20.0.1` (debe coincidir con `gateway:` de la red; un guardián lo vigila); si `TRUSTED_PROXIES` cubre esa IP el arranque termina con un error que lo explica. Si la variable estuviera vacía, la IP se deriva de la ruta por defecto del contenedor. **Solo en producción:** en desarrollo `docker-compose.yml` fija `172.16.0.0/12` (que sí la contiene) a propósito y no se comprueba.

Sin una IP útil la constancia dice `ip=null, ip_verificada=false` y **no se bloquea** la radicación.

### Política de tratamiento de datos de cada entidad

La ventanilla pública **no radica** hasta que la entidad publique su aviso de privacidad (409 `politica_no_publicada`): defina `politica_tratamiento_version`, `politica_tratamiento_url` y/o `politica_tratamiento_texto` en `/admin/parametros` (administrador nivel 3). Parta de la [plantilla](politica-tratamiento-plantilla.md). `./scripts/verificar-ventanilla.sh <slug>` sale ≠ 0 si falta (`SIN POLITICA`).

---

## Secretos y variables de entorno

### ¡CRÍTICO! Manejo seguro de secretos

**NUNCA** commitee `.env` a Git. Cada entorno debe tener secretos diferentes.

```bash
# 1. Crear archivo .env en el servidor (local, no trackeado)
cd /srv/orpyca
cp infra/.env.example .env

# 2. Generar contraseñas fuertes
openssl rand -base64 32  # PostgreSQL password
openssl rand -base64 32  # IDENTITY_KEY_ENCRYPTION_KEY

# 3. Editar .env con valores reales
nano .env
```

### Variables requeridas

| Variable | Descripción | Ejemplo |
|---|---|---|
| `DB_USER` | Usuario PostgreSQL | `orpycamcp_prod` |
| `DB_PASSWORD` | Contraseña PostgreSQL (32+ caracteres) | `<openssl rand -base64 32>` |
| `MINIO_ENDPOINT` | Endpoint S3 de la nube de la entidad, `host:puerto` sin esquema (ADR-050; el prefijo `MINIO_` es el contrato del cliente S3) | `objectstorage.sa-bogota-1.example:443` |
| `MINIO_ACCESS_KEY` / `MINIO_SECRET_KEY` | Credencial S3 de la entidad, con la política `infra/politica-s3-app.json`. **La app no arranca sin ellas** | la que emita el proveedor |
| `MINIO_USE_SSL` | `true` contra la nube de la entidad | `true` |
| `IDENTITY_KEY_ENCRYPTION_KEY` | KEK (base64 de 32 bytes) que sella las claves privadas con que la app firma sus JWT (ADR-048). **La app no arranca sin ella**; perderla obliga a rotar la clave de firma y cierra todas las sesiones | `<openssl rand -base64 32>` |
| `ORPYCA_REGISTRY` / `ORPYCA_VERSION` | Registro de imágenes y versión a desplegar (un tag `X.Y.Z`; nunca `latest`). **Obligatorias** (`:?`) en `docker-compose.prod.yml`; `release-<versión>.yml` ya no las usa porque fija cada imagen por digest | `ghcr.io/camilo1rp/docuboto` / `1.0.0` |
| `FRONTEND_HOSTNAME` | FQDN público del frontend SSR (define `ORIGIN`) | `app.yourdomain.com` |
| `API_PUBLIC_HOSTNAME` | FQDN público de la API (la app, detrás de `edge`). `https://${API_PUBLIC_HOSTNAME}` es el `iss` de los JWT (`IDENTITY_ISSUER`) | `api.yourdomain.com` |
| `SIGNATURE_SECRET` | Clave HMAC del sellado de firma (E06). Aleatoria, rotar. **El servicio no arranca sin ella** | `<openssl rand -base64 32>` |
| `WEBHOOK_SECRET_KEK` | KEK (base64 de 32 bytes) que cifra en reposo el secreto HMAC de los webhooks. **La app no arranca sin ella**; distinta de las demás KEK | `<openssl rand -base64 32>` |
| `INTELLIGENCE_CREDENTIAL_KEK` | KEK (base64 de 32 bytes) que sella la clave de seudónimo y la de retorno de inteligencia. **`init_tenant.py` no da de alta una entidad sin ella**, con o sin el fragmento intelligence (ADR-053 §5) | `<openssl rand -base64 32>` |
| `SMTP_HOST` | Host SMTP | `smtp.gmail.com` |
| `SMTP_PASSWORD` | Contraseña o token de aplicación SMTP | `app-specific-password` |

**No hay tokens internos que generar (ADR-047).** Las llamadas entre dominios son llamadas a
función dentro de un proceso: ya no existen `X-Internal-Token`, los `*_INTERNAL_TOKEN`, los
`*_SERVICE_URL`, `IDENTITY_SIGNING_SECRET`, `AUTH_CACHE_MAC_SECRET` ni
`KEYCLOAK_API_GATEWAY_SECRET`; tampoco, desde ADR-048, `KEYCLOAK_HOSTNAME`,
`KEYCLOAK_ADMIN_USER`, `KEYCLOAK_ADMIN_PASSWORD` ni `KEYCLOAK_AUTH_SERVICE_SECRET`. Si su `infra/.env` viene de una versión anterior, bórrelas: nadie
las lee. Los nombres de las demás variables no cambian; la app las lee todas desde
`docuboto/config.py`. Desde ADR-050 tampoco existen `MINIO_ROOT_USER` ni `MINIO_ROOT_PASSWORD`:
no hay almacén local.

### Almacén S3 de la entidad (ADR-050)

Producción no despliega almacén de objetos propio: una copia en el mismo disco no protege de
perderlo. Los bytes de trabajo viven en el volumen `app-data`; la réplica de cada blob
(`orpycamcp-{slug}-blobs`, versionado) y el archivo sellado (`orpycamcp-{slug}-sealed`, Object
Lock en modo COMPLIANCE) van a la nube S3 de la entidad (Oracle Cloud en Bogotá por defecto,
cualquier S3 compatible).

1. Cree en el proveedor una credencial con la política `infra/politica-s3-app.json`: lee,
   escribe, fija retención y legal hold sobre `orpycamcp-*-blobs` y `orpycamcp-*-sealed`; niega
   `BypassGovernanceRetention` sobre `-sealed` y cualquier cambio de política o de configuración
   de Object Lock de un bucket. `backup.sh` y `restore.sh` usan la misma credencial.
2. Defina en `infra/.env` `MINIO_ENDPOINT`, `MINIO_ACCESS_KEY`, `MINIO_SECRET_KEY` y
   `MINIO_USE_SSL=true` con los datos de ese S3 (`MINIO_REGION` es opcional).
   `docker-compose.prod.yml` no arranca sin ellas (`:?`).
3. **Los buckets `-sealed` pueden tener que crearse desde la consola del proveedor.** La app crea
   los buckets que faltan y pide el `-sealed` con Object Lock, pero su política le niega
   `PutBucketObjectLockConfiguration`, y hay proveedores que solo habilitan Object Lock por esa
   vía. Si `orpycamcp-<slug>-sealed` no queda con Object Lock, créelo desde la consola **con
   Object Lock habilitado** antes de cerrar el primer expediente. Un `-sealed` sin Object Lock
   hace fallar el sellado (`ObjectLockNotEnabledError`): la app no sella sobre una garantía
   falsa y el sello se queda `pending`.

Compruébelo contra el endpoint con
`aws s3api get-object-lock-configuration --bucket orpycamcp-<slug>-sealed`: debe responder
`"ObjectLockEnabled": "Enabled"`.

### Variables de la app (opcionales)

| Variable | Por defecto | Qué hace |
|---|---|---|
| `HEAVY_JOBS_CONCURRENCY` | `1` | Plazas para el trabajo pesado (veraPDF, migración de formato, renovación LTA, cola `worker` de `trabajo_fuera`). Comparten el mismo semáforo dentro del proceso; súbalo solo si la máquina tiene CPU de sobra |
| `RATE_LIMIT_PER_USER` | `120` | Peticiones por persona y minuto (§4, límite de tasa) |
| `FORMAT_MIGRATION_ENABLED` | `true` en los manifiestos | Bucle de migración de formatos obsoletos; corre en la app (antes en el contenedor `worker`) |
| `BLOB_REPLICA_ENABLED` | `true` en los manifiestos | Bucle que replica cada blob al bucket versionado `orpycamcp-{slug}-blobs` (ADR-050). Intervalo `BLOB_REPLICA_INTERVAL_SECONDS` (60), tanda `BLOB_REPLICA_BATCH_SIZE` (200) |
| `FIXITY_CHECK_ENABLED` | `true` en los manifiestos | Verificación periódica de fixity de los blobs, su réplica y los objetos sellados, por entidad según su plan de preservación (`FIXITY_DEFAULT_PERIOD_DAYS`, 7, sin plan). Mira cada `FIXITY_CHECK_INTERVAL_SECONDS` (3600) a quién le toca |
| `OVERDUE_SCAN_ENABLED` | `false` | Aviso periódico por correo de pasos vencidos, cada `OVERDUE_SCAN_INTERVAL_SECONDS` (3600). Antes de encenderlo, ver «Encender el aviso de vencidos» |
| `TRUSTED_PROXIES` | `172.20.128.0/17` en prod | Saltos que pueden escribir `X-Forwarded-For` (ver arriba); lo lee la app |

### Variables que impiden el arranque si faltan

Tres secretos tenían **valor por defecto funcional** en el código, publicado en un
repositorio AGPL: `SIGNATURE_SECRET` valía `change-me-in-production` y las
credenciales del almacén de objetos eran las de desarrollo que aparecen en el propio
`CLAUDE.md`. Un despliegue que se olvidara de definirlos **no fallaba**: arrancaba
y firmaba —o guardaba los anexos oficiales— con una clave que cualquiera puede
leer en GitHub.

Ahora el default es cadena vacía **y** el arranque lo comprueba: la app se niega a
servir sin `SIGNATURE_SECRET`,
`MINIO_ACCESS_KEY` y `MINIO_SECRET_KEY`. También se rechaza el valor de ejemplo
(`change-me-in-production` y similares), por si alguien copia el `.env.example`
sin tocarlo. El mensaje de error nombra la variable, nunca el valor recibido.

**`ALTCHA_HMAC_KEY` (C16, ADR-038) es obligatoria**: clave (≥ 32 bytes; `openssl rand -hex 32`) con la que la app firma los retos antirrobots de la ventanilla pública anónima. El manifiesto de producción la exige (`${ALTCHA_HMAC_KEY:?}`) y la app **no arranca** sin ella o con menos de 32 bytes. Nunca llega al navegador; rotarla solo invalida los retos vivos (≤ `ALTCHA_TTL_SEGUNDOS`, 300 por omisión). `ALTCHA_MAXNUMBER` (100000) acota el costo del cliente. Cada reto se consume una vez en la tabla `altcha_usados` de la entidad (ADR-049): reutilizarlo da `409 antirrobots_usado`, y si no se puede anotar el consumo la ventanilla responde `503 antirrobots_no_disponible` (fail-closed: sin esa fila no se garantiza el uso único).

Si además se usa la ingesta de correo (E19), `EMAIL_ENCRYPTION_KEY` es
obligatoria: con ella se cifran en reposo las credenciales de los buzones. Ya no
hay variables `IMAP_*` — cada buzón se configura desde `/admin/correo` y vive en
`email_cuenta`. Para el sondeo automático, `EMAIL_SONDEO_TENANT_SLUG` declara
**a qué entidad pertenecen los buzones que sondea el proceso**; sin ella el
sondeo no arranca aunque `EMAIL_SONDEO_ENABLED` esté activo.

### CORS

`CORS_ALLOW_ORIGINS` está **vacío por defecto y el middleware no se instala**. No
es una regresión: el frontend habla con la API **desde el servidor** (SSR), no
desde el navegador, así que el despliegue típico no necesita CORS. Solo hay que
declararlo para una integración de terceros o un SPA en otro dominio:

```bash
CORS_ALLOW_ORIGINS=https://sgd.entidad.gov.co,https://portal.entidad.gov.co
```

> El comodín `*` se acepta pero **desactiva las credenciales**. La configuración
> anterior era `allow_origins=["*"]` **junto con** `allow_credentials=True`, en
> duro: con credenciales, Starlette no puede responder `*` y refleja el `Origin`
> recibido — cualquier página de internet podía llamar a la API con las
> credenciales del visitante.

### Particiones del registro de auditoría

`public.audit_log` está declarado particionado por mes desde su primera migración,
pero la tarea que crea las particiones no existía: todo se acumulaba en
`audit_log_default`. Además de la lentitud, la trampa se cierra con el tiempo —
PostgreSQL **rechaza** crear una partición cuyo rango solape con filas que ya están
en el default.

La migración `005_audit_partition_job.sql` instala `ensure_audit_partitions(n)` y la
ejecuta una vez. Prográmala mensualmente:

```bash
# Crea (y endurece) las particiones de los próximos 3 meses. Idempotente.
docker compose -f infra/docker-compose.prod.yml run --rm --no-deps \
    -v "$PWD/scripts:/scripts:ro" app \
    python /scripts/audit_partitions.py --meses 3

# Para la supervisión: 0 si están al día, 1 si falta la del mes siguiente.
... python /scripts/audit_partitions.py --verificar
```

Se adelanta varios meses a propósito: si el cron falla en silencio, hay margen
antes de que los asientos vuelvan a caer en la partición por defecto.

**El fallo del cron se ve sin leer ningún log.** `GET /health/ready` de la app
aplica la misma lógica de `--verificar` (¿existe la partición del mes siguiente?) en
solo lectura y con el rol de la aplicación: si falta, responde **200** con
`"degraded": ["audit_particiones"]` y `"audit_particiones": "degraded"` (es una alerta
de operación, no saca la app del balanceador); si no puede consultar, `unknown`
y no acusa. Alerta sobre ese campo en la supervisión que ya tengas.

### Verificación diaria de la cadena de auditoría

`verify_chain` solo corría bajo demanda (`GET /api/v1/audit/verify`) o al restaurar.
Prográmala **diaria**, con el módulo que usan también `backup.sh` y `restore.sh`:

```bash
# Sale con 0 si TODAS las cadenas son íntegras y ninguna retrocedió respecto al último
# ancla; con 1 si hay una rotura, un retroceso o un ancla ilegible. Solo LEE.
docker compose -f infra/docker-compose.prod.yml run --rm --no-deps -T \
    -e "DATABASE_URL=postgresql+asyncpg://${DB_USER}:${DB_PASSWORD}@postgres:5432/${DB_NAME}" \
    app python -m auth.ops.verify_audit_chains \
    --anclas - < /srv/orpyca/backups/anclas-auditoria.tsv
```

Recorre `public.tenants`, todo `tenant_slug` presente en `audit_log` (incluido el
`__system__`) y los del ancla; por cada uno recalcula la cadena, exige que el conteo no
baje y que el hash del asiento anclado no cambie. **`backup.sh` lo invoca antes de
anclar y no ancla si falla** (fail-closed: sellar una cadena ya rota como «extremo de
confianza» es peor que no anclar), **pero el respaldo se completa**: se cifra, se sella
con `verificacion_auditoria=FALLIDA` y el script sale con código **3** al final (la
supervisión debe alertar con 3 y con 4; un `.PARCIAL` en claro por esta causa ya no
existe). `audit_log` solo admite anexar (Ley 594/2000), así que una rotura histórica no
se repara: el responsable la **declara** en una línea base
(`BACKUP_AUDIT_ROTURAS_DECLARADAS=/srv/orpyca/backups/roturas-declaradas.tsv`, líneas
`ROTURA<TAB>slug<TAB>id<TAB>nota` aprobadas por acta) y solo una rotura NUEVA, un
retroceso o un cambio del hash anclado vuelven a fallar. Si la retención del almacén no
se pudo leer por completo, el sello lleva `retencion_capturada_completa=NO` y el script
sale con **4**; `restore.sh` rechaza ese respaldo salvo
`RESTORE_ACEPTAR_RETENCION_INCOMPLETA=1`. `restore.sh` lo reutiliza en lugar del heredoc anterior. En desarrollo,
`BACKUP_AUDIT_EXCLUIR_PREFIJOS="itest"` deja fuera los tenants desechables que dejaron
los tests de integración (el registro es append-only y no se pueden borrar); **no lo
definas en producción**.

> El histórico que ya está en `audit_log_default` **no se mueve**. Reescribir filas
> de un registro append-only con cadena de hash es tocar la base probatoria de todo
> el archivo, y ordenar lo viejo no lo compensa. La función arranca en el primer mes
> que no solape: el default se congela y deja de crecer.

### Identidad (ADR-048)

La app emite la identidad: no hay proveedor externo que levantar.

- **Personas.** `POST /api/v1/auth/login` con usuario, contraseña (argon2id) y entidad; access JWT
  ES256 de 15 min y un refresh opaco que rota en cada uso, con 30 min de inactividad y 12 h como
  máximo. Presentar un refresh ya usado revoca la sesión entera. Política: 12 caracteres como
  mínimo, sin repetir las últimas 5, bloqueo de 15 min tras 5 intentos fallidos (`PASSWORD_*`,
  `LOGIN_*`).
- **Emisor.** `IDENTITY_ISSUER` es el `iss` de todo token y la base del descubrimiento OIDC; el
  manifiesto lo fija a `https://${API_PUBLIC_HOSTNAME}`. Las claves de firma viven en
  `public.auth_jwt_keys`, selladas con `IDENTITY_KEY_ENCRYPTION_KEY`; la primera se crea sola.
- **Rotar la clave de firma** sin cortar sesiones: `docker compose exec app python -m
  auth.ops.rotate_jwt_key`. La anterior sigue publicada en la JWKS una hora (`JWT_KEY_OVERLAP_S`).
- **Primer usuario de la entidad.** No hay alta en el primer login: el primero se crea fuera de
  banda y queda ROOT:

  ```bash
  docker compose exec -e GRANT_ROOT_PASSWORD='<clave>' app \
    python -m auth.ops.grant_root --tenant <slug> --user <usuario> --create --email <correo>
  ```

  Los demás los crea un administrador (`POST /api/v1/auth/users` con `password`, o la pantalla de
  usuarios), que también restablece contraseñas con `PUT /api/v1/auth/users/{id}/password`.
- **Proveedor PPI.** Declara como emisor `https://${API_PUBLIC_HOSTNAME}`, con
  `jwks_uri = https://${API_PUBLIC_HOSTNAME}/.well-known/jwks.json`, audiencia la suya y
  `client_id = intelligence-<slug>`. La cuenta la crea `init_tenant.py`; no tiene secreto porque el
  token lo firma el propio proceso.

### Frontend SSR

El frontend (SvelteKit + adapter-node) corre en su **propio contenedor** detrás del
proxy reverso. El formulario de `/login` envía a la acción del SSR, que llama a la app por la red
interna; SvelteKit comprueba el origen del envío, así que necesita resolver bien el suyo:

- `ORIGIN=https://${FRONTEND_HOSTNAME}` (o `PROTOCOL_HEADER=x-forwarded-proto` +
  `HOST_HEADER=x-forwarded-host` si el proxy los inyecta).
- URL **pública** (navegador): `PUBLIC_API_URL`.
- URL **interna** (SSR → red Docker): `INTERNAL_API_URL`.
- `PORTAL_TENANT_SLUG`: la entidad de la instalación. Con ella el login no pide la entidad.

### Rotación de secretos

Cada 90 días (o según política corporativa):

```bash
# 1. Generar nueva contraseña
NEW_PASSWORD=$(openssl rand -base64 32)

# 2. Actualizar en PostgreSQL
docker compose exec postgres psql -U orpycamcp -c "ALTER USER orpycamcp PASSWORD '$NEW_PASSWORD';"

# 3. Actualizar .env y reiniciar servicios
sed -i "s/DB_PASSWORD=.*/DB_PASSWORD=$NEW_PASSWORD/" .env
docker compose restart app
```

### KEK de los secretos de webhooks (rotación)

El secreto HMAC con el que la app firma cada entrega de webhook se guarda
**cifrado** (AES-256-GCM; AAD `tenant:{slug}:webhook:{id}:secret`) con `WEBHOOK_SECRET_KEK`, que
vive en el entorno de la app y **nunca en la base**. Es el mismo esquema que la custodia de la
firma personal (`orpycamcp_common.kek`). Respáldala con la misma disciplina que el resto de KEK:
**si se pierde, los secretos son irrecuperables** y cada webhook con secreto hay que volver a
darlo de alta. Mientras una fila siga en claro o no descifre, **no se entrega** (fail-closed).

Rotación sin pérdida (conviven v1 y v2 durante la transición):

```bash
# 1. Añadir la KEK nueva al llavero y activarla; reiniciar app.
#    WEBHOOK_SECRET_KEKS='{"2":"<openssl rand -base64 32>"}'
#    WEBHOOK_SECRET_KEK_ACTIVE_VERSION=2
# 2. Re-envolver todos los secretos a la KEK activa (todos los tenants).
docker compose -f infra/docker-compose.prod.yml run --rm --no-deps \
  app python -m notification.ops.rewrap_webhook_secrets --dry-run
docker compose -f infra/docker-compose.prod.yml run --rm --no-deps \
  app python -m notification.ops.rewrap_webhook_secrets
# 3. Verificar: una versión con conteo 0 es retirable (retirarla es manual).
docker compose -f infra/docker-compose.prod.yml run --rm --no-deps \
  app python -m notification.ops.rewrap_webhook_secrets --verify
```

Cada fila se re-cifra con nonce nuevo y round-trip antes de persistir y deja el asiento
`notification.webhook.secret_rewrapped` (solo versiones, nunca el secreto). Idempotente y
reanudable: si falla a medias, volver a ejecutarlo recoge el remanente.

---

## Despliegue con Docker Compose

### Qué contenedores corren (ADR-047)

Docuboto es **un proceso**: el contenedor `app` (imagen `infra/Dockerfile.app`) sirve toda la API,
con los nueve paquetes de dominio en el mismo `FastAPI`, y corre en el mismo proceso los consumidores
de eventos y los bucles de fondo (migración de formato, renovación LTA, colas de `trabajo_fuera`). La
imagen lleva JRE, veraPDF y Ghostscript para la validación PDF/A. Ya no hay `api-gateway`, ni
contenedor `worker` (`infra/Dockerfile.worker` se retiró), ni perfil `split`, ni pila E2E.

| Contenedor | Producción (`infra/docker-compose.prod.yml`) | Desarrollo (`docker-compose.yml`) |
|---|---|---|
| `migrate-docuboto` | sí, de un solo uso (imagen `app`) | sí, de un solo uso |
| `postgres` | sí | sí (`127.0.0.1:15432`) |
| `minio` (RustFS) | no: la nube S3 de la entidad (ADR-050) | sí (`19900`) |
| `app` | sí | sí (`127.0.0.1:19000`) |
| `frontend` | sí | sí (`19300`) |
| `edge` (nginx) | sí, el único con `ports:` | no |
| `mailpit` | no | opcional (perfil propio) |

**La meta de ADR-047 —cuatro contenedores: `app`, `postgres`, `edge`, `frontend`— se cumple en
producción.** Keycloak salió con ADR-048, Redis con ADR-049 (los eventos viven en PostgreSQL) y el
almacén de objetos local con ADR-050: los archivos de trabajo viven en el volumen `app-data`
(montado en `/data` del contenedor `app`), y la réplica y el archivo sellado van a la nube S3 de la
entidad, fuera de la máquina (ver «Almacén S3 de la entidad»). En desarrollo y en CI, RustFS
sigue haciendo de ese S3.

### Usando docker-compose.prod.yml

```bash
# 1. Clonar repositorio
git clone https://github.com/camilo1rp/docuboto.git /srv/orpyca
cd /srv/orpyca && git checkout 1.0.0

# 2. Crear estructura de directorios
mkdir -p infra/certs infra/logs

# 3. Configurar variables de entorno
cp infra/.env.example infra/.env
nano infra/.env  # Editar con valores reales

# 4. Levantar stack
cd infra
docker compose -f docker-compose.prod.yml up -d

# 5. Verificar estado
docker compose ps
docker compose logs -f app

# 6. Crear la entidad y su primer usuario (ver «Identidad»)
#    El script corre DESDE EL HOST, no dentro de un contenedor, y toma los tres
#    argumentos por posición: <slug> <nombre> <código>.
cd ..
COMPOSE_FILE=infra/docker-compose.prod.yml ENV_FILE=infra/.env \
  ./scripts/init-tenant.sh mi-institucion "Mi Institución" MIST
docker compose -f infra/docker-compose.prod.yml exec -e GRANT_ROOT_PASSWORD='<clave>' app \
  python -m auth.ops.grant_root --tenant mi-institucion --user admin --create
```

**Una instalación, una entidad (ADR-047 §3).** `public.tenants` es la fila de configuración de la
entidad de la instalación: no tiene estados de ciclo de vida (`status`, `provisioning_status`), no
hay registro de entidades por HTTP ni veto de entidad suspendida. Se conserva el esquema
`tenant_{slug}`. Los buckets se nombran por entidad
(`orpycamcp-<slug>-blobs` y `orpycamcp-<slug>-sealed`, ADR-050). La cuenta de servicio de inteligencia la crea
`init_tenant.py` en `public.auth_service_accounts` (ADR-048).

**Certificado de firma personal.** Tras emitir offline el certificado de una persona con
`scripts/gen-user-cert.sh`, cárguelo dentro del contenedor (ya no hay ruta interna HTTP):

```bash
docker compose exec -T app python -m auth.ops.activar_certificado \
  --tenant <slug> --user-id <uuid> --cert - < user.crt
```

### Festivos de la entidad

El alta carga los festivos nacionales del año en curso y de los cuatro siguientes. Sin ellos los
plazos legales salen cortos. Una entidad creada antes de este cambio puede no tenerlos: compruébelo
**antes de radicar**, porque cargarlos después no corrige los vencimientos ya calculados.

```bash
# No debe salir ninguna línea. Se comprueba el año en curso y el siguiente en cada arranque.
docker compose logs app | grep "no tiene festivos cargados"
```

Si sale, cárguelos en **Administración → Parámetros** o vuelva a correr `init-tenant.sh` con los
mismos argumentos: es idempotente y solo toca los años sin festivos. Los días cívicos propios del
municipio se añaden a mano.

### Encender el aviso de vencidos

La primera barrida manda un correo por **cada** paso que ya esté vencido. Cuéntelos antes, con un
usuario que tenga `USUA_PERM_ADMIN`:

```bash
curl -s -X POST "https://<api>/api/v1/workflows/overdue/scan?dry_run=true" \
  -H "Authorization: Bearer $TOKEN"
# {"alerted":0,"would_alert":12}
```

Si el número es razonable, ponga `OVERDUE_SCAN_ENABLED=true` en `infra/.env` y recree `app`. Desde
ahí cada paso se avisa una sola vez.

### Verificación post-despliegue

```bash
# Revisar logs de cada servicio
docker compose logs -f postgres      # Errores de conexión
docker compose logs -f app           # Errores de la aplicación

# Probar health check (a través de Nginx si está configurado)
curl -k https://api.yourdomain.com/.well-known/openid-configuration

# Verificar que la nube S3 de la entidad responde y que `-sealed` tiene Object Lock
# (`s3.env`, modo 600: `AWS_ACCESS_KEY_ID` y `AWS_SECRET_ACCESS_KEY`; no van en `-e`)
docker run --rm --env-file s3.env amazon/aws-cli --endpoint-url "https://$MINIO_ENDPOINT" \
  s3api get-object-lock-configuration --bucket orpycamcp-<entidad>-sealed

# Verificar que los consumidores del bus no acumulan entregas sin confirmar
docker compose exec postgres psql -U "$DB_USER" -d "$DB_NAME" \
  -c "SELECT group_name, count(*) FROM tenant_<entidad>.evento_entregas WHERE confirmado_en IS NULL GROUP BY 1"
```

#### Las dos sondas: `/health` y `/health/ready`

La app expone **dos** rutas, y no son intercambiables:

| Ruta | Pregunta | Comprueba | Quién la consulta |
|---|---|---|---|
| `/health` | ¿Responde el proceso? | Nada | El `healthcheck` del contenedor |
| `/health/ready` | ¿Puede atender tráfico **ahora**? | Decide solo con la base de datos (los eventos también viven ahí, ADR-049); informa sin decidir almacén, SMTP, partición de `audit_log` del mes siguiente y cada consumidor de eventos con sus dead-letters pendientes | El balanceador / proxy reverso |

`/health` **no depende de nada a propósito**. Reiniciar la app porque
Postgres está caído no arregla Postgres: tira el trabajo en vuelo y suma una
tormenta de reinicios a un incidente en curso. `/health/ready` devuelve **503**
cuando la app no puede trabajar, que es la señal para que el balanceador
deje de mandarle peticiones **sin reiniciarla**.

Configure el proxy reverso para sacar del reparto a la app cuando
`/health/ready` responda 503; deje los reinicios a `/health`.

```bash
# Diagnóstico agregado (solo desde el propio contenedor edge, ver §4)
docker compose exec edge wget --no-check-certificate -qO- \
  --header "Host: $API_PUBLIC_HOSTNAME" https://127.0.0.1/health/ready
```

En `consumers`, el valor `reiniciando` de un consumidor significa que murió y
está reintentando: la app atiende peticiones, pero lo que ese consumidor hace
—repartir la correspondencia, enviar correos, sellar firmas, alimentar el
buscador— **no está ocurriendo**. Es motivo de revisión aunque la app figure
disponible.

Las sondas informan el estado con una palabra (`ok`, `error`, `unreachable`) y
nunca el detalle del fallo: son alcanzables sin autenticar y el texto de una
excepción de red incluye nombres y puertos internos. El motivo real está en el
log de la app.

---

## Clustering y escalabilidad

Para instituciones grandes (> 10,000 usuarios):

### Opción 1: Docker Swarm (simple)

```bash
# Inicializar cluster
docker swarm init
docker swarm join --token <TOKEN> manager-node-ip

# Desplegar stack
docker stack deploy -c docker-compose.prod.yml orpyca-mcp
```

### Identidad y `search_path` (ADR-044, ADR-047)

La identidad se resuelve **una vez por petición**: `UsuarioActualMiddleware` valida el JWT, deja la
persona en `request.state` y borra las cabeceras de identidad que mande el cliente (`X-User-Id`,
`X-Username`, `X-User-Roles`, `X-Canal`, `X-Tenant-Slug`; esta última la repone con el slug del
token). Sin saltos de red entre dominios no hay cabecera que firmar: la identidad firmada con nonce
(`IDENTITY_SIGNING_SECRET`, `X-Identity-Nonce`) se retiró con ADR-047, y con ella la dependencia dura
de un almacén externo para cada petición autenticada.

El `search_path` de cada conexión de tenant es **solo** el esquema `tenant_{slug}`. Las extensiones
(`pg_trgm`, `unaccent`) **deben vivir en `public`**; las crea
`migrations/global/010_extensions.sql`.

### Opción 2: Kubernetes (no soportado todavía)

**El repositorio no trae manifiestos de Kubernetes ni charts de Helm** (no hay `Chart.yaml` ni
`kustomization`), y la conversión automática desde Compose no se ha probado: `migrate-docuboto`,
las dependencias `service_completed_successfully` y los secretos por archivo no se traducen solos.
La vía soportada es Docker Compose (Opción 1) o Swarm. Si escala réplicas en cualquier orquestador,
**revise antes el estado en memoria**: la cuota por persona (`RATE_LIMIT_PER_USER`), el semáforo
de trabajo pesado (`HEAVY_JOBS_CONCURRENCY`) y otros cachés son por proceso, y los bucles de fondo
corren en cada réplica de `app`.

### Escalabilidad

Este manifiesto corre **una réplica** de `app` y de `frontend`. Con una entidad y unos 10–15
usuarios concurrentes, un proceso cubre la carga. La app abre **un pool** de
`DB_POOL_MAX_SIZE=10` conexiones, y es la única: la identidad la emite la propia app (ADR-048).
Queda margen para migraciones, respaldos y `psql`.

Con un proceso no se puede replicar solo el dominio que va lento (ADR-047); al volumen del cliente
objetivo no hace falta.

---

## Respaldos y recuperación

> **Los scripts existen y están probados.** `infra/backup.sh` y `infra/restore.sh`
> son ficheros ejecutables del repositorio, no fragmentos para copiar y pegar. La
> versión anterior de esta sección era un bloque de bash que **nunca se había
> ejecutado**: usaba el usuario de desarrollo, volcaba el almacén a una ruta que ningún
> contenedor monta con un cliente que esa imagen no trae, no llevaba
> `set -euo pipefail` —así que un volcado fallido producía un `.gz` vacío pero
> válido— y purgaba los respaldos de más de 30 días **pase lo que pase**. En cron,
> a las 2 de la mañana, eso es una rotación de respaldos vacíos con apariencia de
> normalidad. Y el procedimiento de recuperación hacía `docker compose down` y acto
> seguido `docker compose exec postgres`, sobre un contenedor que ya no existía.

### Respaldo

```bash
ENV_FILE=infra/.env BACKUP_DIR=/srv/orpyca/backups ./infra/backup.sh
```

Vuelca PostgreSQL (todos los schemas: `public` con la fila de la entidad y el
`audit_log`, más un `tenant_*` por institución), copia los **archivos** del volumen
`app-data` (`archivos.tar`; desde ADR-050 los bytes de cada anexo viven en disco, en
`{slug}/{aa}/{sha256}`) y espeja los buckets de la entidad en su nube (`-blobs` y
`-sealed`, con el mismo endpoint y la misma credencial que la app). Garantías que
conviene conocer porque cambian cómo se opera:

1. **El volcado se verifica antes de darse por bueno** (`pg_restore --list` parsea
   la cabecera y el índice completo). Un fichero truncado falla aquí, no seis meses
   después.
2. **La purga de respaldos antiguos solo ocurre si esa verificación pasó.** Un
   respaldo que no se puede leer no autoriza a borrar el anterior.
3. Un respaldo interrumpido se renombra a `*.PARCIAL` y **no** lleva el fichero
   sello `OK`. `restore.sh` se niega a usar un directorio sin ese sello.
4. **La cadena de auditoría se verifica antes de anclarse** (ver «Verificación diaria»):
   un respaldo con una cadena rota o retrocedida **falla** y no escribe ancla.
5. **La retención del almacén** (Object-Lock) se guarda por **cada versión** de cada
   objeto —instante exacto de `RetainUntilDate` y retención legal (`LegalHold`)— en
   `minio-retencion.tsv`.
6. **Los archivos tienen que estar completos**: el tar debe contener el directorio de
   cada entidad no dada de baja. Con la app caída o el volumen sin montar, el
   respaldo **falla** en vez de salir «correcto» sin bytes.

Formato `custom` (`-Fc`): ya viene comprimido, permite restauración selectiva y
paralela, y —lo que hace posible el punto 1— puede inspeccionarse sin restaurarlo.

En cron, redirigiendo a un log **que alguien mire**:

```bash
0 2 * * * ENV_FILE=/srv/orpyca/infra/.env /srv/orpyca/infra/backup.sh \
            >> /var/log/orpyca-backup.log 2>&1
```

### Paquete de secretos (ADR-053 §5)

El volcado y el almacén no sirven sin las claves que los leen: `infra/.env` (todas
las KEK; perder `SIGNING_KEY_ENCRYPTION_KEY` hace irrecuperables las claves
privadas de firma custodiadas) y `secrets/signing`, `secrets/tsa` y
`secrets/ca-users-public`. Esos secretos van en un **paquete sellado** con `gpg
--symmetric` (AES-256) y una contraseña que el operador guarda **fuera del
servidor**:

```bash
ENV_FILE=infra/.env BACKUP_DIR=/srv/orpyca/backups ./infra/seal-secrets.sh
```

Pide la contraseña dos veces (mínimo 16 caracteres) o la lee de
`SECRETS_PASSPHRASE_FILE`; escribe `secrets-<fecha>.tar.gpg` en
`$BACKUP_DIR/secrets/` y lo reabre antes de darlo por bueno. Un cron no puede
teclear una contraseña que no está en el servidor, así que **se sella a mano**: al
instalar y después de cada cambio de secretos (entidad nueva con su sello, TSA,
rotación de una KEK, cambio del `.env`).

Cada `backup.sh` copia el último paquete al respaldo (`secrets.tar.gpg`) y anota
`secretos=OK|AUSENTE|DESACTUALIZADO` en el sello. Si falta o algún secreto es más
nuevo que él, el respaldo se completa igual pero **sale con 6**. El ensayo semanal
falla si el último respaldo no lo lleva vigente; con `SECRETS_PASSPHRASE_FILE`
además lo abre y lo compara fichero a fichero con lo vivo.

Recuperarlo en un servidor nuevo, desde la raíz del proyecto:

```bash
gpg --pinentry-mode loopback --decrypt secrets-<fecha>.tar.gpg | tar -xf -
sha256sum -c MANIFEST && rm MANIFEST
```

### Restauración

```bash
RESTORE_OPERADOR="Nombre Apellido" ENV_FILE=infra/.env ./infra/restore.sh /srv/orpyca/backups/20260808_020000
```

`RESTORE_OPERADOR` es **obligatorio** (la persona que ejecuta la restauración; el script termina antes de confirmar o parar nada si falta): el acta `storage.restauracion` de `audit_log` se atribuye a `operador:<nombre>` y declara, por tenant, la **ventana de traza perdida** —el extremo de `audit_log` (conteo, id y hash del último asiento) se anota *antes* de `pg_restore` y se compara con el restaurado—. Restaurar un respaldo anterior al estado vivo suprime legalmente los asientos posteriores; el acta dice cuáles `(desde_id, hasta_id]` y cuántos.

Para las aplicaciones pero **deja en pie Postgres**, que es el destino del trabajo
(el almacén es la nube de la entidad, con el mismo endpoint que la app); los archivos del volumen `app-data` se reponen con un
contenedor de un solo uso. Exige confirmación escrita: restaurar destruye el estado
actual y es irreversible.

**El paso que convierte esto en una restauración probada** es el último: recalcula
la **cadena de hash del `audit_log`** por tenant y compara cada asiento con su
enlace anterior. Una base que arranca no prueba nada sobre la integridad de la
traza legal, que es justo lo que un archivo tiene que poder demostrar. Si la cadena
está rota, el script lo dice con el `id` del primer asiento afectado.

**La retención se repone y se cuenta (fail-closed).** Tras sincronizar los objetos,
`restore.sh` repone la retención por plazo y la retención legal de la versión actual
de cada objeto, y **termina con error** si queda sin reponer una sola retención vigente
o retención legal activa (objetos borrables con un mensaje verde es el defecto que esto
impide). Una retención ya vencida se deja como está. Las versiones **previas** con
retención no se pueden reponer (el espejo solo copia la versión actual): si alguna está
bajo **COMPLIANCE vigente**
la restauración **falla** —esa evidencia se perdería— salvo que el responsable la acepte
con `RESTORE_ACEPTAR_PERDIDA_VERSIONES=1` (y la anote en el acta). Como tras restaurar el
`version_id` de `seal_object` ya no corresponde a ningún objeto, el script
escribe `mapa-version-id-<fecha>.tsv` junto a los respaldos y **registra el acto**:
`auth.ops.registrar_restauracion` actualiza `seal_object.version_id` desde el
mapa y deja el asiento `storage.restauracion` (hash del mapa, recuentos y previas no
restauradas) en `audit_log`, en una sola transacción. Si ese paso falla, el script termina
con error: registra el acta a mano con el mapa antes de dar el sistema por bueno.

**Las versiones previas protegidas se respaldan y se restauran (B4).** Además del espejo,
`backup.sh` copia el contenido de cada versión **previa** con COMPLIANCE vigente o retención
legal a `minio-versiones/<bucket>/<sha256(clave+version)>` y la anota en
`minio-versiones.tsv` (fichero aparte: `minio-retencion.tsv` no cambia de formato); viaja
dentro del tar cifrado y el sello lleva `versiones_previas_capturadas=SI|NO` (**salida 5**
si no quedó completa). `restore.sh`, antes del `sync`, las sube de la más antigua a la más
reciente, verifica el sha256, repone la retención sobre el `VersionId` nuevo y sube con
`put-object` explícito la versión actual de esas claves; el mapa viejo→nuevo las incluye y
`registrar_restauracion` deja un evento PREMIS `REPLICA` (`motivo=restauracion`) por cada
objeto remapeado, en la misma transacción, con `hash_after` NULL y `detalle.fixity="no_verificada"`
(no relee el objeto restaurado: no declara una medición que no hizo). Si la versión actual de una
clave era un delete marker, el respaldo lo declara (`MARCADOR`) y la restauración repone el borrado;
una clave del respaldo con `..`, ruta absoluta o caracteres de control se rechaza. `RESTORE_ACEPTAR_PERDIDA_VERSIONES=1` queda solo
para respaldos anteriores a esto o sellados con `versiones_previas_capturadas=NO`.
`verify_audit_chains` sale **2** si no hay nada que verificar (filtro vacío o sin tenants):
`--permitir-objetivo-vacio` es solo para una instalación nueva y los scripts no lo pasan.

**Fail-closed (B7).** `restore.sh` termina con error —y deja los servicios parados— si
`pg_restore` falla por cualquier motivo: solo se admite el error inocuo de las PK heredadas de las
particiones de `audit_log` («cannot drop inherited constraint»), y **solo si** el código de salida es
exactamente 1, hay al menos una de esas PK y la línea final `errors ignored on restore: N` declara
N igual a ese número (cualquier otro código, o un N mayor —errores sin línea propia—, es fallo); una
salida ≠ 0 *sin* líneas `pg_restore: error:` (contenedor caído, OOM) no se toma por inocua. **Antes de
parar servicios y de `pg_restore`** (pre-vuelo) crea o comprueba cada bucket protegido con
`get-object-lock-configuration` y exige `Enabled`; si no (el bucket existía sin bloqueo y eso no se
puede habilitar a posteriori), **aborta sin haber parado ni restaurado nada**: «no se ha tocado ningún
dato» es cierto. `backup.sh` ya
no se traga un fallo al listar los buckets, y exige que `archivos.tar` contenga el
directorio de cada entidad registrada en `public.tenants`; con el volumen sin leer el
respaldo **falla** en vez de salir «correcto» sin archivos. `restore.sh` repone el volumen
`app-data` desde `archivos.tar` con un contenedor de un solo uso de la imagen `app`
(la app está parada) y se niega a seguir si el respaldo no lo trae. Ambos scripts hablan con
`MINIO_ENDPOINT` (el esquema sale de `MINIO_USE_SSL`; `S3_ENDPOINT` lo sobrescribe) y usan
`amazon/aws-cli` por tag y digest (`S3_CLI_IMAGEN` lo sobrescribe).

Dos cosas que no son evidentes:

- Los objetos bajo **Object-Lock en modo COMPLIANCE no se borran** aunque el
  respaldo no los contenga, ni por root, hasta que venza su retención. Es lo
  correcto: la inmutabilidad del sello está por encima de esta restauración.
- Tras restaurar, comprueba **un radicado con anexo: consúltalo y descárgalo**. Es
  la única prueba que ejercita la base y el almacén de objetos a la vez; con una
  sola de las dos, una restauración a medias parece completa.

### Ensayo de restauración

Un respaldo cuya restauración no se ha probado no es un respaldo: es un fichero.
El ciclo completo —volcar, destruir, restaurar, verificar la cadena— se ha
ejercitado contra contenedores reales, y la verificación se comprobó **por
mutación**: manipulando un asiento con el trigger de append-only desactivado, la
cadena se reporta rota y el script sale con código distinto de cero.

Repítelo en tu instalación al menos una vez, y después de cada actualización mayor.

---

## Actualización y vuelta atrás

### Lanzamientos (ADR-053 §3)

Una versión es un **tag de git `X.Y.Z`** (el primero, `1.0.0`). Empujar el tag
dispara `.github/workflows/release.yml`:

1. **CI completa** sobre el tag (`ci.yml`).
2. **Imágenes.** Construye cada imagen de `scripts/release.py plan` —la misma lista
   que `infra/docker-compose.build.yml`— con `ORPYCA_VERSION=<versión>` dentro, la
   escanea con Trivy (una CRÍTICA con corrección disponible detiene todo **antes** de
   subirla) y la publica en `ghcr.io/<propietario>/docuboto/<servicio>:<versión>`.
3. **`release-<versión>.yml`.** Copia de `infra/docker-compose.prod.yml` con cada
   imagen **fijada por digest** (`…:<versión>@sha256:…`), adjunta al Release de
   GitHub. No se despliega por SHA suelto ni por tag mutable.
4. **Despliegue**, un trabajo por instalación (ver abajo).

Sin minutos de Actions, `./scripts/ci-local.sh all` corre los mismos trabajos de
`ci.yml` en local (uv, Docker y Node 22) y deja un PASS/FAIL por trabajo en
`$TMPDIR/docuboto-ci-local/results.txt`. Es un espejo de `ci.yml`, no lo sustituye.

El manifiesto de producción **no construye**: cada servicio propio arranca de
`image: ${ORPYCA_REGISTRY}/<servicio>:${ORPYCA_VERSION}`, ambas obligatorias (`:?`).
Un guardián (`shared/tests/test_prod_inmutable.py`) impide reintroducir un `build:` o
`latest`; otro (`shared/tests/test_release.py`) exige que el manifiesto del lanzamiento
fije por digest todas las imágenes.

**Qué corre en esta alcaldía** es una consulta, no una suposición:

```bash
curl -s https://<dominio>/health            # {"status":"ok","service":"docuboto","version":"1.0.0"}
docker compose -f infra/docker-compose.prod.yml exec postgres \
  psql -U "$DB_USER" -d "$DB_NAME" -c \
  "SELECT version, applied_at FROM public.schema_version ORDER BY applied_at DESC LIMIT 1"
```

El migrador anota su versión en `public.schema_version` cada vez que corre.

Las imágenes de GHCR son privadas al publicarse: hágalas públicas (el código es AGPL)
o, en el servidor, `docker login ghcr.io` con un token de solo `read:packages`.

Sin registro, se construye en el propio servidor desde el tag con el override
`infra/docker-compose.build.yml`:

```bash
git checkout 1.0.0
export ORPYCA_REGISTRY=local ORPYCA_VERSION=1.0.0
docker compose -f infra/docker-compose.prod.yml -f infra/docker-compose.build.yml \
  build --build-arg ORPYCA_VERSION=1.0.0
```

### Migraciones al arrancar

Todo servicio con base de datos espera a `migrate-docuboto`: un contenedor de un solo
uso que corre `migrations/runner.py` con la conexión del propietario sobre la imagen
`app`, y el servicio solo arranca si terminó con éxito
(`service_completed_successfully`). Si la migración falla, la versión nueva no sirve
contra un esquema que no es el suyo.

**Una cadena (ADR-053).** Las migraciones viven en `services/docuboto/migrations/`:
`global/` va a `public` y `tenant/` a cada esquema `tenant_*`. Cada archivo lleva el
nombre de lo que crea (`210_radicados.sql`, `510_expedientes.sql`), corre en su propia
transacción y queda anotado en `public.schema_migrations` con la clave
`(schema_name, filename)`. Las cadenas que tenía cada servicio antes de ADR-053 están
archivadas, sin ejecutarse, en `docs/es/historia/esquema/`.

**El cerrojo (ADR-041).** El migrador y `scripts/init_tenant.py` se serializan con **un solo
cerrojo global** (`orpycamcp_common.migrations.cerrojo`, `pg_try_advisory_lock` sobre una constante fija, visible en
`pg_locks`). Quien no lo obtiene reintenta cada medio segundo hasta `MIGRATIONS_LOCK_TIMEOUT_S` (600 s por
defecto); vencido el plazo sale con un error legible («otra migración tiene el cerrojo desde hace N s (pid …)»), no
se cumple `service_completed_successfully` y **el servicio no arranca**. Repetir `up -d` o escalar réplicas es
seguro. Para verlas correr a mano **antes** de arrancar:
`docker compose -f infra/release-<versión>.yml run --rm --no-deps migrate-docuboto`.

**Desarrollo.** `docker-compose.yml` hace lo mismo: `docker compose up -d --build` construye las imágenes, corre
`migrate-docuboto` y solo entonces arranca cada servicio. El migrador reutiliza la imagen `orpycamcp/app:dev`
(`pull_policy: never`, sin `build:` propio). Para recrear la app con una imagen nueva (la forma con
`--no-deps` salta el migrador a propósito):

```bash
docker compose build app \
  && docker compose run --rm --no-deps migrate-docuboto \
  && DB_APP_USER=orpycamcp DB_APP_PASSWORD=orpycamcp docker compose up -d --no-build --no-deps app
```

Si el migrador falla, el `&&` no recrea la app. Recrear con la **misma** imagen
(`up -d --no-build --no-deps app`) no necesita migrar: el migrador ya la aplicó.

### Despliegue

El trabajo `deploy` de `release.yml` corre una vez por instalación: cada alcaldía es
un *environment* de GitHub (con sus secretos, y si se quiere, aprobación manual)
listado en la variable de repositorio `DEPLOY_TARGETS` (p. ej. `["silvania"]`). Por
SSH, con la clave del servidor fijada en `DEPLOY_KNOWN_HOSTS`:

1. deja el clon del servidor (`DEPLOY_PATH`) en el tag;
2. copia `release-<versión>.yml` a `infra/`;
3. corre `infra/deploy.sh <versión>`.

`infra/deploy.sh` hace, en este orden:

1. **Respaldo, bloqueante.** `infra/backup.sh`; cualquier salida distinta de 0
   —incluidas 3 a 6: cadena sin anclar, retención incompleta, paquete de secretos
   ausente o viejo— **detiene el despliegue** y deja la versión anterior.
2. `docker compose -f infra/release-<versión>.yml pull`.
3. `up -d`: `migrate-docuboto` corre primero y los servicios esperan a que termine
   bien.
4. Espera a que `/health` de `app` responda con **esa** versión y la anota en
   `infra/.deployed-version`.

El usuario SSH necesita Docker y escritura en `DEPLOY_PATH`, nada más; la clave es
exclusiva de este uso. A mano, en el servidor, es lo mismo:

```bash
cd /srv/orpyca && git fetch --tags && git checkout 1.0.0
gh release download 1.0.0 -p 'release-1.0.0.yml' -D infra/   # o cópielo del Release
./infra/deploy.sh 1.0.0
```

Después, compruebe: el login de un usuario real, un radicado con anexo (consultarlo
y **descargarlo**) y `GET /api/v1/audit/verify` de un tenant.

### Criterio de vuelta atrás

Vuelva atrás si falla el login, la descarga de un anexo o la verificación de la
cadena de auditoría. No espere a "ver si se estabiliza": el coste de volver crece
con cada radicado que entra. Volver es desplegar la versión anterior (su
`release-<versión>.yml` sigue en `infra/`):

```bash
cat infra/.deployed-version        # la que corre ahora
git checkout 1.0.0 && ./infra/deploy.sh 1.0.0
```

### Expandir, desplegar, contraer (ADR-053 §4)

Las migraciones no tienen `down`, y es deliberado: una bajada automática sobre datos
de archivo es más peligrosa que el fallo que intenta reparar. Volver el código sí
vuelve la instalación, **porque el esquema de un lanzamiento sigue sirviendo al
código del anterior**. Eso no se espera: se exige.

| Paso | Regla |
|---|---|
| Expandir | El esquema nuevo es compatible con el código anterior: tablas nuevas, columnas nuevas nulas o con `DEFAULT`, índices `CONCURRENTLY`. |
| Desplegar | El código nuevo escribe en lo nuevo y sigue leyendo lo viejo si falta. |
| Contraer | Solo en el **lanzamiento siguiente**, cuando ningún código lee lo viejo: se borran columnas y tablas en un archivo nuevo. |

Un lanzamiento es un tag `X.Y.Z` (el primero será `1.0.0`). El guardián
`shared/tests/test_expand_contract.py` toma como archivos del lanzamiento en curso
los de la cadena que el último tag no tiene, y falla si alguno:

- hace `DROP TABLE` o `DROP COLUMN` de algo creado en el mismo lanzamiento;
- hace `ALTER COLUMN … SET NOT NULL` sobre una columna creada en el mismo lanzamiento;
- añade una columna `NOT NULL` sin `DEFAULT` a una tabla que ya existía.

Además, **un archivo que ya salió en un tag no se edita**: el runner lo anotó por
nombre y no lo volverá a aplicar. El cambio va en un archivo nuevo. Lo que el
guardián no puede ver —si el código del lanzamiento anterior todavía lee la columna
que este borra— es parte de la revisión: se contrae solo lo que el código del
lanzamiento anterior ya dejó de leer.

Con la regla cumplida, la vuelta atrás es el bloque de arriba: apuntar a la versión
anterior. **El respaldo del paso 1 no es el mecanismo de reversión**, sino la
recuperación ante una catástrofe (servidor perdido, datos corrompidos); sigue
siendo obligatorio por eso.

---

## Monitoreo y logs

### Centralizando logs con ELK Stack

```yaml
# docker-compose.prod.yml — agregar servicios ELK
elasticsearch:
  image: docker.elastic.co/elasticsearch/elasticsearch:8.0.0
  environment:
    - discovery.type=single-node
  volumes:
    - elasticsearch-data:/usr/share/elasticsearch/data

logstash:
  image: docker.elastic.co/logstash/logstash:8.0.0
  volumes:
    - ./logstash.conf:/usr/share/logstash/pipeline/logstash.conf:ro

kibana:
  image: docker.elastic.co/kibana/kibana:8.0.0
  ports:
    - "5601:5601"  # Acceso a través de Nginx
```

### Métricas con Prometheus

La app expone **un** `GET /metrics` (formato de texto 0.0.4) en su puerto interno, `app:8000`
(ADR-047: antes eran cinco, uno por servicio). El exportador es propio
(`orpycamcp_common.metricas`, ADR-041): sin `prometheus_client`, **sin etiqueta de tenant ni de identidad** y con
medición perezosa (caché de `METRICS_TTL_SECONDS`, 30 s por defecto, plazo de 10 s).

| Familia | Señal | Significado |
|---|---|---|
| `orpycamcp_signal_measured{signal}` | todas | `1` = la última medición fue completa en todos los tenants; `0` = **no verificado** |
| `orpycamcp_signal_last_success_timestamp_seconds{signal}` | todas | epoch de la última medición completa |
| `orpycamcp_dlq_pending_events` | `dlq` | eventos pendientes en las dead-letter de workflow, signature y notification |
| `orpycamcp_dlq_oldest_pending_timestamp_seconds` | idem | el pendiente más antiguo (ausente si no hay) |
| `orpycamcp_seal_request_exhausted{artifact}` | `seal` | artefactos cuya petición de sello agotó los reintentos |
| `orpycamcp_audit_chain_breaks`, `_declared_breaks`, `_verification_ok`, `_last_verification_timestamp_seconds` | `audit_chain` | última corrida **completa** de `verify_audit_chains` |
| `orpycamcp_intelligence_sends`, `_barrier_denials`, `_fallbacks`, `_suspensions` | `intelligence` | envíos y negativas de la pasarela de inteligencia |

**«No verificado» no es 0.** Si la medición de una señal falla en cualquier tenant, se emite
`orpycamcp_signal_measured{signal="…"} 0` y **no se emite ninguna serie de valor** de esa señal; nunca una suma
parcial. Un `orpycamcp_dlq_pending_events 0` con `signal_measured 1` sí es un cero medido. Con réplicas, cada una
reporta el mismo estado de la base: agregar con `max()`, no con `sum()`.

**Cómo se protege.** La app responde **404** a toda petición a `/metrics` con `X-Forwarded-For`, `Forwarded` o
`X-Real-IP` (Prometheus no las manda; nginx sí) y el nginx de producción responde 404 a `/metrics` en el host de la
API. En producción la app no publica `ports:`: Prometheus debe unirse a `orpycamcp-net` y raspar `app:8000`. **Prometheus no forma parte del manifiesto
de esta versión**; si lo despliega, fije su imagen por tag **y digest** (`docker buildx imagetools inspect
<imagen>:<tag>`; nada de `:latest`) y no publique `ports:` de Prometheus ni de Grafana: acceda por un túnel o
un proxy interno autenticado, no abriendo el puerto al exterior.

```yaml
# prometheus.yml (fragmento)
scrape_configs:
  - job_name: orpycamcp
    metrics_path: /metrics
    scrape_interval: 60s
    static_configs:
      - targets:
          - app:8000
```

**La cadena de auditoría la mide el último job, no el scrape.** `orpycamcp_audit_chain_*` sale de
`public.audit_chain_runs`, donde `python -m auth.ops.verify_audit_chains` anota una fila por corrida (lo invocan
`backup.sh` con `--origen backup` y `restore.sh` con `--origen restore`). Una corrida acotada con `--slug` o
`--excluir-prefijo` se anota **parcial** y no cuenta. Para que haya señal aunque no haya respaldo, programe un cron
diario (desde el anfitrión, sin montar el repo en escritura):

```bash
# /etc/cron.d/orpyca-verificar-auditoria
30 3 * * * orpyca cd /srv/orpyca && docker compose -f infra/docker-compose.prod.yml run --rm --no-deps -T \
  app python -m auth.ops.verify_audit_chains --anclas - --origen cron < /srv/orpyca/backups/anclas-auditoria.tsv
```

(Sin `--emitir-ancla`: el cron solo verifica y anota; anclar sigue siendo cosa de `backup.sh`.)

Alertas de ejemplo (reglas de Prometheus):

```yaml
groups:
  - name: orpycamcp
    rules:
      - alert: SenalNoVerificada
        expr: orpycamcp_signal_measured == 0
        for: 15m
      - alert: DeadLetterConEventos
        expr: max(orpycamcp_dlq_pending_events) by (job, instance) > 0
        for: 1h
      - alert: SelloAgotado
        expr: sum(orpycamcp_seal_request_exhausted) > 0
      - alert: CadenaDeAuditoriaRota
        expr: orpycamcp_audit_chain_breaks > 0 or orpycamcp_audit_chain_verification_ok == 0
      - alert: VerificacionDeAuditoriaVencida
        expr: time() - orpycamcp_audit_chain_last_verification_timestamp_seconds > 26 * 3600
```

En **desarrollo** `audit_chain` saldrá no verificado o con roturas: los asientos `itest-*` que dejaron las pruebas
de integración no se pueden borrar (`audit_log` solo admite anexar) y excluirlos con `--excluir-prefijo` es, por
construcción, una corrida parcial.

### Alertas

Configurar alertas para:

- CPU/memoria > 80%
- Espacio en disco < 20%
- PostgreSQL retrasos de replicación
- SMTP delivery failures
- Tasa de errores HTTP > 5%

---

## Seguridad

### Checklist de seguridad previa al despliegue

> Lo que se puede verificar en el repositorio **ya tiene guardián** y corre en cada push
> (`shared/tests/test_manifiesto_prod_seguro.py`): el manifiesto de producción no publica
> `ports:` salvo `edge` (80 y 443), toda credencial es obligatoria
> (`${VAR:?}`) y sin valor por defecto, y las imágenes de terceros llevan **tag y digest** (`@sha256:`; un
> tag se puede mover en el registro, el digest no). `TRUSTED_PROXIES` no incluye el gateway de la red, la
> plantilla de nginx cubre los dos dominios y `infra/.env.example` contiene toda variable del manifiesto.
> Para actualizar una imagen: `docker buildx imagetools inspect <imagen>:<tag>`, copiar el `Digest` al
> manifiesto (y a `docker-compose.yml`, para que lo validado en desarrollo sea lo que va a producción) y
> correr el guardián.
> Lo que depende del **host** se comprueba, desde fuera del servidor, con
> `scripts/preflight-prod.sh <host-publico>` (TLS válido, HTTP redirige a HTTPS, puertos
> internos cerrados). Lo demás sigue siendo manual.

- [ ] Todos los servicios tienen TLS habilitado (`scripts/preflight-prod.sh`)
- [ ] PostgreSQL no es accesible externamente (manifiesto: guardián; host: `preflight-prod.sh`)
- [ ] Los buckets `-blobs` y `-sealed` de la nube de la entidad no son públicos, la credencial lleva `infra/politica-s3-app.json` y `-sealed` tiene Object Lock
- [ ] Los dos dominios tienen certificado válido y `edge` los sirve; `IDENTITY_KEY_ENCRYPTION_KEY` es propia de la instalación
- [ ] Solo `edge` publica puertos (80 y 443): Docker se salta ufw en los puertos publicados (manifiesto: guardián; host: `scripts/preflight-prod.sh`)
- [ ] `TRUSTED_PROXIES` sin el gateway de la red (`172.20.128.0/17`, no el `/16`)
- [ ] CORS configurado restringidamente
- [ ] Audit logging habilitado en PostgreSQL
- [ ] Backup diario con pruebas de recuperación
- [ ] Festivos de la entidad cargados para este año y el siguiente (ver «Festivos de la entidad»)
- [ ] Límite de tasa por IP en `edge` (`limit_req`) y `RATE_LIMIT_PER_USER` en la app
- [ ] Headers de seguridad (HSTS, X-Content-Type-Options, etc.)

### Cabeceras de seguridad en Nginx

Están en `infra/nginx/orpyca.conf.template` (servicio `edge`). Lo importante de esa plantilla no son las
cabeceras: son las tres cosas que dependen de `X-Forwarded-*` y fallan en silencio sin ellas — el
origen que SvelteKit comprueba en el formulario de login, la IP real que se sella en `audit_log` (registro con
valor probatorio) y el reparto del límite por IP. Lleva también `proxy_buffering off`,
sin el cual nginx vuelve a acumular en disco cada descarga que el sistema sirve por
trozos (anexos, ZIP de expediente, paquete de entrega).

**HSTS va en el proxy, no en la aplicación.** Es una promesa sobre el dominio entero
y quien puede hacerla es quien termina el TLS; el frontend SSR no la emite por eso
mismo — si la emitiera un despliegue servido por `http`, dejaría el dominio
inalcanzable durante un año. Las demás cabeceras (CSP, `nosniff`, `Referrer-Policy`,
`X-Frame-Options`, `Permissions-Policy`) **las emite el propio SSR**: no las
dupliques en nginx, porque `add_header` no sustituye la del backend y dos valores
distintos de la misma cabecera dan un comportamiento que depende del navegador.

### Auditoría de seguridad

`docker scan` está **retirado** del CLI de Docker. El pipeline escanea con
[Trivy](https://trivy.dev) cada imagen propia en el trabajo `images` de `release.yml`, **antes** de
publicarla: falla con una vulnerabilidad `CRITICAL` que tenga corrección disponible
(`--ignore-unfixed`), así que una imagen vulnerable no llega al registro. A mano, con
la versión (nunca `latest`):

```bash
trivy image --severity CRITICAL --ignore-unfixed "$ORPYCA_REGISTRY/app:$ORPYCA_VERSION"
trivy image --severity CRITICAL --ignore-unfixed postgres:15-bookworm
```

Las dependencias se auditan aparte (`dependency-audit`: `pip-audit` sobre cada
`requirements*.lock`, fail-closed, en el programado semanal y en cada merge request;
`npm-audit`: `npm audit --omit=dev --audit-level=high` sobre el frontend, en cada
pipeline). Ninguno de los dos se salta en silencio: un informe ausente o corrupto es
un fallo, y una vulnerabilidad con corrección disponible también.

---

## Troubleshooting

### Los servicios no inician

```bash
# 1. Verificar logs
docker compose logs postgres
docker compose logs app

# 2. Comprobar variables de entorno
docker compose config | grep -A 5 "environment"

# 3. Verificar conectividad de red
docker network ls
docker network inspect orpycamcp-net
```

### PostgreSQL rechaza conexiones

```bash
# Verificar autenticación
docker compose exec postgres psql -U orpycamcp -d orpycamcp_db -c "SELECT version();"

# Resetear contraseña si es necesario
docker compose exec postgres psql -U postgres -c \
  "ALTER USER orpycamcp PASSWORD 'new-password';"
```

### El almacén S3 de la entidad no responde o no sella

Producción no tiene almacén propio: las comprobaciones se hacen con `aws-cli` desde un
contenedor efímero contra `MINIO_ENDPOINT`, con la credencial de la app en un fichero de
entorno (`s3.env`, modo 600: `AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY`; no van en `-e`).

```bash
alias s3orp='docker run --rm --env-file s3.env amazon/aws-cli --endpoint-url "https://$MINIO_ENDPOINT"'

# Listar buckets
s3orp s3 ls

# ¿El bucket sellado tiene Object Lock?
s3orp s3api get-object-lock-configuration --bucket orpycamcp-<entidad>-sealed
```

Un sello que no pasa de `pending` (`GET /api/v1/expedientes/{id}/seals`, `last_error`) suele
ser un `-sealed` sin Object Lock o una credencial sin la política. **El bloqueo solo se puede
habilitar al crear el bucket**, y la credencial de la app no puede hacerlo después
(`PutBucketObjectLockConfiguration` está denegado): créelo desde la consola del proveedor con
Object Lock habilitado.

> **No borre un bucket `-sealed` para «recrearlo limpio».** Sus objetos están bajo retención
> en modo COMPLIANCE: no se pueden borrar ni reescribir, y si lo consigue es que el almacén
> no está aplicando la garantía que el manifiesto afirma.

### Alto uso de memoria

```bash
# Reducir buffer_pool_size en PostgreSQL
docker compose down
# Editar docker-compose.prod.yml
sed -i 's/-c shared_buffers=256MB/-c shared_buffers=128MB/' docker-compose.prod.yml
docker compose up -d postgres
```

---

## Siguientes pasos

1. **Integrar con tu PKI corporativa** — usar certificados firmados internamente
2. **Implementar SSO corporativo** — federación SAML/OIDC con Entra ID, Okta, etc.
3. **Configurar respaldo en nube** — AWS S3, GCS, o Azure Blob Storage
4. **Implementar recuperación ante desastres** — replicación a un segundo sitio
5. **Entrenar al equipo** — cómo operacionalizar OrpycaMCP

---

**Preguntas?** Contacte a: aurigadl@gmail.com
