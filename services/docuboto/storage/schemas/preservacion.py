# OrpycaMCP — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
# Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
# Contacto: aurigadl@gmail.com
#
# Software libre: este archivo se distribuye bajo la Licencia Pública General
# Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
# conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
# SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.

"""Schemas de preservación digital (E10, ADR/AGN 001/2024)."""

from __future__ import annotations

import re
import uuid
from datetime import UTC, date, datetime, time
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

_TIPO = Literal[
    "INGESTA", "FIJACION", "MIGRACION", "VALIDACION_PDFA", "REPLICA", "RENOVACION"
]

_EXPEDIENTE_ID_WS_RE = re.compile(r"\s+")

# Tipo MIME `tipo/subtipo` (RFC 6838 §4.2, juego de caracteres restringido a lo
# que de verdad aparece en un archivo documental). Se valida en el schema y no
# solo se guarda porque un valor mal escrito —"msword", "application/ msword"—
# NO casa con ningún archivo y el barrido no convertiría nada, con la política
# apareciendo como declarada en la pantalla. Es justo el fallo que más importa
# evitar aquí: lo peligroso no es convertir de más, es creer que se convirtió.
_MIME_RE = re.compile(r"^[a-z0-9][a-z0-9!#$&^_.+-]{0,126}/[a-z0-9][a-z0-9!#$&^_.+-]{0,126}$")


def normalizar_mimes(valores: list[str]) -> list[str]:
    """Normaliza y valida una lista de tipos MIME declarada por la entidad.

    Minúsculas (los tipos MIME son case-insensitive, la comparación del barrido
    es exacta), sin espacios y sin repetidos, conservando el orden en que la
    entidad los escribió.
    """
    vistos: list[str] = []
    for crudo in valores:
        valor = crudo.strip().lower()
        if not valor:
            continue
        if not _MIME_RE.match(valor):
            raise ValueError(
                f"{valor!r} no es un tipo MIME válido; se espera la forma tipo/subtipo "
                "(por ejemplo application/msword)"
            )
        if valor not in vistos:
            vistos.append(valor)
    return vistos


def canonicalize_expediente_id(value: str) -> str:
    """Normaliza espacios en blanco de `expediente_id`.

    El gate de purga (`StorageService.purge_for_disposition` →
    `SealRepository.blocking_for_expediente`) y el alcance de un hold llavean por
    IGUALDAD EXACTA de este string contra el `expediente_id` grabado al pedir el
    sello. Sellar y disponer son dos actos independientes: si el string difiriera
    por espacios incidentales, el gate no encontraría el sello y la purga
    procedería sin bloquear. Esta función es la ÚNICA fuente de canonicalización y
    se aplica en ambos extremos.
    """
    canonical = _EXPEDIENTE_ID_WS_RE.sub(" ", value.strip())
    if not canonical:
        raise ValueError("expediente_id no puede quedar vacío tras normalizar espacios")
    return canonical


class PlanCreate(BaseModel):
    formatos_destino: list[str] = Field(default_factory=list)
    # RF-PRE-04: qué formatos declara la entidad en riesgo de obsolescencia —
    # el otro extremo de `formatos_destino`, que ya decía a qué se convierte.
    # Vacío = política no declarada en el plan (el barrido no migra nada de
    # esta entidad, salvo que el despliegue traiga un valor por defecto).
    formatos_origen: list[str] = Field(default_factory=list, max_length=64)
    num_copias: int = Field(default=1, ge=1)
    periodicidad_fixity_dias: int = Field(default=180, ge=1)
    politica_migracion: str | None = None
    contingencia: str | None = None

    @field_validator("formatos_origen")
    @classmethod
    def _normalizar_origen(cls, v: list[str]) -> list[str]:
        return normalizar_mimes(v)


class EstadoResponse(BaseModel):
    """Estado de INSTANCIA de la preservación (no por expediente)."""

    enabled: bool


class PlanResponse(BaseModel):
    id: uuid.UUID
    version: int
    formatos_destino: list[str]
    formatos_origen: list[str]
    num_copias: int
    periodicidad_fixity_dias: int
    politica_migracion: str | None
    contingencia: str | None
    creado_por: str | None
    created_at: datetime


