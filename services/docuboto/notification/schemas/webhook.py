# OrpycaMCP — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
# Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
# Contacto: aurigadl@gmail.com
#
# Software libre: este archivo se distribuye bajo la Licencia Pública General
# Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
# conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
# SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.

"""Schemas de suscripciones de webhooks (E11, ADR-018)."""

import uuid
from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field, HttpUrl, field_validator

from docuboto.config import notification as settings
from notification.core.webhook_security import validate_webhook_target


class WebhookCreate(BaseModel):
    # Recortar, descartar tipos de evento vacíos y tratar un secreto en blanco
    # como «sin secreto» lo hacía solo el proxy de la pantalla (ADR-056). Por la
    # API, `secret: ""` se cifraba y cada entrega se firmaba con una clave vacía:
    # una firma que cualquiera puede calcular, presentada como autenticación.
    model_config = ConfigDict(str_strip_whitespace=True)

    url: HttpUrl
    event_types: list[str] = Field(default_factory=list)  # vacío = todos
    secret: str | None = Field(default=None, max_length=255)

    @field_validator("event_types")
    @classmethod
    def _sin_tipos_vacios(cls, value: list[str]) -> list[str]:
        return [t for t in value if t]

    @field_validator("secret")
    @classmethod
    def _secreto_en_blanco_es_ninguno(cls, value: str | None) -> str | None:
        return value or None

    @field_validator("url")
    @classmethod
    def _reject_internal_target(cls, value: HttpUrl) -> HttpUrl:
        """Rechaza destinos internos/no enrutables (hallazgo Media SSRF).

        Validación RÁPIDA sin resolución DNS (`resolve=False`) — ver el
        docstring de `app.core.webhook_security` para por qué la resolución
        completa se hace en cada intento de entrega y no aquí.
        """
        try:
            validate_webhook_target(
                str(value),
                allow_private=settings.webhook_allow_private_targets,
                resolve=False,
            )
        except ValueError as exc:
            raise ValueError(str(exc)) from exc
        return value


class WebhookResponse(BaseModel):
    id: uuid.UUID
    url: str
    event_types: list[str]
    active: bool
    created_at: datetime


class WebhookEntregaResponse(BaseModel):
    """Una fila de la constancia de entregas (`webhook_entregas`). Nunca lleva el cuerpo."""

    id: uuid.UUID
    entrega_id: uuid.UUID
    fase: str
    webhook_id: uuid.UUID
    url_destino: str
    url_sha256: str  # SHA-256 del ORIGEN (scheme://host:port), no del URL completo
    event_id: str | None
    event_type: str
    intento: int
    body_sha256: str
    recortado: bool
    firmado: bool
    resultado: str | None
    http_status: int | None
    error: str | None
    at: datetime
