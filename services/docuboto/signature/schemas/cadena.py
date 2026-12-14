# OrpycaMCP — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
# Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
# Contacto: aurigadl@gmail.com
#
# Software libre: este archivo se distribuye bajo la Licencia Pública General
# Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
# conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
# SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.

"""Schemas Pydantic v2 — cadena de firma (E06, ADR-016)."""

from __future__ import annotations

import re
import uuid
from datetime import datetime
from typing import Annotated, Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    field_validator,
    model_validator,
)

from docuboto.config import signature as settings
from signature.core.constants import (
    CADENA_OBJETO_TIPOS,
    CADENA_PAYLOAD_AUTORITATIVO,
    CADENA_PAYLOAD_OBLIGATORIO,
)


class SolicitudCreate(BaseModel):
    """Request body to create a signature chain for a document object."""

    objeto_tipo: str = Field(..., min_length=1, max_length=40)
    objeto_id: str = Field(..., min_length=1)
    titulo: str | None = None
    # NOTA: `objeto_tipo` se valida contra `CADENA_OBJETO_TIPOS` más abajo. La
    # comparación es EXACTA y sensible a mayúsculas a propósito: el servicio
    # decide con ella si consulta la fuente autoritativa del nivel de seguridad,
    # así que aceptar variantes ("Radicado") equivaldría a dejar que el llamante
    # elija si le aplican el control.
    # SHA-256 hex digest of the document content (64 lowercase hex chars).
    # Each signing turn produces a firma bound to this digest.
    #
    # **Obligatorio para `borrador` y `documento`** (E23, RF-PRO-09): sin él la
    # firma recaería sobre la cadena `"tipo:id"` —el nombre del objeto— y
    # sobreviviría al cambio del texto. Ver `CADENA_PAYLOAD_OBLIGATORIO`.
    payload_sha256: str | None = None
    # At least one signer required; the requester's identity comes from JWT (RF-FIR-11).
    firmantes: list[uuid.UUID] = Field(..., min_length=1)
    #: Rol de cada turno, paralelo a `firmantes`. Omitirlo deja la cadena como
    #: era antes de E23: todos los turnos de firma.
    roles: list[Literal["visto_bueno", "firma"]] | None = None
    # Security level override for non-radicado objects (1=PUBLICA, 2=RESERVADA, 3=CLASIFICADA).
    # For objeto_tipo='radicado', the level is resolved from radicados.nivel_seguridad
    # and this field is ignored. For other types, defaults to 1 (PUBLICA) when omitted.
    nivel_seguridad: int | None = Field(default=None, ge=1, le=3)

    @field_validator("objeto_tipo")
    @classmethod
    def validate_objeto_tipo(cls, v: str) -> str:
        if v not in CADENA_OBJETO_TIPOS:
            raise ValueError(f"objeto_tipo debe ser uno de {sorted(CADENA_OBJETO_TIPOS)}")
        return v

    @field_validator("payload_sha256")
    @classmethod
    def validate_sha256_hex(cls, v: str | None) -> str | None:
        if v is not None and not re.fullmatch(r"[0-9a-f]{64}", v):
            raise ValueError("payload_sha256 must be exactly 64 lowercase hex characters")
        return v

    @model_validator(mode="after")
    def roles_paralelos_a_firmantes(self) -> SolicitudCreate:
        """Las dos listas describen los mismos turnos: o casan, o no hay cadena.

        Un desajuste silencioso repartiría los roles corridos —el revisor
        quedaría de firmante— y nadie lo vería hasta que alguien firmara algo
        que solo iba a revisar.
        """
        if self.roles is not None and len(self.roles) != len(self.firmantes):
            raise ValueError(
                f"roles ({len(self.roles)}) y firmantes ({len(self.firmantes)}) "
                "deben tener la misma longitud: describen los mismos turnos"
            )
        if self.roles is not None and "firma" not in self.roles:
            raise ValueError(
                "la cadena necesita al menos un turno con rol='firma': un "
                "circuito de solo vistos buenos no produce documento definitivo"
            )
        return self

    @model_validator(mode="after")
    def exigir_huella_donde_hay_documento(self) -> SolicitudCreate:
        """Un objeto con fichero propio se firma por su CONTENIDO, no por su nombre.

        La validación va en el modelo y no en el servicio a propósito: así el
        rechazo es un `422` del contrato, visible en el OpenAPI, y ningún camino
        de creación —presente o futuro— puede saltárselo por olvido.

        Se exige SOLO donde el servidor no puede resolverla por su cuenta. Para
        los tipos autoritativos —hoy `borrador`— la huella se pide al productor y
        la del cuerpo se ignora, así que reclamarla al llamante lo obligaba a
        mandar un valor destinado a la basura. Y esa es la peor forma de
        pedirla: la única manera de satisfacer al validador era inventarse una
        huella, justo el gesto que todo esto existe para impedir. El proxy de la
        pantalla, escrito a propósito sin dónde ponerla, se llevaba un 422 y el
        circuito no se podía abrir desde el navegador.
        """
        # Hoy este conjunto queda VACÍO, y eso es el estado bueno: el único tipo
        # que exige huella de contenido (`borrador`) la tiene resuelta por su
        # productor, así que a ningún llamante se le pide ya una. La expresión
        # se conserva porque es la que se dispararía si alguien añadiera un tipo
        # que exige huella sin fuente autoritativa — que fue justo la
        # contradicción de `documento`, retirado del allow-set el 2026-09-12.
        exigible = CADENA_PAYLOAD_OBLIGATORIO - CADENA_PAYLOAD_AUTORITATIVO
        if self.objeto_tipo in exigible and not self.payload_sha256:
            raise ValueError(
                f"payload_sha256 es obligatorio para objeto_tipo={self.objeto_tipo!r}: "
                "sin la huella, la firma recaería sobre el nombre del objeto y "
                "seguiría siendo válida después de que el texto cambie"
            )
        return self


