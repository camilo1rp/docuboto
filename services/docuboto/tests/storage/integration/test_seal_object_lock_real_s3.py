# OrpycaMCP — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
# Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
# Contacto: aurigadl@gmail.com
#
# Software libre: este archivo se distribuye bajo la Licencia Pública General
# Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
# conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
# SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.

"""El sellado (`storage.core.cloud`, ADR-050 §1) contra un almacén S3 REAL.

Un doble en memoria solo prueba lo que nosotros afirmamos sobre el almacén. Esta
batería prueba lo que el almacén HACE con `seal_blob`, `check_sealed`,
`set_sealed_legal_hold` y `delete_sealed`: que un objeto sellado en COMPLIANCE no se
borra antes de tiempo ni con la credencial raíz, que la retención no se acorta, que
el legal hold congela y que lo que el almacén reporta al releer es lo que se pidió.

Por qué importa, por gravedad de los modos de fallo de un motor:

1. **Rechaza la orden** — inocuo: el sellado falla ruidosamente y el sello queda
   `pending` a la vista.
2. **Acepta y no cumple** — catastrófico. Le pasó a SeaweedFS: `PutObjectRetention`
   con `Mode=COMPLIANCE` devolvía 200 y el `DeleteObject` seguía funcionando. El
   manifiesto firmado del sello **afirmaría** una protección que no existe.
3. **Cumple pero reporta que no cumple** — no destruye nada, rompe la verificación:
   la fixity devolvería el sello a `pending` sin motivo.

Marco normativo: Acuerdo AGN 001/2024, art. 4.3.2.4 P1 — los expedientes
electrónicos no pueden ser «modificados, eliminados o reemplazados». La firma y la
huella cubren *modificados* y *reemplazados*; el verbo *eliminados* solo lo cierra
el almacén.

CÓMO SE USA
-----------
Doble gate, y el segundo es propio: `RUN_INTEGRATION=1` (el del tier) **y**
`RUN_S3_SEAL=1`. Esto exige un almacén S3 en pie, y **borra objetos a propósito**.
En CI lo corre el job `storage-seal-real`; en local, `./scripts/ci-local.sh seal`
(levanta un RustFS desechable y lo borra al terminar).

Los objetos quedan bajo COMPLIANCE unos días: el almacén tiene que ser desechable.
"""

from __future__ import annotations

import hashlib
import os
import urllib.parse
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from miniopy_async import Minio, S3Error  # type: ignore[attr-defined]
from miniopy_async.objectlockconfig import COMPLIANCE  # type: ignore[attr-defined]
from miniopy_async.retention import Retention  # type: ignore[attr-defined]

from storage.core import blobs, cloud
from storage.core.minio_client import (
    ObjectLockNotEnabledError,
    RetencionNoVerificadaError,
    ensure_object_lock_bucket,
    verificar_retencion_aplicada,
)

pytestmark = pytest.mark.asyncio

# Allowlist fail-closed del HOST del endpoint, espejo de la del DSN en `conftest.py`:
# este fichero BORRA objetos a propósito, así que un `MINIO_ENDPOINT` heredado de
# staging apuntaría la batería contra el almacén de una entidad real. Se abre con
# `INTEGRATION_S3_HOSTS` solo si el host es de verdad desechable.
_DEFAULT_S3_HOSTS = frozenset({"minio", "localhost", "127.0.0.1", "rustfs"})


def _allowed_s3_hosts() -> frozenset[str]:
    override = os.environ.get("INTEGRATION_S3_HOSTS")
    if override:
        return frozenset(h.strip() for h in override.split(",") if h.strip())
    return _DEFAULT_S3_HOSTS


def _endpoint() -> str:
    endpoint = os.environ.get("MINIO_ENDPOINT", "")
    if not endpoint:
        raise RuntimeError(
            "MINIO_ENDPOINT no está definida: esta batería exige un almacén S3 real. "
            "No tiene valor por defecto a propósito."
        )
    host = urllib.parse.urlparse(f"//{endpoint}").hostname
    permitidos = _allowed_s3_hosts()
    if host not in permitidos:
        raise RuntimeError(
            f"MINIO_ENDPOINT apunta al host {host!r}, fuera de la allowlist "
            f"{sorted(permitidos)}: esta batería borra objetos a propósito y jamás "
            "debe correr contra un almacén que no sea desechable. Si lo es, exporta "
            "INTEGRATION_S3_HOSTS."
        )
    return endpoint