class EventoCreate(BaseModel):
    object_ref: str = Field(..., min_length=1, max_length=255)
    tipo: _TIPO
    # "no_evaluado" (E10 Increment C2a, migración 008): estado HONESTO para
    # VALIDACION_PDFA cuando el validador real no corrió (RF-FIR-15) — nunca
    # implica conformidad ni no-conformidad, distinto de "ok"/"fallo".
    resultado: Literal["ok", "fallo", "no_evaluado"] = "ok"
    hash_before: str | None = Field(default=None, pattern=r"^[0-9a-fA-F]{64}$")
    hash_after: str | None = Field(default=None, pattern=r"^[0-9a-fA-F]{64}$")
    detalle: dict[str, Any] = Field(default_factory=dict)


class EventoInternalCreate(EventoCreate):
    """Cuerpo de `POST /eventos-internal` (AREA-07-05): un evento PREMIS que registra OTRO
    servicio (archive: el fixity-check de la recepción de una transferencia).

    A diferencia de `POST /eventos` (permiso de usuario), aquí no hay persona detrás de la
    petición HTTP: el llamador declara el `agente` —el humano que ejecutó el acto— y el
    token interno prueba que llama un servicio de la red. `dedup_key` hace el POST
    idempotente: la reconciliación de archive reintenta (at-least-once) y no debe duplicar
    el evento en un registro append-only."""

    agente: str | None = Field(default=None, max_length=255)
    dedup_key: str | None = Field(default=None, min_length=1, max_length=255)


class RetentionMixin(BaseModel):
    """Contrato de retención del sellado (RF-PRE-03, ADR-050): o `retain_until` directo, o `retencion_anios` +
    `fecha_inicio` (nunca ambos). `storage-service` no conoce la TRD; el
    llamador (archive-service) aporta el plazo ya resuelto o los insumos.

    `legal_hold` YA NO es un campo del body (AREA-08-07): un freeze de litigio
    fijado al proteger no tiene acto inverso en el contrato de protección y
    bloquea la disposición para siempre. Se declara SOLO por el acto interno
    `POST /legal-hold-internal/fijar` (con motivo, acta y asiento), y la protección
    NACE con `legal_hold = existe algún hold activo del expediente` (C-5/C7: lo resuelve el
    servidor bajo el advisory lock del hold, no el llamador). Enviarlo aquí da 422 en vez de
    ignorarse en silencio (sin `extra="forbid"` general: el resto de campos ajenos, p. ej. un
    `tenant_slug` hostil, se siguen ignorando como antes).

    TERCERA fuente de retención, exclusiva de las otras dos (C-5/C7, ADR-043):
    `retencion_diferida="valoracion_pendiente"` — fondo acumulado cuyo calendario ya venció. El
    objeto se escribe con legal hold y SIN retención (nada irreversible) hasta que el Comité valore
    la TVD. Solo se admite si existe un hold activo `valoracion_pendiente` del expediente
    (comprobado bajo el advisory lock del hold; si no, 409 `retencion_diferida_sin_hold`).
    """

    @model_validator(mode="before")
    @classmethod
    def _rechaza_legal_hold(cls, data: Any) -> Any:
        if isinstance(data, dict) and "legal_hold" in data:
            raise ValueError(
                "legal_hold no se declara al proteger: use el acto interno "
                "POST /legal-hold-internal/fijar (con motivo_tipo, fundamento y acta_ref)"
            )
        return data

    retain_until: datetime | None = None
    retencion_anios: int | None = Field(default=None, ge=1, le=100)
    fecha_inicio: date | None = None
    retencion_diferida: Literal["valoracion_pendiente"] | None = None

    @model_validator(mode="after")
    def _check_retention_source(self) -> RetentionMixin:
        directo = self.retain_until is not None
        derivado_anios = self.retencion_anios is not None
        derivado_fecha = self.fecha_inicio is not None
        if self.retencion_diferida is not None:
            if directo or derivado_anios or derivado_fecha:
                raise ValueError(
                    "retencion_diferida es excluyente: no se combina con retain_until "
                    "ni con retencion_anios/fecha_inicio"
                )
            return self
        if directo and (derivado_anios or derivado_fecha):
            raise ValueError(
                "Especifique retain_until O (retencion_anios + fecha_inicio), no ambos"
            )
        if not directo and not (derivado_anios and derivado_fecha):
            raise ValueError(
                "Debe especificar retain_until, o retencion_anios y fecha_inicio juntos, "
                "o retencion_diferida"
            )
        return self

    def resolve_retain_until_opcional(self) -> datetime | None:
        """``None`` si la retención es diferida (sin fecha); si no, la fecha resuelta."""
        if self.retencion_diferida is not None:
            return None
        return self.resolve_retain_until()

    def resolve_retain_until(self) -> datetime:
        """Fecha de retención resuelta a un `datetime` UTC-aware.

        La rama derivada usa aritmética de AÑOS CALENDARIO (``date.replace(year=...)``),
        no `timedelta(days=365*n)`: un plazo TRD de "5 años desde 2026-01-01" debe
        vencer el 2031-01-01, y no un día antes por culpa de un año bisiesto (2028)
        en medio del intervalo.

        Con `retencion_diferida` NO hay fecha: pedirla es un error de programación (los
        llamadores usan :meth:`resolve_retain_until_opcional`).
        """
        if self.retencion_diferida is not None:
            raise ValueError("retencion_diferida no tiene retain_until")
        if self.retain_until is not None:
            dt = self.retain_until
            return dt if dt.tzinfo is not None else dt.replace(tzinfo=UTC)
        assert self.fecha_inicio is not None and self.retencion_anios is not None
        start = self.fecha_inicio
        try:
            end_date = start.replace(year=start.year + self.retencion_anios)
        except ValueError:
            # 29 de febrero + N años que no caen en bisiesto → 28 de febrero
            # (convención civil estándar para este desbordamiento de fecha).
            end_date = start.replace(month=2, day=28, year=start.year + self.retencion_anios)
        return datetime.combine(end_date, time.min, tzinfo=UTC)