def _validate_otp_digits(v: str) -> str:
    """Shared OTP-format check, derived from settings.otp_longitud (config-driven,
    not a literal 6) so that emission (signature/core/otp.py generate_otp) and
    verification (this validator) can never drift apart — e.g. a deployment
    that sets otp_longitud=8 would otherwise reject every emitted OTP here
    (422) and lock out the personal-signature 2FA path entirely.
    """
    length = settings.otp_longitud
    if not re.fullmatch(rf"\d{{{length}}}", v):
        raise ValueError(f"otp must be exactly {length} digits")
    return v


_TOTP_CODE_RE = re.compile(r"\d{6}")


def _validate_totp_digits(v: str) -> str:
    """TOTP codes (RFC 6238, D6 of the auth-service contract) are ALWAYS 6
    digits — fixed by the RFC 6238 profile chosen there (HMAC-SHA1, 6 digits,
    30s period), unlike the OTP-email code above whose length is a local
    config knob (``otp_longitud``). The two must never be conflated.
    """
    if not _TOTP_CODE_RE.fullmatch(v):
        raise ValueError("totp_code must be exactly 6 digits")
    return v


class TurnoItem(BaseModel):
    """Single turn within a signature chain."""

    model_config = ConfigDict(from_attributes=True)

    orden: int
    firmante_id: uuid.UUID
    #: `visto_bueno` | `firma`. El turno de firma es el que compromete a la
    #: entidad; los vistos buenos son evidencia del trámite. Presentarlos igual
    #: atribuiría a un revisor un compromiso que no adquirió (E23, RF-PRO-10).
    rol: str = "firma"
    estado: str
    firma_id: uuid.UUID | None = None
    comentario: str | None = None
    decidido_at: datetime | None = None
    # ADR-054 §1: el turno «firmado» dice QUÉ firma dejó. `None` mientras no hay
    # firma. `electronic_signature` (XAdES personal) o `simple_signature_record`
    # (HMAC nativo: constancia de firma simple). Se deriva del proveedor de la
    # fila `firma`, nunca lo declara el cliente.
    kind: str | None = None


class SolicitudResponse(BaseModel):
    """Full signature chain: header + ordered turns."""

    solicitud_id: uuid.UUID
    objeto_tipo: str
    objeto_id: str
    titulo: str | None
    estado: str
    nivel_seguridad: int
    items: list[TurnoItem]
    created_at: datetime


class PendienteItem(BaseModel):
    """Row in the signer's inbox — solicitudes awaiting this user's turn."""

    solicitud_id: uuid.UUID
    objeto_tipo: str
    objeto_id: str
    titulo: str | None
    orden: int
    #: `visto_bueno` | `firma` — lo que se le pide a ESTA persona en este turno.
    #: Sin él, la bandeja no puede distinguir «revise esto» de «comprométase con
    #: esto» hasta abrir el detalle.
    rol: str = "firma"
    created_at: datetime


class PendientesResponse(BaseModel):
    """Paginated list of pending signature requests for the current user."""

    items: list[PendienteItem]
    total: int
    page: int
    size: int


