# OrpycaMCP — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
# Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
# Contacto: aurigadl@gmail.com
#
# Software libre: este archivo se distribuye bajo la Licencia Pública General
# Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
# conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
# SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.

"""
Storage service — business logic for file upload, retrieval, and deletion.

Responsibilities:
- SHA-256 deduplication per author before writing the bytes
- The bytes live on local disk, content-addressed (`storage.core.blobs`, ADR-050)
- Soft-delete (logical deletion) — does NOT touch the bytes
- Physical purge (TRD final disposition only) — removes the DB row, then the blob
  once no other row names the same content

Soft-delete vs. purge (D-04, constitución inv. 12):
  `delete()`               → marks deleted_at, audits the act. Bytes untouched.
  `purge_for_disposition()` → hard-deletes the row THEN collects the blob.
                              Only for TRD final-disposition workflows. Gated by
                              the expediente's seal (ADR-050): blocked while its
                              content seal is pending, under active retention or
                              legal hold, or while a legal hold is registered —
                              see `SealLockActiveError`.
"""

import hashlib
import logging
import uuid
from dataclasses import dataclass
from datetime import datetime

import asyncpg
from orpycamcp_common import audit

from docuboto.config import storage as settings
from storage.core import blobs, cloud
from storage.models.file_record import FileRecord
from storage.repositories.file_repository import CitaConstancia, FileRepository
from storage.repositories.legal_hold_repository import LegalHoldRepository
from storage.repositories.seal_repository import SealRepository
from storage.schemas.preservacion import canonicalize_expediente_id
from storage.schemas.storage import FileResponse
from storage.services.pdfa_ingest_service import (
    PdfaNonConformantError,
    looks_like_pdf,
    record_ingest_pdfa_result,
    validate_ingest_content,
)

_SERVICE = "storage-service"

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class PurgaHuerfano:
    file_id: uuid.UUID
    # purgado | no_encontrado | preexistente | referenciado | protegido_sello | error
    resultado: str
    detalle: str | None = None


class SealLockActiveError(Exception):
    """Se intentó purgar un archivo de un expediente que su sello aún protege.

    Bloquea la disposición final mientras el sello del CONTENIDO del expediente
    (``owner_type='expediente'``) esté pendiente, con retención vigente o con legal
    hold, o mientras haya un hold activo en el registro (ADR-050, AGN 001/2024 Art.
    4.3.2.6). Los sellos de instrumentos de control (el acta y las firmas de la
    transferencia) NO bloquean: sobreviven al contenido como prueba del acto. Retención
    y disparo de disposición derivan de la MISMA TRD y normalmente vencen juntos: este
    gate es la red de seguridad contra la eliminación prematura, no lo que decide
    CUÁNDO disponer.
    """


class AnexoCitadoPorConstanciaError(Exception):
    """El archivo es el anexo probatorio de una constancia de «firma inobtenible» VIGENTE (C-5/C14,
    ADR-043). Se rechaza el borrado (soft o físico) NOMBRANDO las constancias.

    `citas` con `ausente=True` es el fail-closed: la vista contrato de archive no existe, y «no sé
    si está citado» no se trata como «no lo está». La salida para la disposición TRD es la baja de
    soporte avalada por el Comité (la vista excluye la cita cuando hay baja en un lote avalado)."""

    def __init__(self, file_id: uuid.UUID, citas: list[CitaConstancia]) -> None:
        self.file_id = file_id
        self.citas = citas
        if any(c.ausente for c in citas):
            texto = (
                f"no se puede confirmar que el archivo {file_id} no esté citado por una constancia "
                "(v_anexo_citado_vigente ausente): se conserva"
            )
        else:
            texto = (
                f"el archivo {file_id} es anexo probatorio de {len(citas)} constancia(s) de firma "
                "inobtenible vigente(s): "
                + ", ".join(f"{c.excepcion_id} ({c.rol} #{c.ordinal})" for c in citas)
            )
        super().__init__(texto)