def _safe_arcname(value: str) -> str:
    """Sanea una ruta relativa dentro del ZIP (permite subcarpetas, bloquea
    zip-slip): cada segmento no puede ser vacío, '.', '..' ni contener '\\' o
    caracteres de control. Devuelve la ruta normalizada con '/'."""
    segments: list[str] = []
    for raw in value.replace("\\", "/").split("/"):
        seg = raw.strip()
        if not seg or seg in (".", ".."):
            raise ValueError(f"arcname inválido (segmento {raw!r})")
        if any(ord(c) < 32 for c in seg):
            raise ValueError("arcname no puede contener caracteres de control")
        segments.append(seg)
    if not segments:
        raise ValueError("arcname vacío")
    return "/".join(segments)


class ExportZipItem(BaseModel):
    """Un anexo a incluir en el ZIP de exportación del expediente (E02/export).

    `file_id` localiza el objeto real en `files`; `arcname` es la ruta relativa
    (con subcarpetas) dentro del ZIP — saneada contra zip-slip."""

    file_id: uuid.UUID
    arcname: str = Field(..., min_length=1, max_length=400)

    @field_validator("arcname")
    @classmethod
    def _validate_arcname(cls, value: str) -> str:
        return _safe_arcname(value)


class ExportExtraFile(BaseModel):
    """Un archivo generado por archive (índice XML, manifiesto CSV) a incrustar
    en el ZIP. `contenido_b64` son los bytes en base64."""

    arcname: str = Field(..., min_length=1, max_length=400)
    contenido_b64: str

    @field_validator("arcname")
    @classmethod
    def _validate_arcname(cls, value: str) -> str:
        return _safe_arcname(value)


class ExportZipCreate(BaseModel):
    """Ensambla un ZIP de exportación de expediente a partir de un inventario de
    anexos (`file_id`) + archivos extra generados por archive. NO persiste nada:
    descarga los bytes de MinIO, arma el ZIP y lo devuelve para streaming."""

    items: list[ExportZipItem] = Field(default_factory=list)
    extra_files: list[ExportExtraFile] = Field(default_factory=list)


class EventoResponse(BaseModel):
    id: uuid.UUID
    object_ref: str
    tipo: str
    resultado: str
    hash_before: str | None
    hash_after: str | None
    detalle: dict[str, Any]
    agente: str | None
    ts: datetime


class MigrarFormatoRequest(BaseModel):
    """`POST /api/v1/preservacion/migrar-formato` (E10, RF-PRE-04).

    `perfil` se acota a las variantes **`b`** de PDF/A: las `a`/`u` exigen texto
    etiquetado o Unicode garantizado, y una conversión automática no puede
    prometerlo — ofrecerlas sería declarar una conformidad que el convertidor no
    alcanza."""

    file_id: uuid.UUID
    perfil: Literal["1b", "2b", "3b"] = "2b"


class MigracionResponse(BaseModel):
    """Un registro de la cadena de procedencia.

    `file_id_destino` y `sha256_destino` viajan en `None` cuando la migración no
    produjo una copia admisible — que es la mayor parte de la información útil
    cuando algo va mal."""

    id: uuid.UUID
    file_id_origen: uuid.UUID
    file_id_destino: uuid.UUID | None
    formato_origen: str
    formato_destino: str
    sha256_origen: str
    sha256_destino: str | None
    herramienta: str
    estado: str
    motivo: str | None
    iniciada_por: uuid.UUID | None
    iniciada_at: datetime