def cliente_raiz() -> Minio:
    """Cliente con la credencial RAÍZ del almacén, y eso es deliberado.

    La diferencia entre GOVERNANCE y COMPLIANCE es quién puede levantar la retención:
    en GOVERNANCE, quien tenga privilegios; en COMPLIANCE, nadie — ni el root. Con una
    credencial limitada, un motor con solo GOVERNANCE pasaría la batería.
    """
    return Minio(
        _endpoint(),
        access_key=os.environ.get("MINIO_ACCESS_KEY", "orpycamcp"),
        secret_key=os.environ.get("MINIO_SECRET_KEY", "orpycamcp_dev"),
        secure=os.environ.get("MINIO_SECURE", "false").lower() == "true",
        # No todos los motores usan la región de AWS: sin esto, uno con región propia
        # rechaza la firma y parecería reprobar el sellado sin haberlo probado.
        region=os.environ.get("MINIO_REGION") or None,
    )


@pytest.fixture(scope="module")
def gate():
    if os.environ.get("RUN_S3_SEAL") != "1":
        if os.environ.get("RUN_INTEGRATION") == "1" and os.environ.get("CI"):
            # AREA-13-01: en CI, un tier de integración que llega aquí sin
            # `RUN_S3_SEAL` NO puede saltarse en silencio: la batería del sellado
            # contra S3 real es la condición de adopción del motor. La corre el job
            # `storage-seal-real`; `test-integration` la excluye con `--ignore`.
            pytest.fail(
                "CI con RUN_INTEGRATION=1 pero sin RUN_S3_SEAL=1: la batería del "
                "sellado no puede saltarse en CI (job `storage-seal-real`)."
            )
        pytest.skip("exige RUN_S3_SEAL=1 y un almacén S3 real (ver el docstring)")


@pytest.fixture
async def s3(gate, monkeypatch: pytest.MonkeyPatch):
    """`cloud` contra el almacén real, con un slug nuevo por prueba.

    Sin limpieza: los objetos quedan bajo COMPLIANCE y no se pueden borrar; el almacén
    de la batería es desechable."""
    c = cliente_raiz()
    monkeypatch.setattr(cloud, "get_minio", lambda: c)
    slug = f"itest{uuid.uuid4().hex[:8]}"
    try:
        yield c, slug
    finally:
        # Sin cerrar la sesión aiohttp, la corrida denuncia sesiones abiertas y ese
        # ruido es caro justo donde hay que leer el fallo real de un motor.
        await c.close_session()


def _dias(n: int) -> datetime:
    return datetime.now(tz=UTC) + timedelta(days=n)


async def _sellar(slug: str, datos: bytes, **kwargs) -> tuple[str, str]:
    sha = await blobs.put(datos, slug=slug)
    version = await cloud.seal_blob(sha, slug=slug, **kwargs)
    assert version, "sin version_id no hay sellado: la retención se ancla a una versión"
    return sha, version


async def _retencion(c: Minio, slug: str, sha: str, version: str):
    return await c.get_object_retention(cloud.sealed_bucket(slug), sha, version_id=version)


# ---------------------------------------------------------------------------
# 1. El bucket nace bloqueado — y el control NEGATIVO, que es el que importa
# ---------------------------------------------------------------------------


async def test_el_bucket_sellado_nace_bloqueado_y_el_guard_rechaza_el_que_no(s3) -> None:
    """`ensure_object_lock_bucket` decide por EXCEPCIÓN: si el motor contestara 200 con
    una configuración vacía sobre un bucket sin lock, `seal_blob` sellaría en un bucket
    corriente, en silencio."""
    c, slug = s3
    await _sellar(slug, b"indice", retain_until=_dias(2), mode=COMPLIANCE, legal_hold=False)
    assert await c.get_object_lock_config(cloud.sealed_bucket(slug)) is not None

    # CONTROL NEGATIVO: un bucket sin Object Lock lo rechaza el guard.
    plano = f"itest-plano-{uuid.uuid4().hex[:8]}"
    await c.make_bucket(plano)
    with pytest.raises(ObjectLockNotEnabledError):
        await ensure_object_lock_bucket(c, plano)


