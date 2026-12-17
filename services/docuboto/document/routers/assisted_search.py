# OrpycaMCP — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
# Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
# Contacto: aurigadl@gmail.com
#
# Software libre: este archivo se distribuye bajo la Licencia Pública General
# Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
# conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
# SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.

"""Búsqueda asistida y antecedentes (ADR-045, ADR-046, ADR-055 §7).

Eran `/knowledge/search` y `/knowledge/antecedentes`; viven en document porque su
respuesta, sin proveedor, es el texto completo de los radicados que ya busca
`GET /api/v1/search`. Con la entidad enviando al proveedor (`ppi`), buscar delega
en la pasarela (`knowledge.api.delegated_search`), cada cita se rechequea y, si el
proveedor no responde, vuelve el índice local.

La bandera de la entidad y ``PERM_CONOCIMIENTO`` (ADR-037) gobiernan las dos rutas,
como antes: la bandera primero, porque «la entidad no lo tiene» gana a «usted no
tiene el permiso».
"""

from __future__ import annotations

import re
import uuid
from typing import Any, Literal

import asyncpg
from fastapi import APIRouter, Depends, HTTPException, Request, status
from orpycamcp_common.clearance import get_actor
from orpycamcp_common.clearance import require_actor_permission as require_permission
from orpycamcp_common.database import get_tenant_conn
from orpycamcp_common.usuario import canal_de, id_opcional, slug_de
from pydantic import BaseModel, Field, model_validator

from document.services.search_service import search_radicados
from knowledge import api as knowledge_api
from knowledge.api import require_asistente_habilitado

router = APIRouter(prefix="/api/v1/search", tags=["search"])

#: Etiqueta de origen de todo lo que responde el respaldo sin proveedor.
LOCAL_INDEX: Literal["local_index"] = "local_index"


async def _full_text(
    conn: Any, *, tenant_slug: str, actor: uuid.UUID | None, canal: str, q: str, size: int
) -> list[dict[str, Any]]:
    """Texto completo COMO el usuario: la misma consulta que `GET /api/v1/search`.

    Aplica el RBAC y el no-read-up sobre el nivel vivo del radicado, así que aquí no
    se duplica ninguna barrera (ADR-046 §2).
    """
    _total, hits = await search_radicados(
        conn, tenant_slug=tenant_slug, caller_id=actor, canal=canal, q=q, size=size
    )
    return [h.model_dump(mode="json") for h in hits]


async def _texto(request: Request, conn: Any, *, q: str, size: int) -> list[dict[str, Any]]:
    """Fail-closed: si la búsqueda no responde, 503, nunca una lista vacía que parezca «no hay»."""
    try:
        return await _full_text(
            conn,
            tenant_slug=slug_de(request),
            actor=id_opcional(request),
            canal=canal_de(request),
            q=q,
            size=size,
        )
    except (asyncpg.PostgresError, OSError):
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={
                "error": "search_unavailable",
                "detail": "La búsqueda de texto completo no está disponible",
                "status": 503,
            },
        ) from None


# --- POST /api/v1/search/semantic ----------------------------------------------


class SemanticSearchRequest(BaseModel):
    query: str = Field(..., min_length=2)
    top_k: int = Field(default=5, ge=1, le=50)
    record_ref: uuid.UUID | None = None


class SemanticSearchHit(BaseModel):
    id: uuid.UUID
    source_type: str
    source_ref: str
    texto: str
    metadata: dict[str, Any]
    score: float
    origin: Literal["local_index", "ppi"] = LOCAL_INDEX


def _hit_local(hit: dict[str, Any]) -> SemanticSearchHit:
    return SemanticSearchHit(
        id=hit["id"],
        source_type="radicado",
        source_ref=hit["tracking_number"],
        texto=hit["subject"],
        metadata={
            k: hit.get(k)
            for k in ("doc_type", "doc_class", "sender_name", "sender_entity", "status", "registered_at")
        },
        score=float(hit.get("rank") or 0.0),
    )


def _hit_delegado(hallazgo: knowledge_api.Hallazgo) -> SemanticSearchHit:
    return SemanticSearchHit(
        id=hallazgo.id,
        source_type="radicado",
        source_ref=hallazgo.tracking,
        texto=hallazgo.texto,
        metadata={"page": hallazgo.page, "attachment_ref": hallazgo.attachment_ref},
        score=hallazgo.score,
        origin="ppi",
    )


@router.post(
    "/semantic",
    response_model=list[SemanticSearchHit],
    dependencies=[
        Depends(require_asistente_habilitado),
        Depends(require_permission("PERM_CONOCIMIENTO")),
        Depends(get_actor),
    ],
)
async def semantic_search(
    payload: SemanticSearchRequest,
    request: Request,
    conn: Any = Depends(get_tenant_conn),
) -> list[SemanticSearchHit]:
    delegados = await knowledge_api.delegated_search(
        conn,
        tenant_slug=slug_de(request),
        actor=await get_actor(request),
        text=payload.query,
        limit=payload.top_k,
        scope=payload.record_ref,
    )
    if delegados is not None:
        return [_hit_delegado(h) for h in delegados]
    hits = await _texto(request, conn, q=payload.query, size=payload.top_k)
    return [_hit_local(h) for h in hits]


