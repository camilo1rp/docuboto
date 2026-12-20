# OrpycaMCP — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
# Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
# Contacto: aurigadl@gmail.com
#
# Software libre: este archivo se distribuye bajo la Licencia Pública General
# Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
# conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
# SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.

"""Guardianes de `.github/workflows/` sobre la imagen, el escáner y la batería del sellado (AREA-08-12, AREA-13-01, AREA-13-13).

* **RustFS joven** (AREA-08-12): su compatibilidad on-disk con MinIO está en
  preview. Cambiar el tag de `image: rustfs/rustfs` en un compose sin correr la
  batería del sellado (Object Lock) contra S3 real es el riesgo. El trabajo
  `storage-seal-real` de `ci.yml` debe correr cuando cambian los compose (lo decide
  `compose-changed`), en cada tag, usar la versión de RustFS del compose de
  desarrollo fijada por digest y exportar `RUN_S3_SEAL=1`. Producción no despliega
  almacén propio: el S3 es la nube de la entidad (ADR-050 §1).
* **Escaneo de imágenes** (AREA-13-13): `images` de `release.yml` escanea con trivy
  (CRITICAL, con corrección disponible, exit-code 1) ANTES de cada push.
* **Sin `docker scan`** (retirado del CLI) en la documentación de despliegue.
"""

from __future__ import annotations

import re

from tests._compose import (
    CI_WORKFLOW,
    COMPOSE_DEV,
    COMPOSE_PROD,
    RAIZ,
    RELEASE_WORKFLOW,
    guion,
    job,
    servicios,
)


def _job() -> dict:
    return job(CI_WORKFLOW, "storage-seal-real")


def _imagenes_rustfs(ruta) -> list[str]:
    return [s["image"] for s in servicios(ruta).values() if "rustfs/rustfs" in str(s.get("image", ""))]


def test_el_job_seal_corre_cuando_cambian_los_compose() -> None:
    script = guion(job(CI_WORKFLOW, "compose-changed"))
    assert "'docker-compose*.yml'" in script, "compose-changed no mira docker-compose*.yml"
    assert "infra/docker-compose.prod.yml" in script, "compose-changed no mira el compose de producción"
    assert _job()["needs"] == "compose-changed"
    assert "needs.compose-changed.outputs.changed == 'true'" in _job()["if"]


def test_el_job_seal_activa_la_bateria_real() -> None:
    v = _job()["env"]
    assert v["RUN_S3_SEAL"] == "1" and v["RUN_INTEGRATION"] == "1"
    assert "test_seal_object_lock_real_s3.py" in guion(_job())
    assert "startsWith(github.ref, 'refs/tags/')" in _job()["if"], "en un tag, la batería no puede ser opcional"


def test_el_job_seal_prueba_la_version_de_desarrollo_fijada_por_digest() -> None:
    en_ci = _job()["services"]["rustfs"]["image"]
    assert "@sha256:" in en_ci, f"storage-seal-real debe fijar RustFS por digest: {en_ci!r}"
    [dev] = _imagenes_rustfs(COMPOSE_DEV)
    assert en_ci.split("@")[0] == dev.split("@")[0], f"CI prueba {en_ci} y desarrollo usa {dev}"


def test_produccion_no_despliega_almacen_propio() -> None:
    """ADR-050 §1: el almacén S3 es la nube de la entidad. Uno en la misma máquina no
    protege de perderla, así que el manifiesto de producción no lo declara."""
    assert not _imagenes_rustfs(COMPOSE_PROD)
    entorno = servicios(COMPOSE_PROD)["app"]["environment"]
    assert str(entorno["MINIO_ENDPOINT"]).startswith("${MINIO_ENDPOINT:?")
    assert str(entorno["BLOB_REPLICA_ENABLED"]) == "true"


def test_las_imagenes_se_escanean_antes_de_publicarse() -> None:
    script = guion(job(RELEASE_WORKFLOW, "images"))
    assert "trivy image" in script
    assert "--exit-code 1" in script and "--severity CRITICAL" in script and "--ignore-unfixed" in script
    # El escaneo va antes del push de CADA imagen, dentro del bucle.
    pos_escaneo = script.index('escanear "$imagen"')
    pos_push = script.index('docker push "$imagen"')
    assert pos_escaneo < pos_push, "la imagen debe escanearse ANTES de subirse"


def test_la_documentacion_no_recomienda_docker_scan() -> None:
    texto = (RAIZ / "docs" / "es" / "deployment.md").read_text(encoding="utf-8")
    comandos = [l for l in texto.splitlines() if re.match(r"\s*docker scan\b", l)]
    assert not comandos, f"`docker scan` está retirado del CLI de Docker: {comandos}"