# ---------------------------------------------------------------------------
# 2. La mutación central: borrar lo sellado antes de tiempo DEBE fallar
# ---------------------------------------------------------------------------


async def test_el_objeto_sellado_no_se_borra_antes_de_tiempo_ni_por_root(s3) -> None:
    """El verbo «eliminados» del art. 4.3.2.4 P1, comprobado por mutación con
    `delete_sealed`, que borra versión a versión con la credencial raíz.

    Se verifica leyendo los BYTES después del intento, no el código de error: un motor
    podría responder 403 y haber borrado igual."""
    c, slug = s3
    datos = b"indice electronico firmado"
    sha, version = await _sellar(slug, datos, retain_until=_dias(2), mode=COMPLIANCE, legal_hold=False)

    with pytest.raises(S3Error):
        await cloud.delete_sealed(sha, slug=slug)

    respuesta = await c.get_object(cloud.sealed_bucket(slug), sha, version_id=version)
    assert hashlib.sha256(await respuesta.read()).hexdigest() == sha, (
        "el manifiesto afirmaría una protección que el almacén no aplica: el objeto "
        "sellado cambió o desapareció"
    )
    assert (await cloud.check_sealed(sha, slug=slug, size=len(datos))).status == "ok"


# ---------------------------------------------------------------------------
# 3. La retención solo se extiende
# ---------------------------------------------------------------------------


async def test_la_retencion_compliance_no_se_acorta(s3) -> None:
    """Si el motor admitiera acortarla, la renovación de series de conservación total
    sería una puerta para liberar lo sellado."""
    c, slug = s3
    hasta = _dias(5)
    sha, version = await _sellar(slug, b"acta", retain_until=hasta, mode=COMPLIANCE, legal_hold=False)

    with pytest.raises(S3Error):
        await c.set_object_retention(
            cloud.sealed_bucket(slug), sha, Retention(COMPLIANCE, hasta - timedelta(days=2)),
            version_id=version,
        )
    assert (await _retencion(c, slug, sha, version)).retain_until_date.date() == hasta.date()


async def test_sellar_otra_vez_extiende_y_nunca_acorta(s3) -> None:
    """El mismo documento sellado por dos hechos es UN objeto (clave = sha256): un
    segundo sello con fecha anterior no la acorta y con fecha posterior la extiende,
    sin crear otra versión."""
    c, slug = s3
    hasta = _dias(5)
    sha, version = await _sellar(slug, b"anexo", retain_until=hasta, mode=COMPLIANCE, legal_hold=False)

    misma = await cloud.seal_blob(sha, slug=slug, retain_until=_dias(2), mode=COMPLIANCE, legal_hold=False)
    assert misma == version, "un segundo sello no crea otra versión del mismo blob"
    assert (await _retencion(c, slug, sha, version)).retain_until_date.date() == hasta.date()

    nuevo = _dias(40)
    assert await cloud.seal_blob(sha, slug=slug, retain_until=nuevo, mode=COMPLIANCE, legal_hold=False) == version
    assert (await _retencion(c, slug, sha, version)).retain_until_date.date() == nuevo.date(), (
        "el motor aceptó extender la retención y no la guardó"
    )
    versiones = [
        o async for o in c.list_objects(cloud.sealed_bucket(slug), prefix=sha, include_version=True)
    ]
    assert len(versiones) == 1


# ---------------------------------------------------------------------------
# 4. Lo que el almacén reporta coincide con lo que se pidió
# ---------------------------------------------------------------------------


