# OrpycaMCP — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
# Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
# Contacto: aurigadl@gmail.com
#
# Software libre: este archivo se distribuye bajo la Licencia Pública General
# Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
# conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
# SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.

"""La única puerta de los demás dominios al almacén (ADR-047 §1).

Sustituye a los cinco clientes HTTP que archive, document, signature y knowledge
tenían contra el mismo proceso. Cada función hace lo que hacía la ruta interna que
reemplaza, sin cabeceras: el tenant y el actor llegan como argumentos y la
autorización de la persona ya la decidió quien llama (con su propia comprobación en
la BD). Lo que el llamante sabía distinguir por código HTTP llega ahora como
excepción de este módulo o como el mismo `*Outcome` que ya consumía.

Las funciones de resultado (`protect_*`, `renew_retention`) y las best-effort
(`record_event`, `get_file_hashes`, `read_signed_*`) nunca lanzan: un fallo inesperado del almacén era un 500 que el
cliente leía como transitorio, y así sigue.
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any

import asyncpg
from orpycamcp_common.database import get_pool
from pydantic import ValidationError

from docuboto.config import storage as settings
from storage.core import blobs
from storage.core.constants import SYSTEM_RECONCILER_ID
from storage.repositories.file_repository import FileRepository
from storage.repositories.preservacion_repository import PreservacionRepository
from storage.schemas.preservacion import (
    EventoInternalCreate,
    EventoResponse,
    ExportZipCreate,
    FijarRetencionRequest,
    HoldFijarRequest,
    HoldLevantarRequest,
    RetentionMixin,
    canonicalize_expediente_id,
)
from storage.schemas.storage import (
    FileResponse,
    PurgaDisposicionRequest,
    PurgaHuerfanosRequest,
)
from storage.services.legal_hold_service import (
    HoldActorRequeridoError,
    HoldMotivoNoCoincideError,
    HoldNoEncontradoError,
    HoldYaLevantadoError,
    LegalHoldService,
    PreservationDisabledError,
)
from storage.services.pdfa_ingest_service import PdfaNonConformantError
from storage.services.render.factory import get_document_renderer
from storage.services.retention_policy import InvalidRetentionError
from storage.services.storage_service import (
    PurgaHuerfano,
    StorageService,
    UnsupportedFormatError,
)

logger = logging.getLogger(__name__)

__all__ = [
    "RETENCION_DIFERIDA",
    "ExportZipStream",
    "FileProvenance",
    "FileStream",
    "FileUnavailable",
    "PurgaHuerfano",
    "RenderFailedError",
    "RenderUnavailableError",
    "RenderedDocument",
    "StorageError",
    "StorageExportError",
    "StorageLegalHoldError",
    "StoragePurgeError",
    "StoredFile",
    "UploadedFile",
]

_CHUNK_SIZE = 65536

RETENCION_DIFERIDA = "valoracion_pendiente"


@asynccontextmanager
async def _tenant_conn() -> AsyncIterator[asyncpg.Connection]:
    """Conexión del pool del proceso. Los repositorios fijan el `search_path` del
    tenant en cada método; aquí solo se devuelve neutro, como hacía `get_db_conn`."""
    async with get_pool().acquire() as conn:
        try:
            yield conn
        finally:
            await conn.execute("SET search_path = public")


# ── Errores y tipos de valor ─────────────────────────────────────────────────


class StorageError(Exception):
    """El almacén no pudo completar la operación pedida."""


class StoragePurgeError(StorageError):
    """El borrado físico no se completó: los bytes SIGUEN EXISTIENDO.

    Nunca se degrada a un aviso: quien orquesta la eliminación aborta el expediente
    entero y no escribe su lápida (una lápida sobre bytes vivos es peor que no
    eliminar). Un sello que aún protege el expediente o una constancia que cita el
    anexo llegan aquí."""


class StorageExportError(StorageError):
    """No se pudo ensamblar el ZIP de exportación. `status_code` dice por qué
    (413 tope, 507 disco, 409 fixity, 404 anexo); `None` si fue otro fallo."""

    def __init__(self, message: str, status_code: int | None = None) -> None:
        super().__init__(message)
        self.status_code = status_code


class StorageLegalHoldError(StorageError):
    """El acto de retención legal no se aplicó. `status` es el código que archive
    traduce y `code` el motivo (`motivo_no_coincide`, `hold_ya_levantado`, ...).
    503 = preservación apagada o fallo del almacén."""

    def __init__(self, status: int, message: str, code: str | None = None) -> None:
        super().__init__(message)
        self.status = status
        self.code = code


class RenderUnavailableError(Exception):
    """Este despliegue no tiene renderizador (`RENDER_ENGINE`).

    Separado de `RenderFailedError` a propósito: configurar el motor y mirar por qué
    un cuerpo concreto no se deja pintar son dos arreglos distintos."""


class RenderFailedError(Exception):
    """El renderizador existe y no pudo producir ESTE documento."""


@dataclass(frozen=True)
class UploadedFile:
    """El fichero guardado: su id, la huella que calculó el almacén y su tamaño."""

    file_id: uuid.UUID
    sha256: str | None = None
    file_size: int | None = None

    @classmethod
    def _from_response(cls, response: FileResponse) -> UploadedFile:
        return cls(file_id=response.id, sha256=response.sha256, file_size=response.file_size)


@dataclass(frozen=True, slots=True)
class FileProvenance:
    """Autor, huella y referencias de un fichero (B2, ADR-031)."""

    sha256: str | None
    uploaded_by: uuid.UUID | None
    referencias: list[str]


@dataclass(frozen=True)
class RenderedDocument:
    """El documento generado. `formato` y `herramienta` van a la traza de
    procedencia: saber con qué se produjo es parte de sostener que es el que se
    produjo."""

    contenido: bytes
    formato: str
    herramienta: str


@dataclass(frozen=True)
class StoredFile:
    """Metadatos y bytes de un objeto, ya cotejados con su huella."""

    id: uuid.UUID
    filename: str
    media_type: str
    size_bytes: int
    sha256: str
    contenido: bytes


@dataclass(frozen=True)
class FileUnavailable:
    """No hay archivo que entregar: `file_not_found`, `too_large`,
    `content_mismatch` o `storage`."""

    motivo: str


class FileStream:
    """Los bytes de un fichero por trozos, sin acumularlos en memoria.

    Quien lo abre lo cierra con `aclose()`; `aiter_bytes()` lo cierra solo al
    terminar o si el consumidor se va a mitad."""

    def __init__(self, trozos: AsyncIterator[bytes], content_type: str | None) -> None:
        self._trozos = trozos
        self.content_type = content_type

    async def aiter_bytes(self) -> AsyncIterator[bytes]:
        try:
            async for chunk in self._trozos:
                yield chunk
        finally:
            await self.aclose()

    async def aclose(self) -> None:
        aclose = getattr(self._trozos, "aclose", None)
        if aclose is not None:
            await aclose()


class ExportZipStream:
    """ZIP de exportación ya cerrado en disco, listo para servirse por trozos.

    Cuando existe la instancia el paquete está completo y `content_length` es el
    real. El temporal se borra al terminar de leerlo o con `aclose()`."""

    def __init__(self, path: str, size: int) -> None:
        self._path = path
        self.content_length: int | None = size

    async def aclose(self) -> None:
        from storage.services.export_service import remove_quietly

        remove_quietly(self._path)

    async def iter_bytes(self) -> AsyncIterator[bytes]:
        try:
            with open(self._path, "rb") as fh:
                while chunk := await asyncio.to_thread(fh.read, 1024 * 1024):
                    yield chunk
        finally:
            await self.aclose()


# ── Subidas ──────────────────────────────────────────────────────────────────


async def _upload(
    *,
    tenant_slug: str,
    filename: str,
    mime_type: str | None,
    data: bytes,
    uploaded_by: uuid.UUID | None,
    formatos_admitidos: frozenset[str] | None = None,
) -> UploadedFile:
    """Lanza `StorageError` por cualquier fallo: el formato, el disco o la BD."""
    try:
        async with _tenant_conn() as conn:
            response, _created, _schedule = await StorageService(conn, tenant_slug).upload(
                filename=filename,
                mime_type=mime_type,
                content=data,
                uploaded_by=uploaded_by,
                formatos_admitidos=formatos_admitidos,
            )
    except (UnsupportedFormatError, PdfaNonConformantError) as exc:
        raise StorageError(f"no se guardó '{filename}': {exc}") from exc
    except Exception as exc:
        # El texto de un `OSError` trae la ruta del disco: va al log, no al mensaje, que
        # algunos llamantes devuelven al cliente.
        logger.exception("No se pudo guardar un archivo en el almacén")
        raise StorageError(f"no se guardó '{filename}': fallo del almacén") from exc
    return UploadedFile._from_response(response)


async def upload_file(
    *,
    tenant_slug: str,
    filename: str,
    mime_type: str | None,
    data: bytes,
    uploaded_by: uuid.UUID | None = None,
) -> UploadedFile:
    """Guarda un anexo con la lista de formatos de anexos (RF-DIG-04)."""
    return await _upload(
        tenant_slug=tenant_slug,
        filename=filename,
        mime_type=mime_type,
        data=data,
        uploaded_by=uploaded_by,
    )


async def upload_public_annex(
    *, tenant_slug: str, filename: str, mime_type: str | None, data: bytes
) -> UploadedFile:
    """Anexo de la VENTANILLA PÚBLICA: lista de anexos, tope propio y sin autor.

    Quien sube aquí no está identificado, de ahí el tope muy por debajo del
    general. No se inventa un `uploaded_by`: atribuirlo a alguien falsearía la
    traza."""
    if len(data) > settings.max_public_upload_bytes:
        raise StorageError(
            f"El archivo ({len(data)} bytes) supera el máximo admitido en la "
            f"ventanilla pública ({settings.max_public_upload_bytes} bytes)."
        )
    return await _upload(
        tenant_slug=tenant_slug,
        filename=filename or "anexo",
        mime_type=mime_type,
        data=data,
        uploaded_by=None,
        formatos_admitidos=settings.allowed_mime_set,
    )


async def upload_system_artifact(
    *,
    tenant_slug: str,
    filename: str,
    mime_type: str | None,
    data: bytes,
    uploaded_by: uuid.UUID | None = None,
) -> UploadedFile:
    """Artefacto que produce el SISTEMA (índice firmado, `.eml` original...).

    Usa la lista de formatos del sistema, no la de anexos: ensanchar la de anexos
    dejaría subir XML o correos completos por la puerta de `PERM_RADI`."""
    if len(data) > settings.max_upload_bytes:
        raise StorageError(
            f"El archivo ({len(data)} bytes) supera el máximo admitido "
            f"({settings.max_upload_bytes} bytes)."
        )
    return await _upload(
        tenant_slug=tenant_slug,
        filename=filename,
        mime_type=mime_type,
        data=data,
        uploaded_by=uploaded_by,
        formatos_admitidos=settings.allowed_system_mime_set,
    )


async def upload_signed_xml(
    *,
    tenant_slug: str,
    filename: str,
    content: bytes,
    uploaded_by: uuid.UUID | None = None,
) -> uuid.UUID:
    """Guarda un XML firmado como artefacto de sistema y devuelve su `file_id`.

    Los demás dominios guardan ese id (columnas `*_file_id`, con FK a `files`)
    y leen después con :func:`read_object`."""
    archivo = await upload_system_artifact(
        tenant_slug=tenant_slug,
        filename=filename,
        mime_type="application/xml",
        data=content,
        uploaded_by=uploaded_by,
    )
    return archivo.file_id


# ── Lecturas ─────────────────────────────────────────────────────────────────


async def _read_bytes(tenant_slug: str, file_id: uuid.UUID) -> bytes | None:
    async with _tenant_conn() as conn:
        record = await FileRepository(conn, tenant_slug).get_by_id(file_id)
    if record is None:
        return None
    return await blobs.get(record.sha256, slug=tenant_slug)


async def read_object(*, tenant_slug: str, file_id: uuid.UUID) -> bytes:
    """Los bytes de `file_id` tal cual están en disco. Lanza `StorageError`
    si no existe o no se pudo leer."""
    try:
        data = await _read_bytes(tenant_slug, file_id)
    except Exception as exc:
        raise StorageError(f"no se pudo leer {file_id}: {exc}") from exc
    if data is None:
        raise StorageError(f"no existe {file_id}")
    return data


async def read_signed_bytes(*, tenant_slug: str, file_id: uuid.UUID) -> bytes | None:
    """Best-effort: los bytes sin decodificar (para recotejar una huella) o `None`."""
    try:
        return await read_object(tenant_slug=tenant_slug, file_id=file_id)
    except StorageError as exc:
        logger.warning("No se pudo leer un componente firmado: %s", exc)
        return None


async def read_signed_xml(*, tenant_slug: str, file_id: uuid.UUID) -> str | None:
    """Best-effort: el XML firmado como texto, o `None`. Quien llama no declara
    conforme una firma que no pudo verificar (RF-FIR-15)."""
    data = await read_signed_bytes(tenant_slug=tenant_slug, file_id=file_id)
    return None if data is None else data.decode("utf-8", errors="replace")


async def open_file_stream(*, tenant_slug: str, file_id: uuid.UUID) -> FileStream | None:
    """Stream de los bytes de `file_id`; `None` si no existe.

    La conexión se suelta antes de servir el primer byte: solo hace falta para la
    fila. Lanza `StorageError` si el objeto no se pudo abrir."""
    try:
        async with _tenant_conn() as conn:
            record = await FileRepository(conn, tenant_slug).get_by_id(file_id)
        if record is None:
            return None
        trozos = await blobs.stream(record.sha256, slug=tenant_slug, trozo=_CHUNK_SIZE)
    except Exception as exc:
        raise StorageError(f"no se pudo abrir el contenido de {file_id}: {exc}") from exc
    return FileStream(trozos, record.mime_type or "application/octet-stream")


async def read_file(
    *, tenant_slug: str, file_id: uuid.UUID, max_bytes: int
) -> StoredFile | FileUnavailable:
    """Metadatos y bytes de un fichero si caben en `max_bytes` y casan con su huella."""
    try:
        async with _tenant_conn() as conn:
            meta = await StorageService(conn, tenant_slug).get_metadata(file_id)
        if meta is None:
            return FileUnavailable("file_not_found")
        if meta.file_size > max_bytes:
            return FileUnavailable("too_large")
        contenido = await _read_bytes(tenant_slug, file_id)
    except Exception:
        logger.warning("No se pudo leer el archivo %s", file_id, exc_info=True)
        return FileUnavailable("storage")
    if contenido is None:
        return FileUnavailable("file_not_found")
    if len(contenido) > max_bytes:
        return FileUnavailable("too_large")
    huella = (meta.sha256 or "").strip().lower()
    if hashlib.sha256(contenido).hexdigest() != huella:
        return FileUnavailable("content_mismatch")
    return StoredFile(
        id=file_id,
        filename=(meta.filename or "documento").strip(),
        media_type=(meta.mime_type or "application/octet-stream").strip(),
        size_bytes=len(contenido),
        sha256=huella,
        contenido=contenido,
    )


async def get_file_hashes(*, tenant_slug: str, file_ids: list[str]) -> dict[str, str]:
    """SHA-256 de un lote de ficheros, por id. Best-effort: `{}` ante cualquier fallo.

    Vincular un documento a su expediente no puede quedar preso de esta lectura, y
    un documento sin huella el índice ya sabe declararlo (`sin_huella_declarada`)."""
    if not file_ids:
        return {}
    try:
        ids = [uuid.UUID(str(f)) for f in file_ids]
        async with _tenant_conn() as conn:
            return await FileRepository(conn, tenant_slug).hashes_for_ids(ids)
    except Exception:
        logger.warning(
            "No se obtuvieron las huellas de %d anexos; quedan sin huella declarada",
            len(file_ids),
            exc_info=True,
        )
        return {}


async def get_file_sha256(*, tenant_slug: str, file_id: uuid.UUID) -> str | None:
    """SHA-256 que el almacén calculó al subir `file_id`; `None` si no lo conoce.

    No se degrada: firmar sin saber QUÉ se firma es peor que no firmar, así que un
    fallo lanza `StorageError`."""
    try:
        async with _tenant_conn() as conn:
            hashes = await FileRepository(conn, tenant_slug).hashes_for_ids([file_id])
    except Exception as exc:
        raise StorageError(f"no se pudo leer la huella de {file_id}: {exc}") from exc
    return hashes.get(str(file_id))


async def get_filename(*, tenant_slug: str, file_id: uuid.UUID) -> str | None:
    """El nombre con que se subió `file_id`; `None` si no existe. Lanza `StorageError`."""
    try:
        async with _tenant_conn() as conn:
            meta = await StorageService(conn, tenant_slug).get_metadata(file_id)
    except Exception as exc:
        raise StorageError(f"no se pudo leer el nombre de {file_id}: {exc}") from exc
    return None if meta is None else meta.filename


async def get_file_provenance(
    *, tenant_slug: str, file_id: uuid.UUID
) -> FileProvenance | None:
    """Quién subió `file_id`, su huella y quién lo referencia; `None` si no existe.

    Un fallo lanza `StorageError`: asentar un acuse sin cotejar de quién es sería
    registrar una prueba que no lo es."""
    try:
        async with _tenant_conn() as conn:
            datos = await FileRepository(conn, tenant_slug).procedencia(file_id)
    except Exception as exc:
        raise StorageError(f"no se pudo leer la procedencia de {file_id}: {exc}") from exc
    if datos is None:
        return None
    autor = datos.get("uploaded_by")
    return FileProvenance(
        sha256=datos.get("sha256"),  # type: ignore[arg-type]
        uploaded_by=uuid.UUID(str(autor)) if autor else None,
        referencias=[str(r) for r in datos.get("referencias") or []],  # type: ignore[attr-defined]
    )


# ── Borrados ─────────────────────────────────────────────────────────────────


async def purge_for_disposition(
    *,
    tenant_slug: str,
    file_ids: list[uuid.UUID],
    expediente_id: str,
    motivo: str,
    actor: uuid.UUID | None,
) -> list[uuid.UUID]:
    """Borra físicamente objetos y filas por disposición final (RF-TRD-07 fase 5).

    Devuelve los realmente purgados; los no encontrados se dan por ausentes (un
    reintento tiene que converger). Por archivo y no en bloque, pero un sello vigente
    o una constancia que cita un anexo abortan la purga ENTERA: soltar el resto
    dejaría un expediente medio destruido. Lanza `StoragePurgeError`."""
    if not file_ids:
        return []
    try:
        payload = PurgaDisposicionRequest(
            file_ids=file_ids, expediente_id=expediente_id, motivo=motivo, actor=actor
        )
    except ValidationError as exc:
        raise StoragePurgeError(f"petición de purga inválida: {exc}") from exc
    purgados: list[uuid.UUID] = []
    try:
        async with _tenant_conn() as conn:
            service = StorageService(conn, tenant_slug)
            await service.verificar_sin_citas(list(payload.file_ids))
            for file_id in payload.file_ids:
                ok = await service.purge_for_disposition(
                    file_id, payload.expediente_id, payload.motivo, actor=payload.actor
                )
                if ok:
                    purgados.append(file_id)
    except StoragePurgeError:
        raise
    except Exception as exc:  # sello vigente, constancia, fallo del almacén
        raise StoragePurgeError(f"purga no completada: {exc}") from exc
    return purgados


async def purge_unreferenced_blobs(*, tenant_slug: str) -> int:
    """Borra del disco los blobs que ninguna fila de `files` nombra (ADR-050).

    Los deja una subida cuya transacción revirtió, o una purga cuya recolección
    falló. Respeta la edad mínima de `blobs.EDAD_MINIMA_S`. Devuelve cuántos borró."""
    async with _tenant_conn() as conn:
        return await blobs.huerfanos(conn, slug=tenant_slug)


async def purge_orphans(
    *,
    tenant_slug: str,
    file_ids: list[uuid.UUID],
    referencia: str,
    motivo: str,
    subido_desde: datetime,
    actor: uuid.UUID | None = None,
) -> list[PurgaHuerfano]:
    """Borrado SEGURO de binarios que nada referencia (AREA-09-14).

    Un archivo a la vez: el fallo de uno no frena a los demás. Solo `error` se
    reintenta; `referenciado`, `protegido_sello` y `preexistente` son decisiones
    correctas y `no_encontrado` es el estado buscado. Lanza `StorageError` si la
    petición entera no se pudo atender: nunca se da por purgado lo no confirmado."""
    try:
        payload = PurgaHuerfanosRequest(
            file_ids=file_ids,
            referencia=referencia,
            motivo=motivo,
            subido_desde=subido_desde,
            actor=actor,
        )
        resultados: list[PurgaHuerfano] = []
        async with _tenant_conn() as conn:
            service = StorageService(conn, tenant_slug)
            for file_id in dict.fromkeys(payload.file_ids):  # sin duplicados, en orden
                resultados.append(
                    await service.purge_orphan(
                        file_id,
                        referencia=payload.referencia,
                        motivo=payload.motivo,
                        actor=payload.actor,
                        subido_desde=payload.subido_desde,
                    )
                )
    except Exception as exc:
        raise StorageError(f"purga de huérfanos no completada: {exc}") from exc
    return resultados


# ── Render del documento de salida (E23, RF-PRO-03) ─────────────────────────


async def render_document(
    *, cuerpo_html: str, pagina: dict[str, Any], perfil: str | None = None
) -> RenderedDocument:
    """PDF/A del cuerpo ya combinado y saneado. El almacén pinta; no decide qué dice.

    Sin renderizador no se degrada a «radicar sin documento»: un oficio que la
    entidad cree haber producido y no existe es peor que un error visible."""
    renderer = get_document_renderer(settings)
    if renderer is None:
        raise RenderUnavailableError(
            "Este despliegue no tiene renderizador de documentos configurado (RENDER_ENGINE)"
        )
    if not cuerpo_html:
        raise RenderFailedError("cuerpo vacío")
    try:
        resultado = await renderer.render(
            cuerpo_html, pagina=pagina or {}, perfil=perfil or settings.render_pdfa_profile
        )
    except Exception as exc:
        raise RenderFailedError(f"el renderizador falló: {exc}") from exc
    if resultado.outcome != "generado" or not resultado.contenido:
        raise RenderFailedError(str(resultado.detalle.get("motivo", "no se pudo generar")))
    return RenderedDocument(
        contenido=resultado.contenido,
        formato=str(resultado.formato or ""),
        herramienta=str(resultado.herramienta or ""),
    )


# ── Sellado (ADR-050 §1 y §4) ────────────────────────────────────────────────


@dataclass(slots=True)
class SealArtifactInput:
    """Un artefacto que el dueño pide sellar: ``files.id`` y su papel
    (``index``, ``document``, ``acta``, ``tombstones``)."""

    file_id: uuid.UUID
    role: str
    name: str | None = None


@dataclass(slots=True)
class SealRequestOutcome:
    seal_id: uuid.UUID
    status: str
    created: bool


class SealInvalidError(StorageError):
    """La petición de sello no es válida (archivo inexistente, retención fuera de rango…)."""


async def seal(
    *,
    tenant_slug: str,
    event: str,
    owner_type: str,
    owner_id: str,
    artifacts: list[SealArtifactInput],
    retencion_anios: int | None = None,
    fecha_inicio: date | None = None,
    retencion_diferida: str | None = None,
    metadata: dict[str, Any] | None = None,
    requested_by: str | None = None,
    expediente_id: str | None = None,
) -> SealRequestOutcome:
    """Registra el sello de un hecho consumado, ``pending``. No toca la nube: el
    bucle ``seal-pending`` lo sella en segundos, y si la nube no responde el hecho
    sigue consumado con el sello pendiente (ADR-050, pregunta abierta 1).
    Idempotente por (event, owner)."""
    from orpycamcp_common.database import acquire_tenant

    from storage.repositories.seal_repository import SealArtifact
    from storage.services.retention_policy import InvalidRetentionError
    from storage.services.seal_service import SealRequestError, SealService

    try:
        retencion = RetentionMixin(
            retencion_anios=retencion_anios,
            fecha_inicio=fecha_inicio,
            retencion_diferida=retencion_diferida,
        )
        retain_until = retencion.resolve_retain_until_opcional()
        async with acquire_tenant(tenant_slug) as conn:
            out = await SealService(conn, tenant_slug).request(
                event=event,
                owner_type=owner_type,
                owner_id=owner_id,
                artifacts=[SealArtifact(a.file_id, a.role, a.name) for a in artifacts],
                retain_until=retain_until,
                deferred_reason=retencion_diferida,
                metadata=metadata or {},
                requested_by=requested_by,
                expediente_id=expediente_id,
            )
    except (ValidationError, SealRequestError, InvalidRetentionError) as exc:
        raise SealInvalidError(str(exc)) from exc
    return SealRequestOutcome(out.seal_id, out.status, out.created)


async def seal_renewal(
    *,
    tenant_slug: str,
    previous_file_id: uuid.UUID,
    new_file_id: uuid.UUID,
    firma_id: uuid.UUID,
    ordinal: int,
    metadata: dict[str, Any] | None = None,
) -> SealRequestOutcome:
    """Sella el XML renovado por LTA (``signature_renewed``; dueño = la firma y el
    eslabón, ``"{firma_id}:{ordinal}"``: una firma se renueva muchas veces).

    Hereda la retención MÁS LARGA de los sellos que contienen el XML que renueva, y
    su expediente; si todos son diferidos, queda diferido. Una retención heredada que
    ya está por debajo del piso de seguridad se sube al piso: alargar nunca es
    inseguro. ``SealInvalidError`` si el XML anterior no está sellado: quien llama
    pregunta antes con :func:`sealed_files` si hay algo que heredar.
    """
    from datetime import UTC, timedelta

    from orpycamcp_common.database import acquire_tenant

    from storage.repositories.seal_repository import SealArtifact, SealRepository
    from storage.services.seal_service import SealRequestError, SealService

    async with acquire_tenant(tenant_slug) as conn:
        previos = await SealRepository(conn).containing_file(previous_file_id)
        if not previos:
            raise SealInvalidError(f"el XML que se renueva ({previous_file_id}) no está sellado")
        fechas = [s["retain_until"] for s in previos if s["retain_until"] is not None]
        expediente_id = next((s["expediente_id"] for s in previos if s["expediente_id"]), None)
        retain_until = diferida = None
        if fechas:
            piso = datetime.now(tz=UTC) + timedelta(days=settings.preservation_min_retention_days + 1)
            retain_until = max(max(fechas), piso)
        else:
            diferida = next(s["deferred_reason"] for s in previos)
        try:
            out = await SealService(conn, tenant_slug).request(
                event="signature_renewed",
                owner_type="firma",
                owner_id=f"{firma_id}:{ordinal}",
                artifacts=[SealArtifact(new_file_id, "signature")],
                retain_until=retain_until,
                deferred_reason=diferida,
                metadata={
                    "firma_id": str(firma_id),
                    "ordinal": str(ordinal),
                    "renews_file_id": str(previous_file_id),
                    **(metadata or {}),
                },
                requested_by=str(SYSTEM_RECONCILER_ID),
                expediente_id=expediente_id,
            )
        except (SealRequestError, InvalidRetentionError) as exc:
            raise SealInvalidError(str(exc)) from exc
    return SealRequestOutcome(out.seal_id, out.status, out.created)


async def sealed_files(
    *, tenant_slug: str, file_ids: list[uuid.UUID], include_pending: bool = False
) -> set[uuid.UUID]:
    """Los ``file_ids`` que son objeto de un sello ``sealed`` (bajo Object Lock). Con
    ``include_pending``, también los de un sello aún pendiente: ya pedido, el bucle
    ``seal-pending`` lo completará."""
    if not file_ids:
        return set()
    from orpycamcp_common.database import acquire_tenant

    async with acquire_tenant(tenant_slug) as conn:
        filas = await conn.fetch(
            "SELECT DISTINCT o.file_id FROM seal_object o JOIN seal s ON s.id = o.seal_id "
            "WHERE o.file_id = ANY($1::uuid[]) AND ($2 OR s.status = 'sealed')",
            list(file_ids),
            include_pending,
        )
    return {f["file_id"] for f in filas}


async def get_seals(*, tenant_slug: str, owner_type: str, owner_id: str) -> list[dict[str, Any]]:
    """Los sellos de un dueño con sus objetos, para mostrarlos y para decidir."""
    from orpycamcp_common.database import acquire_tenant

    from storage.repositories.seal_repository import SealRepository

    if owner_type == "expediente":
        owner_id = canonicalize_expediente_id(owner_id)
    async with acquire_tenant(tenant_slug) as conn:
        repo = SealRepository(conn)
        sellos = []
        for s in await repo.for_owner(owner_type, owner_id):
            d = dict(s)
            d["objects"] = [dict(o) for o in await repo.objects(s["id"])]
            sellos.append(d)
    return sellos


async def get_expediente_seals(*, tenant_slug: str, expediente_id: str) -> list[dict[str, Any]]:
    """Todos los sellos que pertenecen al expediente, con sus objetos: el del cierre,
    el acta de su transferencia, sus firmas y constancias, sus renovaciones LTA."""
    from orpycamcp_common.database import acquire_tenant

    from storage.repositories.seal_repository import SealRepository

    async with acquire_tenant(tenant_slug) as conn:
        repo = SealRepository(conn)
        sellos = []
        for s in await repo.for_expediente(canonicalize_expediente_id(expediente_id)):
            d = dict(s)
            d["objects"] = [dict(o) for o in await repo.objects(s["id"])]
            sellos.append(d)
    return sellos


async def list_seals_expiring(*, tenant_slug: str, within_days: int, limit: int) -> list[dict[str, Any]]:
    """Sellos ya sellados de un expediente (su contenido, el acta y las firmas de su
    transferencia, sus renovaciones LTA) cuya retención vence dentro de
    ``within_days``. Archive decide cuáles renovar: conoce la serie TRD del
    expediente; storage no. Lo que es de un lote de eliminación no aparece."""
    from orpycamcp_common.database import acquire_tenant

    async with acquire_tenant(tenant_slug) as conn:
        filas = await conn.fetch(
            "SELECT id, event, owner_type, owner_id, expediente_id, retain_until FROM seal "
            "WHERE expediente_id IS NOT NULL AND status = 'sealed' AND retain_until IS NOT NULL "
            "AND retain_until < now() + ($1 * interval '1 day') ORDER BY retain_until LIMIT $2",
            within_days,
            limit,
        )
    return [dict(f) for f in filas]


async def seal_retention_by_owner(
    *, tenant_slug: str, owner_type: str, owner_ids: list[str]
) -> dict[str, datetime]:
    """La retención más larga de los sellos de cada dueño (``{owner_id: retain_until}``).
    Un dueño sin sellos, o solo con sellos diferidos (sin fecha), no aparece. Para
    quien decide si algo ya se puede eliminar sin leer tablas de storage."""
    if not owner_ids:
        return {}
    from orpycamcp_common.database import acquire_tenant

    if owner_type == "expediente":
        owner_ids = [canonicalize_expediente_id(o) for o in owner_ids]
    async with acquire_tenant(tenant_slug) as conn:
        filas = await conn.fetch(
            "SELECT owner_id, max(retain_until) AS retain_until FROM seal "
            "WHERE owner_type = $1 AND owner_id = ANY($2::text[]) AND retain_until IS NOT NULL "
            "GROUP BY owner_id",
            owner_type,
            owner_ids,
        )
    return {f["owner_id"]: f["retain_until"] for f in filas}


async def renew_seal(
    *, tenant_slug: str, seal_id: uuid.UUID, retencion_anios: int, fecha_inicio: date
) -> datetime | None:
    """Extiende la retención de un sello (conservación total, ventana rodante desde
    ``fecha_inicio``). Devuelve la nueva fecha, o ``None`` si no hubo nada que
    extender."""
    from orpycamcp_common.database import acquire_tenant

    from storage.services.seal_service import SealService

    hasta = RetentionMixin(retencion_anios=retencion_anios, fecha_inicio=fecha_inicio).resolve_retain_until()
    async with acquire_tenant(tenant_slug) as conn:
        cambiado = await SealService(conn, tenant_slug).renew(seal_id, hasta)
    return hasta if cambiado else None


async def list_seals(
    *, tenant_slug: str, status: str | None, limit: int, offset: int
) -> tuple[list[dict[str, Any]], int]:
    """La pantalla de sellos (ADR-050 PR 2b-3): cabeceras de los sellos de la
    entidad, sin objetos ni metadatos, y el total del mismo filtro. Quien llama
    decide quién puede verlos y qué campos se recortan."""
    from orpycamcp_common.database import acquire_tenant

    from storage.repositories.seal_repository import SealRepository

    async with acquire_tenant(tenant_slug) as conn:
        filas, total = await SealRepository(conn).list_admin(status=status, limit=limit, offset=offset)
    return [dict(f) for f in filas], total


async def seal_summary(*, tenant_slug: str) -> dict[str, Any]:
    """Cuántos sellos hay pendientes, cuántos de ellos ya fallaron algún intento,
    cuántos sellados y con hold, y desde cuándo espera el pendiente más antiguo."""
    from orpycamcp_common.database import acquire_tenant

    from storage.repositories.seal_repository import SealRepository

    async with acquire_tenant(tenant_slug) as conn:
        return dict(await SealRepository(conn).summary())


async def retry_seal(*, tenant_slug: str, seal_id: uuid.UUID, actor_id: str) -> bool:
    """Adelanta a ahora el siguiente intento de un sello pendiente (el bucle
    ``seal-pending`` lo toma en su próxima pasada) y deja el asiento
    ``seal.retry_requested``. ``False`` si el sello no existe o ya está sellado."""
    from orpycamcp_common import audit
    from orpycamcp_common.database import acquire_tenant

    from storage.repositories.seal_repository import SealRepository

    async with acquire_tenant(tenant_slug) as conn, conn.transaction():
        fila = await SealRepository(conn).schedule_now(seal_id)
        if fila is None:
            return False
        await audit.append(
            conn,
            tenant_slug=tenant_slug,
            service="storage-service",
            action="seal.retry_requested",
            object_type="seal",
            object_ref=str(seal_id),
            actor=actor_id,
            canal=audit.CANAL_PETICION,
            payload={
                "event": fila["event"],
                "owner_type": fila["owner_type"],
                "owner_id": fila["owner_id"],
                "attempts": fila["attempts"],
                "last_error": fila["last_error"],
            },
        )
    return True


# ── Retención legal (ADR-043) ────────────────────────────────────────────────


def _hold_error(exc: Exception) -> StorageLegalHoldError:
    """El status y el código que archive ya sabía traducir."""
    if isinstance(exc, StorageLegalHoldError):
        return exc
    if isinstance(exc, ValidationError):
        return StorageLegalHoldError(422, f"petición inválida: {exc}")
    if isinstance(exc, PreservationDisabledError):
        return StorageLegalHoldError(503, "el sellado está desactivado", "preservation_disabled")
    mapa: list[tuple[type[Exception], int, str]] = [
        (HoldNoEncontradoError, 404, "hold_not_found"),
        (HoldMotivoNoCoincideError, 409, "motivo_no_coincide"),
        (HoldYaLevantadoError, 409, "hold_ya_levantado"),
        (HoldActorRequeridoError, 422, "actor_requerido"),
        (InvalidRetentionError, 503, "invalid_retention"),
    ]
    for tipo, status, code in mapa:
        if isinstance(exc, tipo):
            return StorageLegalHoldError(status, str(exc), code)
    return StorageLegalHoldError(503, f"fallo del almacén: {exc}")


def _hold_actor(actor_id: str | None) -> tuple[str, uuid.UUID | None]:
    """Con persona, el acto es suyo; sin ella, de SISTEMA y sin `fijado_por`."""
    if not actor_id:
        return str(SYSTEM_RECONCILER_ID), None
    try:
        return str(actor_id), uuid.UUID(str(actor_id))
    except ValueError:
        return str(actor_id), None


async def set_legal_hold(
    *,
    tenant_slug: str,
    actor_id: str | None,
    expediente_id: str,
    motivo_tipo: str,
    fundamento: str,
    acta_ref: str,
) -> dict[str, Any]:
    """Fija UNA retención legal por motivo. No exige sellos: los que nazcan después
    la heredan. Idempotente para `valoracion_pendiente`. Devuelve
    `{hold_id, creado, objetos_afectados}`. No es best-effort: un freeze que no se
    aplicó no puede darse por declarado (`StorageLegalHoldError`)."""
    actor, actor_uuid = _hold_actor(actor_id)
    try:
        payload = HoldFijarRequest(
            expediente_id=expediente_id,
            motivo_tipo=motivo_tipo,
            fundamento=fundamento,
            acta_ref=acta_ref,
        )
        async with _tenant_conn() as conn:
            res = await LegalHoldService(conn, tenant_slug).fijar(
                payload, actor=actor, actor_id=actor_uuid
            )
    except Exception as exc:
        raise _hold_error(exc) from exc
    return res.model_dump(mode="json")


async def lift_legal_hold(
    *,
    tenant_slug: str,
    actor_id: str | None,
    hold_id: uuid.UUID | str,
    motivo_tipo_esperado: str,
    fundamento: str,
    acta_ref: str,
) -> dict[str, Any]:
    """Levanta UN hold confirmando su motivo. Los sellos se liberan solo si no queda
    otro hold activo del expediente. Devuelve `{hold_id, objetos_liberados_s3,
    holds_restantes}`."""
    actor, actor_uuid = _hold_actor(actor_id)
    try:
        payload = HoldLevantarRequest(
            motivo_tipo_esperado=motivo_tipo_esperado,
            fundamento=fundamento,
            acta_ref=acta_ref,
        )
        async with _tenant_conn() as conn:
            res = await LegalHoldService(conn, tenant_slug).levantar(
                uuid.UUID(str(hold_id)), payload, actor=actor, actor_id=actor_uuid
            )
    except Exception as exc:
        raise _hold_error(exc) from exc
    return res.model_dump(mode="json")


async def list_legal_holds(*, tenant_slug: str, expediente_id: str) -> list[dict[str, Any]]:
    """Todos los holds del expediente (activos y levantados), más recientes primero.
    El no-read-up lo aplica archive antes de llamar: devuelve el fundamento."""
    try:
        if not expediente_id:
            raise StorageLegalHoldError(422, "expediente_id vacío")
        async with _tenant_conn() as conn:
            items = await LegalHoldService(conn, tenant_slug).listar(
                canonicalize_expediente_id(expediente_id)
            )
    except Exception as exc:
        raise _hold_error(exc) from exc
    return [h.model_dump(mode="json") for h in items]


async def set_deferred_retention(
    *,
    tenant_slug: str,
    expediente_id: str,
    retencion_anios: int,
    fecha_inicio: date,
) -> dict[str, Any]:
    """Fija la PRIMERA retención de los sellos diferidos del expediente (valoración CT).
    Nunca toca un sello con fecha. Idempotente."""
    from storage.services.seal_service import SealService

    try:
        payload = FijarRetencionRequest(
            expediente_id=expediente_id,
            retencion_anios=retencion_anios,
            fecha_inicio=fecha_inicio,
        )
        if not settings.preservation_enabled:
            raise PreservationDisabledError("el sellado está desactivado (PRESERVATION_ENABLED=false)")
        from orpycamcp_common.database import acquire_tenant

        hasta = payload.resolve_retain_until()
        async with acquire_tenant(tenant_slug) as conn:
            sellos = await SealService(conn, tenant_slug).resolve_deferred(payload.expediente_id, hasta)
    except Exception as exc:
        raise _hold_error(exc) from exc
    return {
        "expediente_id": payload.expediente_id,
        "retain_until": hasta.isoformat(),
        "sellos_resueltos": sellos,
    }


# ── Eventos de preservación ───────────────────────────────────────────────────────────


def _event_response(row: Any) -> EventoResponse:
    import json

    d = dict(row)
    raw = d.get("detalle")
    d["detalle"] = json.loads(raw) if isinstance(raw, str) else (raw or {})
    return EventoResponse(**d)


async def list_events(*, tenant_slug: str, object_refs: list[str]) -> list[dict[str, Any]]:
    """Eventos PREMIS de uno o varios `object_ref`, ordenados por `ts`.

    `[]` si no hay. Lanza `StorageError` ante un fallo: quien llama lo traduce a
    503, ortogonal a la autorización."""
    if not object_refs:
        return []
    try:
        async with _tenant_conn() as conn:
            rows = await PreservacionRepository(conn, tenant_slug).list_eventos(object_refs)
        eventos = [_event_response(r).model_dump(mode="json") for r in rows]
    except Exception as exc:
        raise StorageError(f"no se pudieron leer los eventos de preservación: {exc}") from exc
    vistos = {str(e.get("id")): e for e in eventos}
    return sorted(vistos.values(), key=lambda e: str(e.get("ts")))


async def record_event(
    *,
    tenant_slug: str,
    object_ref: str,
    tipo: str,
    resultado: str,
    detalle: dict,
    agente: str | None,
    dedup_key: str,
    hash_after: str | None = None,
) -> bool:
    """Registra un evento PREMIS sin persona detrás (AREA-07-05).

    Idempotente por `dedup_key`: si ya hay un evento del mismo objeto y tipo con esa
    clave no se duplica (la reconciliación reintenta y el registro es append-only).
    Best-effort: `False` ante cualquier fallo, nunca lanza."""
    try:
        payload = EventoInternalCreate(
            object_ref=object_ref,
            tipo=tipo,
            resultado=resultado,
            detalle=detalle,
            agente=agente,
            dedup_key=dedup_key,
            hash_after=hash_after,
        )
        datos = payload.model_dump(exclude={"agente", "dedup_key"})
        async with _tenant_conn() as conn:
            repo = PreservacionRepository(conn, tenant_slug)
            existente = await repo.find_evento_por_dedup(
                object_ref=payload.object_ref, tipo=payload.tipo, dedup_key=dedup_key
            )
            if existente is not None:
                return True
            datos["detalle"] = {**datos["detalle"], "dedup_key": dedup_key}
            await repo.insert_evento(datos, agente=payload.agente)
    except Exception:
        logger.warning("No se registró el evento PREMIS de %s", object_ref, exc_info=True)
        return False
    return True


# ── Exportación ──────────────────────────────────────────────────────────────


async def open_export_zip(
    *, tenant_slug: str, items: list[dict], extra_files: list[dict]
) -> ExportZipStream:
    """Ensambla el ZIP de exportación de un expediente a partir del inventario que
    archive ya filtró por clearance. No persiste nada.

    Todo fallo ocurre aquí, antes del primer byte: el ZIP se cierra en un temporal y
    solo entonces se devuelve (nunca un ZIP corto). Lanza `StorageExportError`."""
    from storage.services.export_service import (
        ExportDemasiadoGrandeError,
        ExportEspacioInsuficienteError,
        ExportFixityError,
        ExportService,
        FileNotFoundForPreservationError,
    )

    try:
        payload = ExportZipCreate(items=items, extra_files=extra_files)
        async with _tenant_conn() as conn:
            artifact = await ExportService(conn, tenant_slug).build_export_zip(payload)
    except FileNotFoundForPreservationError as exc:
        raise StorageExportError(str(exc), 404) from exc
    except ExportDemasiadoGrandeError as exc:
        raise StorageExportError(str(exc), 413) from exc
    except ExportFixityError as exc:
        raise StorageExportError(
            f"el anexo {exc.file_id} no coincide con su SHA-256 registrado", 409
        ) from exc
    except ExportEspacioInsuficienteError as exc:
        raise StorageExportError(str(exc), 507) from exc
    except Exception as exc:
        raise StorageExportError(f"no se pudo ensamblar el ZIP: {exc}") from exc
    return ExportZipStream(artifact.path, artifact.size)