# --- POST /api/v1/search/precedents --------------------------------------------

PRECEDENTS_ADVISORY = (
    "Resultados del índice local (búsqueda de texto completo de los radicados): son "
    "pistas a confirmar, no la fuente autoritativa. Verifique cada hecho contra el "
    "radicado fuente (`source_ref`) antes de afirmarlo."
)
PRECEDENTS_ADVISORY_PPI = (
    "Resultados del proveedor de inteligencia, ya rechequeados contra el registro. "
    "Verifique cada hecho contra el radicado fuente (`source_ref`) antes de afirmarlo."
)


class PrecedentsRequest(BaseModel):
    """Exactamente uno de ``query``/``radicado_ref`` (XOR, validado abajo)."""

    query: str | None = Field(default=None, min_length=2)
    radicado_ref: str | None = Field(default=None, min_length=1)
    source_type: str = Field(default="radicado", min_length=1, max_length=40)
    top_k: int = Field(default=5, ge=1, le=20)

    @model_validator(mode="after")
    def _check_query_xor_radicado_ref(self) -> PrecedentsRequest:
        if bool(self.query) == bool(self.radicado_ref):
            raise ValueError(
                "Indique exactamente uno de 'query' o 'radicado_ref' (no ambos, no ninguno)"
            )
        return self


class Precedent(BaseModel):
    source_type: str
    source_ref: str
    snippet: str
    score: float


class PrecedentsResponse(BaseModel):
    antecedentes: list[Precedent]
    advisory: str = PRECEDENTS_ADVISORY
    origin: Literal["local_index", "ppi"] = LOCAL_INDEX


def _source_not_found() -> HTTPException:
    """404 neutro: no distingue «no existe» de «existe pero excede su clearance»
    (anti-oráculo, RF-SEG-08); la búsqueda como el usuario ya los colapsa."""
    return HTTPException(
        status_code=status.HTTP_404_NOT_FOUND,
        detail={
            "error": "antecedente_source_not_found",
            "detail": "No se encontró un antecedente para esa referencia",
            "status": 404,
        },
    )


#: Palabras del asunto que cuentan como término de búsqueda del pivote.
_PALABRA = re.compile(r"[^\W\d_]{4,}")
_MAX_TERMINOS = 8


def _consulta_desde_asunto(asunto: str) -> str:
    """Consulta OR con las palabras significativas del asunto del pivote.

    `websearch_to_tsquery` exige TODAS las palabras por defecto, y otro radicado casi
    nunca repite el asunto entero: con «or» entre términos, `ts_rank` ordena por
    cuántas comparte.
    """
    terminos = list(dict.fromkeys(p.lower() for p in _PALABRA.findall(asunto)))[:_MAX_TERMINOS]
    return " or ".join(terminos)


@router.post(
    "/precedents",
    response_model=PrecedentsResponse,
    dependencies=[
        Depends(require_asistente_habilitado),
        Depends(require_permission("PERM_CONOCIMIENTO")),
        Depends(get_actor),
    ],
)
async def precedents(
    payload: PrecedentsRequest,
    request: Request,
    conn: Any = Depends(get_tenant_conn),
) -> PrecedentsResponse:
    """Antecedentes por texto o por radicado, citados con su ``source_ref``."""
    excluir: str | None = None
    texto: str | None = payload.query
    if payload.radicado_ref is not None:
        if payload.source_type != "radicado":
            raise _source_not_found()
        candidatos = await _texto(request, conn, q=payload.radicado_ref, size=5)
        pivote = next(
            (h for h in candidatos if h["tracking_number"] == payload.radicado_ref), None
        )
        if pivote is None:
            raise _source_not_found()
        texto = _consulta_desde_asunto(pivote["subject"])
        if not texto:
            return PrecedentsResponse(antecedentes=[])
        excluir = str(pivote["id"])

    assert texto is not None  # query, o el asunto del pivote
    # top_k + 1: el propio pivote suele ser el mejor resultado y se excluye.
    limite = payload.top_k + 1 if excluir is not None else payload.top_k
    delegados = await knowledge_api.delegated_search(
        conn,
        tenant_slug=slug_de(request),
        actor=await get_actor(request),
        text=texto,
        limit=limite,
    )
    if delegados is not None:
        hallazgos = [h for h in delegados if str(h.id) != excluir][: payload.top_k]
        return PrecedentsResponse(
            antecedentes=[
                Precedent(source_type="radicado", source_ref=h.tracking, snippet=h.texto, score=h.score)
                for h in hallazgos
            ],
            advisory=PRECEDENTS_ADVISORY_PPI,
            origin="ppi",
        )

    hits = await _texto(request, conn, q=texto, size=limite)
    hits = [h for h in hits if str(h["id"]) != excluir][: payload.top_k]
    return PrecedentsResponse(
        antecedentes=[
            Precedent(
                source_type="radicado",
                source_ref=h["tracking_number"],
                snippet=h["subject"],
                score=float(h.get("rank") or 0.0),
            )
            for h in hits
        ]
    )