# ── Retenciones legales por motivo — acto interno (AREA-08-07, C-5/C7) ─

MotivoHold = Literal[
    "judicial",
    "disciplinario",
    "fiscal",
    "administrativo",
    "ddhh_memoria_historica",
    "valoracion_pendiente",
]


class HoldFijarRequest(BaseModel):
    """Fija una retención legal sobre un expediente (`POST /legal-hold-internal/fijar`).

    Solo por la ruta interna (`X-Internal-Token`): lo orquesta archive-service, que es quien decide
    el permiso y comprueba el acto administrativo. `fundamento` y `acta_ref` son OBLIGATORIOS y
    viajan al asiento: un freeze que bloquea la disposición final (Ley 594/2000) sin acto que lo
    respalde es un bloqueo arbitrario. No exige sellos: se puede congelar lo que todavía no
    tiene índice (los sellos que nazcan después heredan el hold)."""

    model_config = ConfigDict(extra="forbid")

    expediente_id: str = Field(..., min_length=1, max_length=255)
    motivo_tipo: MotivoHold
    fundamento: str = Field(..., min_length=10, max_length=2000)
    acta_ref: str = Field(..., min_length=1, max_length=255)

    @field_validator("expediente_id")
    @classmethod
    def _canonicalize_expediente_id(cls, value: str) -> str:
        return canonicalize_expediente_id(value)


class HoldFijarResponse(BaseModel):
    hold_id: uuid.UUID
    # `False` = ya existía un hold `valoracion_pendiente` activo del expediente (idempotente).
    creado: bool
    # Sellos del expediente que recibieron el hold en este acto.
    objetos_afectados: int


class HoldLevantarRequest(BaseModel):
    """Levanta UN hold (`POST /legal-hold-internal/{hold_id}/levantar`).

    `motivo_tipo_esperado` es la CONFIRMACIÓN del motivo: si no coincide con el del hold, 409
    `motivo_no_coincide`. Un acto no puede levantar el hold de otro."""

    model_config = ConfigDict(extra="forbid")

    motivo_tipo_esperado: MotivoHold
    fundamento: str = Field(..., min_length=10, max_length=2000)
    acta_ref: str = Field(..., min_length=1, max_length=255)

    @model_validator(mode="after")
    def _criterio_ddhh(self) -> HoldLevantarRequest:
        # Mismo criterio que archive-service (`FUNDAMENTO_MIN_LEVANTAR_DDHH`): defensa en
        # profundidad, la ruta interna también lo exige.
        if self.motivo_tipo_esperado == "ddhh_memoria_historica" and len(self.fundamento.strip()) < 50:
            raise ValueError(
                "levantar una retención por DDHH / memoria histórica exige el acto de la "
                "autoridad competente explicado en al menos 50 caracteres"
            )
        return self


class HoldLevantarResponse(BaseModel):
    hold_id: uuid.UUID
    # Sellos cuyo legal hold se liberó (0 mientras quede otro hold activo o retención diferida).
    objetos_liberados_s3: int
    holds_restantes: int


class HoldItem(BaseModel):
    hold_id: uuid.UUID
    expediente_id: str
    motivo_tipo: MotivoHold
    fundamento: str
    acta_ref: str
    fijado_por: uuid.UUID | None
    fijado_at: datetime
    levantado_por: uuid.UUID | None = None
    levantado_at: datetime | None = None
    levantado_fundamento: str | None = None
    levantado_acta_ref: str | None = None


class FijarRetencionRequest(BaseModel):
    """Fija la PRIMERA retención de los sellos diferidos (`valoracion_pendiente`) del
    expediente (valoración CT). Nunca toca un sello con fecha. Años calendario desde
    `fecha_inicio`, igual que `RetentionMixin`."""

    model_config = ConfigDict(extra="forbid")

    expediente_id: str = Field(..., min_length=1, max_length=255)
    retencion_anios: int = Field(..., ge=1, le=100)
    fecha_inicio: date

    @field_validator("expediente_id")
    @classmethod
    def _canonicalize_expediente_id(cls, value: str) -> str:
        return canonicalize_expediente_id(value)

    def resolve_retain_until(self) -> datetime:
        start = self.fecha_inicio
        try:
            end_date = start.replace(year=start.year + self.retencion_anios)
        except ValueError:
            end_date = start.replace(month=2, day=28, year=start.year + self.retencion_anios)
        return datetime.combine(end_date, time.min, tzinfo=UTC)