class VistoBuenoRequest(BaseModel):
    """Nota opcional del revisor.

    El comentario es opcional, al revés que el motivo de un rechazo: aprobar no
    exige explicación, detener el trámite de otro sí.
    """

    comentario: str | None = Field(default=None, max_length=2000)


class RechazoRequest(BaseModel):
    """Rejection with a mandatory reason (motivo).

    Rechazar detiene el trámite de otros, y el motivo es lo que queda para
    explicarlo: uno hecho solo de espacios es un motivo vacío. Se recorta antes
    de medir. Antes lo hacía únicamente el proxy de la pantalla de firmas.
    """

    motivo: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]


class FirmarRequest(BaseModel):
    """
    Optional signing payload.

    - If the solicitud already carries payload_sha256, that hash takes priority.
    - Otherwise, if payload_xml is provided, its SHA-256 is used.
    - Fallback: sign over "{objeto_tipo}:{objeto_id}".

    Second factor (E06, RF-FIR-13) — two alternative satisfactors, mutually
    exclusive by construction in CadenaFirmaService._gate_2fa:
      - challenge_id/otp: OTP-correo (Inc.2). Required together.
      - totp_code: TOTP (RFC 6238), verified against auth-service. When both
        are present, TOTP takes priority and the OTP-correo fields are
        ignored (see _gate_2fa's deterministic factor selection).
    """

    payload_xml: str | None = None
    challenge_id: uuid.UUID | None = None
    otp: str | None = None
    totp_code: str | None = None

    @field_validator("otp")
    @classmethod
    def validate_otp_format(cls, v: str | None) -> str | None:
        return _validate_otp_digits(v) if v is not None else v

    @field_validator("totp_code")
    @classmethod
    def validate_totp_format(cls, v: str | None) -> str | None:
        return _validate_totp_digits(v) if v is not None else v


class ChallengeResponse(BaseModel):
    """2FA challenge emitted for the caller's active turn (RF-FIR-13).

    The OTP itself NEVER appears here — only metadata about the delivered
    challenge. `canal` is already masked (e.g. 'j***@dominio.gov.co').
    """

    challenge_id: uuid.UUID
    factor_tipo: Literal["otp_email"] = "otp_email"
    canal: str
    expira_at: datetime


class LoteItem(BaseModel):
    """One batch item: its own solicitud + its own 2FA credential (Q2 — one
    credential per document, never reused across items).

    ``challenge_id``/``otp`` (OTP-correo) and ``totp_code`` (RFC 6238) are
    now BOTH optional — CadenaFirmaService._gate_2fa enforces "exactly one
    factor, TOTP wins if both present, 409 if neither" per item, same as
    FirmarRequest for a single sign. Kept optional (not "exactly one of")
    at the schema level so the error surfaces as the existing per-item
    'omitido: 2fa_requerido' outcome rather than a blanket 422 for the whole
    batch.
    """

    solicitud_id: uuid.UUID
    challenge_id: uuid.UUID | None = None
    otp: str | None = None
    totp_code: str | None = None

    @field_validator("otp")
    @classmethod
    def validate_otp_format(cls, v: str | None) -> str | None:
        return _validate_otp_digits(v) if v is not None else v

    @field_validator("totp_code")
    @classmethod
    def validate_totp_format(cls, v: str | None) -> str | None:
        return _validate_totp_digits(v) if v is not None else v


class LoteRequest(BaseModel):
    """Batch sign: each item carries its own challenge_id + otp (BREAKING, Q2)."""

    items: list[LoteItem] = Field(..., min_length=1)


class ResultadoLoteItem(BaseModel):
    """Outcome of a single solicitud in a batch-sign operation."""

    solicitud_id: uuid.UUID
    resultado: Literal["firmado", "omitido"]
    detalle: str | None = None


class LoteResponse(BaseModel):
    """Aggregated result of a batch-sign operation."""

    resultados: list[ResultadoLoteItem]


class InvalidarCircuitosRequest(BaseModel):
    """Huella vigente para ``signature.api.invalidar_circuitos`` (B10, ítem 2).

    Es el predicado de la invalidación (``payload_sha256 IS DISTINCT FROM`` ella), y
    obligatoria y bien formada: nadie puede volver a invalidar «todo lo del objeto» a ciegas.
    """

    model_config = ConfigDict(extra="forbid")

    cuerpo_sha256_vigente: str = Field(..., pattern=r"^[0-9a-f]{64}$")
