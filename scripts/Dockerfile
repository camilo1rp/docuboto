# OrpycaMCP — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
# Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
# Contacto: aurigadl@gmail.com
#
# Software libre: este archivo se distribuye bajo la Licencia Pública General
# Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
# conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
# SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.

# ── Imagen de los guiones de operación ──────────────────────────────────────
#
# Los guiones de `scripts/` (siembra, corpus, perfiles) necesitan `httpx` y
# `asyncpg`, y el host no los tiene ni debe tenerlos: la regla del proyecto es
# que todo corre dentro de Docker.
#
# **Por qué una imagen propia y no la de un servicio.** Reutilizar, por ejemplo,
# la de auth-service no cuesta nada hoy y ata los guiones de operación a las
# dependencias de otro: el día que ese servicio deje de necesitar `httpx`, el
# entorno de pruebas dejaría de poder reconstruirse y nada lo avisaría hasta que
# alguien lo intentara. Dos dependencias declaradas aquí valen más que un
# acoplamiento invisible.
#
# **Por qué los guiones corren DENTRO de la red.** No es una comodidad: sus
# valores por defecto ya son nombres internos (`postgres:5432`, `app:8000`),
# porque `seed_demo.py` habla con Postgres por asyncpg, y ninguno está publicado
# igual desde fuera.
#
# **Lo que esta imagen NO hace**: emitir certificados. `gen-user-cert.sh` corre
# en el HOST a propósito — la clave de la sub-CA de usuarios no se monta en
# ningún contenedor, y esa invariante la declara el propio script.
FROM python:3.11-slim

# Sin `requirements.lock` propio: son tres dependencias directas de una
# herramienta de desarrollo, no de un servicio desplegable. Se fijan exactas y
# en las MISMAS versiones que `services/docuboto/requirements.lock` (ADR-052 §4;
# el guardián `test_dependencias_fijadas_y_usadas.py` lo comprueba): el contexto
# de construcción es `scripts/` y no alcanza el lock para usarlo con `-c`.
# `argon2-cffi`: la siembra crea a sus personas con contraseña (ADR-048).
RUN pip install --no-cache-dir "httpx==0.28.1" "asyncpg==0.31.0" "argon2-cffi==23.1.0"

WORKDIR /repo

# El repo se monta `:ro` al invocar (ver `scripts/reset-entorno.sh`). Nada se
# copia dentro: los guiones cambian a menudo y una copia obligaría a reconstruir
# la imagen en cada edición — y, peor, dejaría correr una versión vieja sin que
# se notara.
ENTRYPOINT ["python"]