async def test_la_relectura_confirma_lo_pedido_y_detecta_lo_que_no(s3) -> None:
    """`seal_blob` relee antes de volver. Aquí, contra el motor real: el modo y la
    fecha reportados son los pedidos, y la misma relectura levanta
    `RetencionNoVerificadaError` si se le pide confirmar una fecha que el almacén no
    tiene (control negativo: un verificador que siempre aprueba no verifica nada)."""
    c, slug = s3
    hasta = _dias(3)
    sha, version = await _sellar(slug, b"manifiesto", retain_until=hasta, mode=COMPLIANCE, legal_hold=False)

    leida = await _retencion(c, slug, sha, version)
    assert leida is not None and leida.mode == COMPLIANCE
    assert leida.retain_until_date.date() == hasta.date()

    with pytest.raises(RetencionNoVerificadaError):
        await verificar_retencion_aplicada(
            c, cloud.sealed_bucket(slug), sha,
            version_id=version, modo_esperado=COMPLIANCE, hasta_esperado=_dias(30),
        )


# ---------------------------------------------------------------------------
# 5. Legal hold
# ---------------------------------------------------------------------------


async def test_el_legal_hold_bloquea_el_borrado_y_al_quitarlo_se_borra(s3) -> None:
    """Retención diferida (fondo acumulado en valoración): sin fecha, solo el hold
    protege. Y CONTROL POSITIVO: liberado el hold, `delete_sealed` SÍ borra; sin esto,
    un motor que rechaza todos los borrados pasaría sin tener legal hold alguno."""
    c, slug = s3
    datos = b"fondo acumulado"
    sha, _ = await _sellar(slug, datos, retain_until=None, mode=COMPLIANCE, legal_hold=True)
    assert (await cloud.check_sealed(sha, slug=slug, size=len(datos))).status == "ok"

    with pytest.raises(S3Error):
        await cloud.delete_sealed(sha, slug=slug)

    await cloud.set_sealed_legal_hold(sha, slug=slug, on=False)
    comprobado = await cloud.check_sealed(sha, slug=slug, size=len(datos))
    assert comprobado.status == "mismatch", "sin retención ni hold, el objeto ya no está sellado"

    assert await cloud.delete_sealed(sha, slug=slug) == 1
    assert (await cloud.check_sealed(sha, slug=slug, size=len(datos))).status == "missing"


async def test_el_hold_sobre_una_retencion_no_la_suelta_al_quitarse(s3) -> None:
    """Un hold fijado y levantado (ADR-043) no toca la retención por fecha: el objeto
    sigue imborrable."""
    c, slug = s3
    sha, version = await _sellar(slug, b"litigio", retain_until=_dias(2), mode=COMPLIANCE, legal_hold=False)

    await cloud.set_sealed_legal_hold(sha, slug=slug, on=True)
    assert await c.is_object_legal_hold_enabled(cloud.sealed_bucket(slug), sha, version_id=version)
    await cloud.set_sealed_legal_hold(sha, slug=slug, on=False)
    assert not await c.is_object_legal_hold_enabled(cloud.sealed_bucket(slug), sha, version_id=version)

    with pytest.raises(S3Error):
        await cloud.delete_sealed(sha, slug=slug)


async def test_hold_primero_y_la_fecha_despues_sigue_retenido(s3) -> None:
    """La valoración de un fondo acumulado fija la fecha de un sello diferido: el objeto
    escrito SOLO con hold admite COMPLIANCE por primera vez más tarde, y al quitar el
    hold la retención sola basta. Si el motor rechazara fijarla sobre una versión con
    hold, la valoración no podría proteger nada."""
    c, slug = s3
    sha, version = await _sellar(slug, b"valoracion CT", retain_until=None, mode=COMPLIANCE, legal_hold=True)

    hasta = _dias(3)
    assert await cloud.seal_blob(sha, slug=slug, retain_until=hasta, mode=COMPLIANCE, legal_hold=False) == version
    leida = await _retencion(c, slug, sha, version)
    assert leida is not None and leida.mode == COMPLIANCE
    assert leida.retain_until_date.date() == hasta.date()

    await cloud.set_sealed_legal_hold(sha, slug=slug, on=False)
    with pytest.raises(S3Error):
        await cloud.delete_sealed(sha, slug=slug)