class UnsupportedFormatError(Exception):
    """El MIME type del archivo no está en la lista de formatos admitidos."""


def _check_format(mime_type: str | None, allowed: frozenset[str] | None = None) -> None:
    """Valida el formato contra la lista que corresponda.

    `allowed` explícito = artefacto del sistema (lista propia, solo alcanzable
    desde el endpoint sellado con token interno). Sin él, la lista de anexos de
    usuario (RF-DIG-04). Son dos listas a propósito: ver `config.py`.
    """
    permitidos = settings.allowed_mime_set if allowed is None else allowed
    if "*" in permitidos:
        return
    if mime_type not in permitidos:
        raise UnsupportedFormatError(f"Formato no admitido: {mime_type or 'desconocido'}")


class StorageService:
    def __init__(self, conn: asyncpg.Connection, tenant_slug: str) -> None:
        self._conn = conn
        self._repo = FileRepository(conn, tenant_slug)
        self._tenant_slug = tenant_slug

    async def upload(
        self,
        filename: str,
        mime_type: str | None,
        content: bytes,
        uploaded_by: uuid.UUID | None,
        *,
        formatos_admitidos: frozenset[str] | None = None,
    ) -> tuple[FileResponse, bool, bool]:
        """
        Upload a file, deduplicating by SHA-256 within the tenant.

        Returns (FileResponse, created, schedule_pdfa_validation):
        - `created=False` means the SAME AUTHOR had already uploaded that content and
          it was deduplicated — caller should respond with 200. Never across
          authors (AREA-08-09: it would leak existence and the original filename). Deduplicated files
          keep whatever PDF/A verdict (if any) the ORIGINAL upload produced;
          this call never re-validates them.
        - `schedule_pdfa_validation=True` tells the caller (router) to
          enqueue `app.services.pdfa_ingest_service.run_ingest_validation_background`
          as a `BackgroundTask` AFTER responding — only true for a NEW
          upload, gate `PRESERVATION_PDFA_VALIDATION_ENABLED` on, mode
          advisory, and content sniffed as PDF (E10 C2b follow-up, E07).

        Rechaza formatos no admitidos (RF-DIG-04) antes de tocar el disco o la BD.

        Validación PDF/A en ingesta (E10 Increment C2b follow-up, RF-PRE-02):
        subordinada al master gate `PRESERVATION_PDFA_VALIDATION_ENABLED`
        (False -> comportamiento IDÉNTICO al de antes de este follow-up,
        ningún archivo toca `app.services.pdfa`). Con el gate activo y
        contenido sniffed como PDF (magic bytes, nunca `mime_type`):
        - modo **strict** (`PRESERVATION_PDFA_INGEST_MODE=strict`): valida
          SÍNCRONO aquí mismo, ANTES de escribir el blob/persistir la fila —
          `non_conformant` levanta `PdfaNonConformantError` (el router lo
          traduce a 422) y la subida NUNCA se persiste. Cualquier otro
          resultado (conformant/not_evaluated) se registra DESPUÉS de crear
          la fila (ya con `file_id` real).
        - modo **advisory** (default): NO valida aquí — marca la fila
          `pdfa_status='pendiente'` y devuelve `schedule_pdfa_validation=True`
          para que el router encole el worker asíncrono best-effort. Nunca
          bloquea la respuesta al cliente.
        """
        _check_format(mime_type, formatos_admitidos)
        sha256 = hashlib.sha256(content).hexdigest()

        # Dedup SOLO del mismo autor (AREA-08-09): contra otro autor la subida crea
        # su propia fila (201, filename y autor propios) y no revela si el
        # contenido ya existía. Sin autor identificado (ventanilla pública,
        # sistema) no se deduplica nunca. La comparación en Python repite la del
        # SQL a propósito: si alguien afloja la consulta, esto sigue cerrando.
        existing = (
            await self._repo.find_by_sha256(sha256, uploaded_by)
            if uploaded_by is not None
            else None
        )
        if existing is not None and existing.uploaded_by == uploaded_by:
            # La marca de dedup toma el bloqueo de fila: serializa con la purga de
            # huérfanos (ver `FileRepository.mark_dedup_hit`). `None` = la purga lo
            # borró entre la búsqueda y la marca: el contenido se sube de nuevo.
            reutilizado = await self._repo.mark_dedup_hit(existing.id)
            if reutilizado is not None:
                return _to_response(reutilizado), False, False

        is_pdf = looks_like_pdf(content)
        pdfa_gate_active = settings.preservation_pdfa_validation_enabled and is_pdf
        strict_mode = pdfa_gate_active and settings.preservation_pdfa_ingest_mode == "strict"

        strict_result = None
        if strict_mode:
            strict_result = await validate_ingest_content(content)
            if strict_result.outcome == "non_conformant":
                # Rechazo ANTES de tocar disco/BD (modo estricto, opt-in):
                # ningún objeto se persiste — se audita contra el SHA-256
                # (no hay `file_id` porque el archivo nunca se crea).
                await audit.append(
                    self._conn,
                    tenant_slug=self._tenant_slug,
                    service=_SERVICE,
                    action="file.pdfa_rejected_ingest",
                    object_type="file",
                    object_ref=sha256,
                    actor=str(uploaded_by) if uploaded_by else None,
                    payload={
                        "filename": filename,
                        "profile": strict_result.profile,
                        "validator_agent": strict_result.validator_agent,
                        "detalle": strict_result.detail,
                    },
                    canal=audit.CANAL_PETICION,
                )
                raise PdfaNonConformantError(
                    f"El archivo {filename!r} no es PDF/A conforme "
                    f"(perfil {strict_result.profile}); rechazado por "
                    "PRESERVATION_PDFA_INGEST_MODE=strict"
                )

        # El blob va antes que la fila: si la fila no llega a confirmar, el blob
        # queda huérfano y el barrido lo recoge (`blobs.huerfanos`).
        await blobs.put(content, slug=self._tenant_slug, media_type=mime_type)
        file_id = uuid.uuid4()
        record = await self._repo.create(
            file_id=file_id,
            filename=filename,
            mime_type=mime_type,
            file_size=len(content),
            sha256=sha256,
            uploaded_by=uploaded_by,
        )

        schedule_pdfa_validation = False
        if pdfa_gate_active:
            if strict_mode:
                assert strict_result is not None  # conformant/not_evaluated: ya se validó arriba
                await record_ingest_pdfa_result(
                    self._conn,
                    self._tenant_slug,
                    file_id,
                    strict_result,
                    agente=str(uploaded_by) if uploaded_by else "ingesta-http",
                )
            else:
                # Advisory (default): NO se valida aquí — solo se marca
                # "pendiente" para que el estado sea distinguible de "nunca
                # evaluado" mientras el worker best-effort corre.
                await self._repo.mark_pdfa_pending(file_id, profile=settings.pdfa_profile)
                schedule_pdfa_validation = True

        return _to_response(record), True, schedule_pdfa_validation

    async def get_metadata(self, file_id: uuid.UUID) -> FileResponse | None:
        record = await self._repo.get_by_id(file_id)
        return _to_response(record) if record is not None else None

    async def delete(
        self, file_id: uuid.UUID, deleted_by: uuid.UUID | None = None
    ) -> bool:
        """Soft-delete: marks the file as logically deleted.

        Does NOT touch the bytes — the blob is preserved until a TRD final
        disposition explicitly purges it. Records the act in the
        immutable audit_log via orpycamcp_common.audit (constitución inv. 12).

        C-5/C14: rechaza (`AnexoCitadoPorConstanciaError`) el archivo que cita una constancia de
        firma inobtenible vigente. Patrón «bloquear y luego comprobar en OTRA sentencia»: la fila
        de `files` se bloquea (`FOR UPDATE`) y SOLO ENTONCES se consulta la vista de citas; el
        lado de archive cita con `FOR SHARE` sobre la misma fila, así que o la constancia ve el
        archivo ya borrado, o este borrado ve la constancia."""
        citas: list[CitaConstancia] = []
        record: FileRecord | None = None
        async with self._conn.transaction():
            record = await self._repo.lock_any_state(file_id)
            if record is None or record.deleted_at is not None:
                # Inexistente, o ya dado de baja entre la petición y este bloqueo: 404.
                return False
            citas = await self._repo.citas_vigentes(file_id)
            if not citas:
                soft_deleted = await self._repo.soft_delete(file_id, deleted_by)
                if not soft_deleted:
                    return False
                await audit.append(
                    self._conn,
                    tenant_slug=self._tenant_slug,
                    service=_SERVICE,
                    action="file.soft_deleted",
                    object_type="file",
                    object_ref=str(file_id),
                    actor=str(deleted_by) if deleted_by else None,
                    payload={"filename": record.filename, "sha256": record.sha256},
                    canal=audit.CANAL_PETICION,
                )
                return True
        # Fuera de la tx del bloqueo: el asiento del rechazo tiene que PERSISTIR.
        assert record is not None
        await self._asentar_bloqueo_por_constancia(file_id, record, citas, deleted_by, "soft_delete")
        raise AnexoCitadoPorConstanciaError(file_id, citas)

    async def _asentar_bloqueo_por_constancia(
        self,
        file_id: uuid.UUID,
        record: FileRecord,
        citas: list[CitaConstancia],
        actor: uuid.UUID | None,
        acto: str,
    ) -> None:
        await audit.append(
            self._conn,
            tenant_slug=self._tenant_slug,
            service=_SERVICE,
            action="file.purga_bloqueada_constancia",
            object_type="file",
            object_ref=str(file_id),
            actor=str(actor) if actor else None,
            payload={
                "acto": acto,
                "filename": record.filename,
                "sha256": record.sha256,
                "constancias": [c.como_dict() for c in citas],
            },
            canal=audit.CANAL_PETICION if acto == "soft_delete" else "system",
        )

    async def verificar_sin_citas(self, file_ids: list[uuid.UUID]) -> None:
        """Pre-chequeo (SIN bloqueo) del lote de una purga: si ALGÚN archivo está citado por una
        constancia vigente, aborta ANTES de borrar ninguno (C-5/C14). La purga corre archivo por
        archivo y un rechazo a mitad dejaría el expediente medio destruido; esto lo evita en el caso
        normal. NO sustituye al chequeo bajo `FOR UPDATE` de :meth:`purge_for_disposition`, que es el
        que cierra la carrera con una constancia declarada mientras tanto."""
        for file_id in dict.fromkeys(file_ids):
            citas = await self._repo.citas_vigentes(file_id)
            if citas:
                raise AnexoCitadoPorConstanciaError(file_id, citas)

    async def purge_for_disposition(
        self,
        file_id: uuid.UUID,
        expediente_id: str,
        reason: str,
        actor: uuid.UUID | None = None,
    ) -> bool:
        """Physical removal as part of TRD final disposition.

        The file may be either active or already soft-deleted when disposition
        is executed. Sequence: seal gate → hard-delete DB row → audit → commit →
        collect the blob if no other row names the same content (ADR-050: rows
        share blobs). If the collection fails, the barrido collects it later.

        `expediente_id` identifies the case file this purge belongs to: the gate
        rejects the ENTIRE purge for that expediente while its CONTENT seal
        (`owner_type='expediente'`) is pending, under active retention or under
        legal hold, or while a legal hold is registered, even if `file_id` itself is
        not a sealed object. Seals of CONTROL INSTRUMENTS (the transfer act and its
        signatures) do NOT block content disposition: the act survives the content
        as evidence (Ley 594/2000 art. 26; Acuerdo AGN 001/2024 art. 4.4.3
        parágrafo 4 and art. 4.5.4 num. 7) and must not
        postpone disposition mandated by the TRD (Ley 594 arts. 24-26). A legal hold
        reaches those seals too, but the register gate already covers it.

        Returns False if no record exists (already purged or never existed).
        Raises `SealLockActiveError` if the expediente is still protected.
        """
        # Mismo string canónico que el sello: el gate llavea por igualdad exacta.
        expediente_id = canonicalize_expediente_id(expediente_id)

        bloqueo: dict[str, object] | None = None
        citas: list[CitaConstancia] = []
        record: FileRecord | None = None
        purgado = False
        async with self._conn.transaction():
            # (1) Bloqueo de fila: serializa dos purgas y, frente al lado de archive que cita con
            # FOR SHARE, decide quién llega primero (C-5/C14, cierra también H7).
            record = await self._repo.lock_any_state(file_id)
            if record is None:
                return False

            sello = await SealRepository(self._conn).blocking_for_expediente(expediente_id)
            if sello is not None:
                bloqueo = {
                    "seal_id": str(sello["id"]),
                    "seal_status": sello["status"],
                    "retain_until": sello["retain_until"].isoformat()
                    if sello["retain_until"] is not None
                    else None,
                    "legal_hold": sello["legal_hold"],
                }
            else:
                # C-5/C7: un hold del registro bloquea AUNQUE el expediente no tenga ningún
                # sello (H2): no se puede depender de que exista uno.
                hold = await LegalHoldRepository(self._conn, self._tenant_slug).activo_del_expediente(
                    expediente_id
                )
                if hold is not None:
                    bloqueo = {
                        "hold_id": str(hold["id"]),
                        "motivo_tipo": hold["motivo_tipo"],
                        "legal_hold": True,
                    }
            if bloqueo is None:
                # (2) Otra sentencia: instantánea nueva, ya con la fila bloqueada.
                citas = await self._repo.citas_vigentes(file_id)
                if not citas:
                    await self._repo.purge(file_id)
                    await audit.append(
                        self._conn,
                        tenant_slug=self._tenant_slug,
                        service=_SERVICE,
                        action="file.purged_disposition",
                        object_type="file",
                        object_ref=str(file_id),
                        actor=str(actor) if actor else None,
                        payload={
                            "filename": record.filename,
                            "sha256": record.sha256,
                            "disposition_reason": reason,
                        },
                        canal="system",
                    )
                    purgado = True
        if purgado:
            assert record is not None
            await self._recolectar(record.sha256)
            return True

        # Bloqueada. Los asientos van FUERA de la tx del bloqueo: tienen que persistir.
        if bloqueo is not None:
            await audit.append(
                self._conn,
                tenant_slug=self._tenant_slug,
                service=_SERVICE,
                action="file.purga_bloqueada_sello",
                object_type="file",
                object_ref=str(file_id),
                actor=str(actor) if actor else None,
                payload={"expediente_id": expediente_id, **bloqueo},
                canal="system",
            )
            raise SealLockActiveError(
                f"El expediente {expediente_id} sigue protegido por su sello "
                f"(retain_until={bloqueo.get('retain_until')}, "
                f"legal_hold={bloqueo['legal_hold']}); disposición rechazada"
            )
        assert record is not None
        await self._asentar_bloqueo_por_constancia(file_id, record, citas, actor, "purga")
        raise AnexoCitadoPorConstanciaError(file_id, citas)

    async def purge_orphan(
        self,
        file_id: uuid.UUID,
        *,
        referencia: str,
        motivo: str,
        actor: uuid.UUID | None,
        subido_desde: datetime,
    ) -> PurgaHuerfano:
        """Borrado físico SEGURO de un binario que quedó sin radicado (import fallido).

        storage deduplica por SHA-256: el `file_id` que devolvió la subida puede ser
        un objeto que sostiene anexos de otros radicados. Por eso solo se borra si
        TODO esto se cumple, dentro de UNA transacción con la fila bloqueada:
          1. existe y NO es anterior a `subido_desde` (lo creó esa importación; una
             coincidencia de hash con algo preexistente nunca se toca);
          2. nada lo referencia (`FileRepository.referencias`: anexos de cualquier
             radicado, correos, borradores, sellos, migraciones, versiones);
          3. ningún `upload` lo devolvió por deduplicación (`files.dedup_hit_at`, mig. 017):
             un objeto COMPARTIDO por dedup se conserva siempre, aunque la otra
             operación aún no haya commiteado su referencia. La marca la escribe un
             UPDATE que toma el bloqueo de fila, por eso se serializa con el `FOR UPDATE`
             de esta transacción;
        Fila y asiento (`file.purgado_huerfano`) van juntos; el blob se recolecta
        después del commit, y solo si ninguna otra fila nombra el mismo contenido.
        Nunca lanza por un caso esperado: lo describe en el resultado."""
        repo = self._repo
        async with self._conn.transaction():
            record = await repo.lock_any_state(file_id)
            if record is None:
                return PurgaHuerfano(file_id, "no_encontrado")
            if record.uploaded_at < subido_desde:
                return PurgaHuerfano(file_id, "preexistente")
            if await repo.fue_reutilizado_por_dedup(file_id):
                return PurgaHuerfano(file_id, "referenciado", "files.dedup_hit_at")
            fuentes = await repo.referencias(file_id)
            if fuentes:
                sellado = any(f.startswith("seal_object") for f in fuentes)
                return PurgaHuerfano(
                    file_id, "protegido_sello" if sellado else "referenciado", ", ".join(fuentes)
                )
            await repo.purge(file_id)
            await audit.append(
                self._conn,
                tenant_slug=self._tenant_slug,
                service=_SERVICE,
                action="file.purgado_huerfano",
                object_type="file",
                object_ref=str(file_id),
                actor=str(actor) if actor else None,
                payload={
                    "filename": record.filename,
                    "sha256": record.sha256,
                    "referencia": referencia,
                    "motivo": motivo,
                },
                canal="system",
            )
        await self._recolectar(record.sha256)
        return PurgaHuerfano(file_id, "purgado")

    async def _recolectar(self, sha256: str) -> None:
        """Borra el blob si ya nadie lo nombra, y su réplica con él (una eliminación
        no puede dejar el documento en la nube). Fuera de la transacción de la purga:
        un fallo aquí deja un huérfano para el barrido o para la verificación de
        fixity, nunca una fila sin bytes."""
        try:
            borrado = await blobs.recolectar(self._conn, sha256, slug=self._tenant_slug)
        except Exception:  # noqa: BLE001 — el barrido lo vuelve a intentar
            logger.warning("No se pudo recolectar el blob %s", sha256, exc_info=True)
            return
        if not borrado:
            return
        if settings.blob_replica_enabled:
            try:
                await cloud.delete(sha256, slug=self._tenant_slug)
            except Exception:  # noqa: BLE001 — la verificación de fixity barre la réplica
                logger.warning("No se pudo borrar la réplica del blob %s", sha256, exc_info=True)
        if settings.preservation_enabled:
            # La copia sellada solo se puede borrar con la retención vencida: la purga
            # llega aquí después de que el gate de disposición lo comprobó. Si el
            # almacén la rechaza, queda: la retención la volverá borrable.
            try:
                await cloud.delete_sealed(sha256, slug=self._tenant_slug)
            except Exception:  # noqa: BLE001
                logger.warning("No se pudo borrar la copia sellada del blob %s", sha256, exc_info=True)


def _to_response(record: FileRecord) -> FileResponse:
    return FileResponse(
        id=record.id,
        filename=record.filename,
        mime_type=record.mime_type,
        file_size=record.file_size,
        sha256=record.sha256,
        uploaded_at=record.uploaded_at,
        version=record.version,
        is_current=record.is_current,
    )
