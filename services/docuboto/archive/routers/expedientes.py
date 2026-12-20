# OrpycaMCP — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
# Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
# Contacto: aurigadl@gmail.com
#
# Software libre: este archivo se distribuye bajo la Licencia Pública General
# Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
# conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
# SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.

from __future__ import annotations

import uuid
from datetime import date

import asyncpg
from fastapi import (
    APIRouter,
    Depends,
    Header,
    HTTPException,
    Query,
    Request,
    Response,
    status,
)
from fastapi.responses import StreamingResponse
from orpycamcp_common.clearance import require_vetted_permission as require_permission
from orpycamcp_common.database import get_vetted_conn as get_db_conn
from orpycamcp_common.rbac import resolve_caller_clearance

from archive.core.actor import Actor, require_actor
from archive.schemas.archive import (
    BatchLinkRequest,
    BatchLinkResult,
    EventoPreservacionResponse,
    ExpedienteCreate,
    ExpedienteDisposicionResult,
    ExpedienteEventoResponse,
    ExpedienteIndice,
    ExpedienteRadicadoResponse,
    ExpedienteResponse,
    ExpedienteSearchHit,
    ExpedienteSearchResponse,
    ExpedienteUpdate,
    HistorialAccesoEntry,
    PublicacionRequest,
    PublicacionResponse,
    RadicadoLink,
    RolAutorizado,
    SealResponse,
)
from archive.schemas.retencion_legal import (
    LegalHoldFijado,
    LegalHoldFijarRequest,
    LegalHoldItem,
    LegalHoldLevantado,
    LegalHoldLevantarRequest,
)
from archive.services.archive_service import ArchiveService
from archive.services.metadata_service import MetadataValidationError
from archive.services.retencion_legal_service import RetencionLegalService

router = APIRouter(prefix="/api/v1/expedientes", tags=["expedientes"])


def _require_tenant(x_tenant_slug: str | None = Header(default=None)) -> str:
    if not x_tenant_slug:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={
                "error": "missing_tenant",
                "detail": "Falta la cabecera X-Tenant-Slug",
                "status": 400,
            },
        )
    return x_tenant_slug


def _optional_user(request: Request) -> uuid.UUID | None:
    """Identidad opcional: sale de `request.state.usuario`, no de `X-User-Id`."""
    from orpycamcp_common.usuario import id_opcional

    return id_opcional(request)

def _optional_canal(request: Request) -> str:
    """Canal de auditoría: lo decide `UsuarioActualMiddleware`, no una cabecera
    del cliente. Sin persona => 'system' (no se audita como consulta de alguien)."""
    from orpycamcp_common.usuario import canal_de

    return canal_de(request)


@router.post(
    "",
    response_model=ExpedienteResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Create an expediente",
    # Nivel CRUD: `api.md` declara 1=leer 2=editar 3=crear/borrar, y el
    # `min_crud` por defecto es 1 — así que omitirlo deja una ESCRITURA
    # abierta a quien tiene el permiso en modo lectura. Destapado en B13:
    # el usuario `consulta` (nivel 1) editó los metadatos de un expediente.
    # Los pares del propio router lo delataban: excluir un radicado exigía
    # 3 y vincularlo no exigía nada; cerrar exigía 3 y crear no.
    dependencies=[Depends(require_permission("USUA_PERM_EXPEDIENTE", min_crud=3))],
)
async def create_expediente(
    payload: ExpedienteCreate,
    tenant_slug: str = Depends(_require_tenant),
    opened_by: uuid.UUID | None = Depends(_optional_user),
    conn: asyncpg.Connection = Depends(get_db_conn),
) -> ExpedienteResponse:
    service = ArchiveService(conn, tenant_slug)
    try:
        return await service.create_expediente(payload, opened_by)
    except MetadataValidationError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail={
                "error": "metadata_validation_failed",
                "detail": str(exc),
                "status": 422,
                # Propiedad que incumple (`a.b`), para marcar el control.
                **({"field": exc.field} if exc.field else {}),
            },
        )


@router.get(
    "",
    response_model=list[ExpedienteResponse],
    summary="List expedientes",
    dependencies=[Depends(require_permission("USUA_PERM_EXPEDIENTE"))],
)
async def list_expedientes(
    response: Response,
    exp_status: str | None = Query(default=None, alias="status"),
    page: int = Query(default=1, ge=1),
    size: int = Query(default=20, ge=1, le=100),
    tenant_slug: str = Depends(_require_tenant),
    user_id: uuid.UUID | None = Depends(_optional_user),
    canal: str = Depends(_optional_canal),
    conn: asyncpg.Connection = Depends(get_db_conn),
) -> list[ExpedienteResponse]:
    # No-read-up (RF-SEG-08): antes este listado no filtraba por `nivel_seguridad`
    # — cualquier portador de USUA_PERM_EXPEDIENTE enumeraba expedientes
    # RESERVADA/CLASIFICADA. Mismo criterio que `get_expediente`/`search_expedientes`.
    service = ArchiveService(conn, tenant_slug)
    items, total = await service.list_expedientes(
        status=exp_status, page=page, size=size, user_id=user_id, canal=canal
    )
    response.headers["X-Total-Count"] = str(total)
    return items


@router.get(
    "/{expediente_id}/export.zip",
    summary="Exportar el expediente como ZIP (índice XML + manifiesto + anexos)",
    dependencies=[Depends(require_permission("USUA_PERM_EXPEDIENTE"))],
)
async def export_expediente(
    expediente_id: uuid.UUID,
    tenant_slug: str = Depends(_require_tenant),
    user_id: uuid.UUID | None = Depends(_optional_user),
    canal: str = Depends(_optional_canal),
    conn: asyncpg.Connection = Depends(get_db_conn),
) -> Response:
    # No-read-up (RF-SEG-08): 404 si el expediente supera el clearance del
    # llamante; si es visible, se exporta su contenido (bytes ensamblados por
    # storage-service). El nombre de archivo usa el `code` del expediente.
    service = ArchiveService(conn, tenant_slug)
    stream, filename = await service.export_expediente_zip(
        expediente_id, user_id=user_id, canal=canal
    )
    headers = {"Content-Disposition": f'attachment; filename="{filename}"'}
    if stream.content_length is not None:
        headers["Content-Length"] = str(stream.content_length)
    return StreamingResponse(stream.iter_bytes(), media_type="application/zip", headers=headers)


@router.get(
    "/search",
    response_model=ExpedienteSearchResponse,
    summary="Full-text search of expedientes (E09, ADR-014)",
    dependencies=[Depends(require_permission("USUA_PERM_EXPEDIENTE"))],
)
async def search_expedientes(
    request: Request,
    response: Response,
    q: str | None = Query(default=None, min_length=2, description="Texto (opcional)"),
    exp_status: str | None = Query(default=None, alias="status"),
    date_from: date | None = Query(default=None),
    date_to: date | None = Query(default=None),
    page: int = Query(default=1, ge=1),
    size: int = Query(default=20, ge=1, le=100),
    tenant_slug: str = Depends(_require_tenant),
    user_id: uuid.UUID | None = Depends(_optional_user),
    canal: str = Depends(_optional_canal),
    conn: asyncpg.Connection = Depends(get_db_conn),
) -> ExpedienteSearchResponse:
    metadata_filter = {
        k[len("meta.") :]: v
        for k, v in request.query_params.items()
        if k.startswith("meta.") and k != "meta."
    }
    # Pasa por ArchiveService (antes llamaba al repositorio directo) para dejar
    # la traza AGREGADA de consulta (RF-BUS-10) con el mismo criterio que
    # `list_expedientes` — ver `ArchiveService.search_expedientes`.
    rows, total = await ArchiveService(conn, tenant_slug).search_expedientes(
        q=q,
        status=exp_status,
        date_from=date_from,
        date_to=date_to,
        metadata_filter=metadata_filter or None,
        page=page,
        size=size,
        user_id=user_id,
        canal=canal,
    )
    response.headers["X-Total-Count"] = str(total)
    return ExpedienteSearchResponse(
        query=q,
        total=total,
        hits=[ExpedienteSearchHit(**dict(r)) for r in rows],
        page=page,
        size=size,
    )


@router.post(
    "/{expediente_id}/close",
    response_model=ExpedienteDisposicionResult,
    summary="Close expediente and materialize TRD disposition (E02)",
    dependencies=[Depends(require_permission("USUA_PERM_EXPEDIENTE", min_crud=3))],
)
async def close_expediente(
    expediente_id: uuid.UUID,
    tenant_slug: str = Depends(_require_tenant),
    # H-D: identidad única resuelta en `app.core.actor.require_actor` —
    # X-User-Id es SIEMPRE la fuente de verdad, sin el fallback `or
    # x_username` de antes (código en la práctica inalcanzable, ya que
    # `require_permission(min_crud=3)` ya exige X-User-Id para autorizar, pero
    # que dejaba la puerta abierta a escribir una identidad inconsistente con
    # la de `transferencias.py` -- mismo funcionario, dos identidades según la
    # ruta). `actor.username` queda disponible si se necesitara como atributo
    # descriptivo, nunca como identidad.
    actor: Actor = Depends(require_actor),
    conn: asyncpg.Connection = Depends(get_db_conn),
) -> ExpedienteDisposicionResult:
    # `actor_id` es estrictamente X-User-Id (UUID de auth_users.id): es lo que
    # signature-service exige para sellar el índice (E06 Inc.1, RF-FIR-11/12).
    # Sin él la firma no se intenta y el índice queda 'pendiente_firma' — el
    # cierre no se bloquea (decisión del usuario, RT-16). Con `require_actor`
    # fail-closed, `actor.audit_actor` ya nunca es None en este handler.
    #
    # Respuesta estrecha (`ExpedienteDisposicionResult`), NO el expediente
    # completo: la disposición es ortogonal al clearance de lectura del
    # llamante (RF-SEG-08 Opción B) — devolver `ExpedienteResponse` aquí
    # exigiría propagar `user_id` para gatear la lectura, lo que produciría
    # un 404 espurio para quien tiene permiso de disposición pero no
    # clearance de lectura, pese a que el cierre ya se comprometió.
    return await ArchiveService(conn, tenant_slug).close_expediente(
        expediente_id, actor.audit_actor, actor_id=actor.audit_actor
    )


@router.post(
    "/{expediente_id}/publicacion",
    response_model=PublicacionResponse,
    summary="Acto de publicación de oficio del expediente (Ley 1712/2014 art. 12)",
    # Mismo permiso que decide la RESERVA (`PERM_RECLASIFICAR`) con nivel de
    # escritura, igual que el gemelo de document-service: publicar y clasificar
    # son las dos caras de la competencia sobre el régimen de acceso. Repartirlas
    # entre permisos distintos dejaría publicar a quien no puede desclasificar.
    dependencies=[Depends(require_permission("PERM_RECLASIFICAR", min_crud=3))],
)
async def set_publicacion_expediente(
    expediente_id: uuid.UUID,
    payload: PublicacionRequest,
    tenant_slug: str = Depends(_require_tenant),
    actor: Actor = Depends(require_actor),
    canal: str = Depends(_optional_canal),
    conn: asyncpg.Connection = Depends(get_db_conn),
) -> PublicacionResponse:
    """Publica el expediente de oficio, o retira su publicación.

    Este servicio conservaba `_PUBLIC = "nivel_seguridad = 1"` mientras
    document-service ya exigía el acto: el OAI EAD multinivel difundía todo
    expediente no clasificado, que es el valor por defecto. La corrección del
    art. 12 se había aplicado a un canal de tres.
    """
    # `actor.id` (UUID) para resolver el clearance; `actor.audit_actor` (el mismo
    # UUID como texto) para el asiento. La distinción no es cosmética: el helper
    # de identidad existe justo para que el mismo funcionario no acabe con dos
    # identidades según la ruta.
    clearance = await resolve_caller_clearance(conn, actor.id)
    resultado = await ArchiveService(conn, tenant_slug).set_publicacion(
        expediente_id,
        payload.publicar,
        payload.fundamento,
        clearance,
        actor=actor.audit_actor,
        canal=canal,
    )
    return PublicacionResponse(**resultado)


@router.get(
    "/{expediente_id}/legal-holds",
    response_model=list[LegalHoldItem],
    summary="Listar las retenciones legales (holds) del expediente, activas y levantadas",
    # Misma potestad que fijarlas/levantarlas (acto de custodia, no de operación diaria),
    # en lectura: USUA_PERM_ADMIN crud>=1. El clearance va en el WHERE de la lectura del
    # expediente (404 neutro).
    dependencies=[Depends(require_permission("USUA_PERM_ADMIN", min_crud=1))],
)
async def list_legal_holds_expediente(
    expediente_id: uuid.UUID,
    tenant_slug: str = Depends(_require_tenant),
    actor: Actor = Depends(require_actor),
    conn: asyncpg.Connection = Depends(get_db_conn),
) -> list[LegalHoldItem]:
    clearance = await resolve_caller_clearance(conn, actor.id)
    return await RetencionLegalService(conn, tenant_slug).listar(expediente_id, clearance)


@router.post(
    "/{expediente_id}/legal-holds",
    response_model=LegalHoldFijado,
    status_code=status.HTTP_201_CREATED,
    summary="Fijar una retención legal (hold) POR MOTIVO sobre el expediente",
    # Acto administrativo de custodia, no de operación diaria: nivel de ADMIN con
    # escritura. El permiso de operar expedientes (USUA_PERM_EXPEDIENTE) es el que
    # hoy tiene cualquier tramitador y NO basta para congelar la disposición.
    dependencies=[Depends(require_permission("USUA_PERM_ADMIN", min_crud=3))],
)
async def fijar_legal_hold_expediente(
    expediente_id: uuid.UUID,
    payload: LegalHoldFijarRequest,
    tenant_slug: str = Depends(_require_tenant),
    actor: Actor = Depends(require_actor),
    canal: str = Depends(_optional_canal),
    conn: asyncpg.Connection = Depends(get_db_conn),
) -> LegalHoldFijado:
    """Congela la disposición final del expediente por un motivo (`judicial`, `disciplinario`,
    `fiscal`, `administrativo`). Existe aunque el expediente aún no tenga sellos: los que
    nazcan después lo heredan. `valoracion_pendiente` es del sistema (422 `hold_de_sistema`).
    `404` neutro si el expediente no existe o supera el clearance del llamante."""
    clearance = await resolve_caller_clearance(conn, actor.id)
    return await RetencionLegalService(conn, tenant_slug).fijar(
        expediente_id, payload, clearance, actor=actor.audit_actor, canal=canal
    )


@router.post(
    "/{expediente_id}/legal-holds/{hold_id}/levantar",
    response_model=LegalHoldLevantado,
    summary="Levantar UNA retención legal del expediente (confirmando su motivo)",
    dependencies=[Depends(require_permission("USUA_PERM_ADMIN", min_crud=3))],
)
async def levantar_legal_hold_expediente(
    expediente_id: uuid.UUID,
    hold_id: uuid.UUID,
    payload: LegalHoldLevantarRequest,
    tenant_slug: str = Depends(_require_tenant),
    actor: Actor = Depends(require_actor),
    canal: str = Depends(_optional_canal),
    conn: asyncpg.Connection = Depends(get_db_conn),
) -> LegalHoldLevantado:
    """Levanta UN hold por su `hold_id`. `motivo_tipo` es la confirmación del motivo (409
    `motivo_no_coincide`). Los objetos se liberan en S3 solo si no queda otro hold activo
    (`holds_restantes`). `valoracion_pendiente` no se levanta a mano (409 `hold_de_sistema`)."""
    clearance = await resolve_caller_clearance(conn, actor.id)
    return await RetencionLegalService(conn, tenant_slug).levantar(
        expediente_id, hold_id, payload, clearance, actor=actor.audit_actor, canal=canal
    )


@router.post(
    "/{expediente_id}/transfer",
    response_model=ExpedienteDisposicionResult,
    summary="Transfer expediente (closed → transferred) (E02)",
    dependencies=[Depends(require_permission("USUA_PERM_EXPEDIENTE", min_crud=3))],
)
async def transfer_expediente(
    expediente_id: uuid.UUID,
    tenant_slug: str = Depends(_require_tenant),
    # H-D: mismo helper único que `close_expediente` — ver su comentario.
    actor: Actor = Depends(require_actor),
    conn: asyncpg.Connection = Depends(get_db_conn),
) -> ExpedienteDisposicionResult:
    # Misma razón que `close_expediente`: respuesta estrecha, ortogonal al
    # clearance de lectura (RF-SEG-08 Opción B) — ver
    # `schemas.archive.ExpedienteDisposicionResult`.
    #
    # H2: la identidad (X-User-Id, fuente única — H-D) YA la exige
    # `require_permission(min_crud=3)` arriba para autorizar — antes este
    # handler ni siquiera la declaraba y un cambio de custodia irreversible
    # quedaba sin responsable identificado en la hoja de ruta/audit_log.
    return await ArchiveService(conn, tenant_slug).transfer_expediente(
        expediente_id, actor=actor.audit_actor
    )


@router.get(
    "/{expediente_id}/foliado",
    response_model=ExpedienteIndice,
    summary="Read the written foliation of an expediente (ADR-055 §3)",
    dependencies=[Depends(require_permission("USUA_PERM_EXPEDIENTE"))],
)
async def get_foliado(
    expediente_id: uuid.UUID,
    tenant_slug: str = Depends(_require_tenant),
    user_id: uuid.UUID | None = Depends(_optional_user),
    conn: asyncpg.Connection = Depends(get_db_conn),
) -> ExpedienteIndice:
    return await ArchiveService(conn, tenant_slug).get_foliado(expediente_id, user_id)


@router.post(
    "/{expediente_id}/foliado",
    response_model=ExpedienteIndice,
    summary="Write the foliation of an expediente (ADR-055 §3)",
    dependencies=[Depends(require_permission("USUA_PERM_EXPEDIENTE", min_crud=2))],
)
async def post_foliado(
    expediente_id: uuid.UUID,
    tenant_slug: str = Depends(_require_tenant),
    user_id: uuid.UUID | None = Depends(_optional_user),
    conn: asyncpg.Connection = Depends(get_db_conn),
) -> ExpedienteIndice:
    return await ArchiveService(conn, tenant_slug).foliate_expediente(
        expediente_id, user_id=user_id, refoliate=False
    )


@router.post(
    "/{expediente_id}/foliado/refoliate",
    response_model=ExpedienteIndice,
    summary="Rewrite the foliation of an expediente (ADR-055 §3)",
    dependencies=[Depends(require_permission("USUA_PERM_EXPEDIENTE", min_crud=3))],
)
async def post_refoliate(
    expediente_id: uuid.UUID,
    tenant_slug: str = Depends(_require_tenant),
    user_id: uuid.UUID | None = Depends(_optional_user),
    conn: asyncpg.Connection = Depends(get_db_conn),
) -> ExpedienteIndice:
    return await ArchiveService(conn, tenant_slug).foliate_expediente(
        expediente_id, user_id=user_id, refoliate=True
    )


@router.get(
    "/{expediente_id}",
    response_model=ExpedienteResponse,
    summary="Get expediente by ID (includes linked radicados)",
    dependencies=[Depends(require_permission("USUA_PERM_EXPEDIENTE"))],
)
async def get_expediente(
    expediente_id: uuid.UUID,
    tenant_slug: str = Depends(_require_tenant),
    user_id: uuid.UUID | None = Depends(_optional_user),
    canal: str = Depends(_optional_canal),
    conn: asyncpg.Connection = Depends(get_db_conn),
) -> ExpedienteResponse:
    service = ArchiveService(conn, tenant_slug)
    return await service.get_expediente(expediente_id, user_id, canal=canal)


@router.get(
    "/{expediente_id}/seals",
    response_model=list[SealResponse],
    summary="Sellos del expediente, mediado (no-read-up, ADR-050/RF-SEG-08)",
    dependencies=[Depends(require_permission("USUA_PERM_EXPEDIENTE"))],
)
async def get_seals(
    expediente_id: uuid.UUID,
    tenant_slug: str = Depends(_require_tenant),
    user_id: uuid.UUID | None = Depends(_optional_user),
    canal: str = Depends(_optional_canal),
    conn: asyncpg.Connection = Depends(get_db_conn),
) -> list[SealResponse]:
    """Los sellos del expediente (el del cierre y los que vengan después) con sus
    artefactos. Resuelve el clearance del llamante contra el `nivel_seguridad`
    VIGENTE del expediente y SOLO ENTONCES lee los sellos — 404 neutro si el
    expediente no existe o no es visible (RF-SEG-08, ver `ArchiveService.get_seals`).
    Lista vacía si aún no hay sello. La lectura exitosa deja pista de acceso
    (`archive.seals_viewed`, RF-BUS-10)."""
    service = ArchiveService(conn, tenant_slug)
    sellos = await service.get_seals(expediente_id, user_id, canal)
    return [SealResponse(**s) for s in sellos]


@router.get(
    "/{expediente_id}/preservacion/eventos",
    response_model=list[EventoPreservacionResponse],
    summary="Eventos PREMIS de preservación del expediente, mediado (no-read-up, E10/RF-SEG-08)",
    dependencies=[Depends(require_permission("USUA_PERM_EXPEDIENTE"))],
)
async def get_eventos_preservacion(
    expediente_id: uuid.UUID,
    tenant_slug: str = Depends(_require_tenant),
    user_id: uuid.UUID | None = Depends(_optional_user),
    canal: str = Depends(_optional_canal),
    conn: asyncpg.Connection = Depends(get_db_conn),
) -> list[EventoPreservacionResponse]:
    """Único punto de acceso EXTERNO a los eventos de preservación de UN
    expediente: `GET /preservacion/eventos` en storage-service ahora exige
    `X-Internal-Token` (D-02) — el gateway lo enruta pero NO reenvía ese
    token, así que una llamada externa directa recibe 401; este endpoint es
    la única vía externa. Resuelve el clearance del llamante contra el
    `nivel_seguridad` VIGENTE del expediente (storage-service no lo modela) y
    SOLO ENTONCES media la lectura hacia storage-service, filtrando por
    `object_ref=str(expediente_id)` — 404 neutro si el expediente no existe o
    no es visible para el llamante (RF-SEG-08, ver
    `ArchiveService.get_eventos_preservacion`). Una lista vacía es una
    respuesta legítima (expediente visible sin actividad de preservación
    todavía), no un 404. La lectura exitosa deja pista de acceso
    (`archive.preservacion_eventos_consultados`, RF-BUS-10).

    Alcance: los eventos keyed por `object_ref=expediente_id` y por el `file_id`
    de los anexos visibles de sus radicados vigentes."""
    service = ArchiveService(conn, tenant_slug)
    eventos = await service.get_eventos_preservacion(expediente_id, user_id, canal)
    return [EventoPreservacionResponse(**e) for e in eventos]


@router.get(
    "/{expediente_id}/historial-acceso",
    response_model=list[HistorialAccesoEntry],
    summary="Historial de acceso (lecturas) al expediente/índice (E15 perfil v4, R3-b)",
    dependencies=[Depends(require_permission("USUA_PERM_EXPEDIENTE"))],
)
async def get_historial_acceso(
    expediente_id: uuid.UUID,
    response: Response,
    page: int = Query(default=1, ge=1),
    size: int = Query(default=20, ge=1, le=100),
    tenant_slug: str = Depends(_require_tenant),
    user_id: uuid.UUID | None = Depends(_optional_user),
    conn: asyncpg.Connection = Depends(get_db_conn),
) -> list[HistorialAccesoEntry]:
    # Atestado en el índice firmado como `<pistaAuditoria>` (referencia
    # estable, sin contenido) — este endpoint es la consulta real, filtrada
    # por tenant + object_ref y paginada, con no-read-up (404 si el expediente
    # supera el clearance del llamante, ANTES de tocar audit_log).
    service = ArchiveService(conn, tenant_slug)
    items, total = await service.get_historial_acceso(
        expediente_id, user_id, page=page, size=size
    )
    response.headers["X-Total-Count"] = str(total)
    return items


@router.get(
    "/{expediente_id}/roles-autorizados",
    response_model=list[RolAutorizado],
    summary="Snapshot vivo de grupos autorizados a leer el expediente (E15 perfil v4, R4-b)",
    dependencies=[Depends(require_permission("USUA_PERM_EXPEDIENTE"))],
)
async def get_roles_autorizados(
    expediente_id: uuid.UUID,
    tenant_slug: str = Depends(_require_tenant),
    user_id: uuid.UUID | None = Depends(_optional_user),
    conn: asyncpg.Connection = Depends(get_db_conn),
) -> list[RolAutorizado]:
    # Deliberadamente NO firmado / NO incrustado en el índice (la matriz RBAC
    # cambia con el tiempo) — el índice solo referencia la POLÍTICA estable
    # (`<politicaAcceso clearanceMinimo=…>`), este endpoint expone la matriz
    # VIVA (grupos concretos) fuera de la firma.
    service = ArchiveService(conn, tenant_slug)
    return await service.get_roles_autorizados(expediente_id, user_id)


@router.get(
    "/{expediente_id}/eventos",
    response_model=list[ExpedienteEventoResponse],
    summary="Hoja de ruta append-only del expediente (E02 §9, RF-EXP-09)",
    dependencies=[Depends(require_permission("USUA_PERM_EXPEDIENTE"))],
)
async def list_expediente_eventos(
    expediente_id: uuid.UUID,
    tenant_slug: str = Depends(_require_tenant),
    user_id: uuid.UUID | None = Depends(_optional_user),
    conn: asyncpg.Connection = Depends(get_db_conn),
) -> list[ExpedienteEventoResponse]:
    # Canal B / hoja de ruta operativa: acotada por la visibilidad del expediente para el
    # clearance del llamante (E08 §9 / RF-SEG-08); NO restringida a administrador.
    service = ArchiveService(conn, tenant_slug)
    return await service.list_eventos(expediente_id, user_id)


@router.patch(
    "/{expediente_id}",
    response_model=ExpedienteResponse,
    summary="Update expediente metadata (name/description/trd_serie_id) — does not transition status",
    # Nivel CRUD: `api.md` declara 1=leer 2=editar 3=crear/borrar, y el
    # `min_crud` por defecto es 1 — así que omitirlo deja una ESCRITURA
    # abierta a quien tiene el permiso en modo lectura. Destapado en B13:
    # el usuario `consulta` (nivel 1) editó los metadatos de un expediente.
    # Los pares del propio router lo delataban: excluir un radicado exigía
    # 3 y vincularlo no exigía nada; cerrar exigía 3 y crear no.
    dependencies=[Depends(require_permission("USUA_PERM_EXPEDIENTE", min_crud=2))],
)
async def update_expediente(
    expediente_id: uuid.UUID,
    payload: ExpedienteUpdate,
    tenant_slug: str = Depends(_require_tenant),
    actor: uuid.UUID | None = Depends(_optional_user),
    conn: asyncpg.Connection = Depends(get_db_conn),
) -> ExpedienteResponse:
    # El ciclo de vida (open→closed→transferred) transita EXCLUSIVAMENTE por
    # POST /{id}/close y POST /{id}/transfer (ambos crud>=3) — este PATCH ya no
    # acepta `status` en absoluto (`ExpedienteUpdate` con `extra="forbid"`, ver
    # su docstring): era una ruta alterna sin auditoría, sin disposición TRD
    # materializada, sin índice final y sin la guarda TOCTOU de
    # `transition_expediente` (Ley 594/2000 arts. 22-24; Acuerdo AGN 001/2024
    # art. 4.3.2.4).
    service = ArchiveService(conn, tenant_slug)
    return await service.update_expediente(expediente_id, payload, actor)


@router.post(
    "/{expediente_id}/radicados",
    response_model=ExpedienteRadicadoResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Link a radicado to an expediente",
    # Nivel CRUD: `api.md` declara 1=leer 2=editar 3=crear/borrar, y el
    # `min_crud` por defecto es 1 — así que omitirlo deja una ESCRITURA
    # abierta a quien tiene el permiso en modo lectura. Destapado en B13:
    # el usuario `consulta` (nivel 1) editó los metadatos de un expediente.
    # Los pares del propio router lo delataban: excluir un radicado exigía
    # 3 y vincularlo no exigía nada; cerrar exigía 3 y crear no.
    dependencies=[Depends(require_permission("USUA_PERM_EXPEDIENTE", min_crud=2))],
)
async def link_radicado(
    expediente_id: uuid.UUID,
    payload: RadicadoLink,
    tenant_slug: str = Depends(_require_tenant),
    user_id: uuid.UUID | None = Depends(_optional_user),
    conn: asyncpg.Connection = Depends(get_db_conn),
) -> ExpedienteRadicadoResponse:
    # `user_id` (M2, RF-SEG-08): resuelve el clearance real del llamante para
    # acotar la respuesta cuando no puede LEER el expediente — la vinculación
    # en sí SIEMPRE se ejecuta (ortogonal al clearance, ver
    # `ArchiveService.link_radicado`).
    service = ArchiveService(conn, tenant_slug)
    return await service.link_radicado(expediente_id, payload, user_id)


@router.post(
    "/{expediente_id}/radicados/batch",
    response_model=BatchLinkResult,
    summary="Inclusión masiva de radicados a un expediente (paridad legado)",
    # Nivel CRUD: `api.md` declara 1=leer 2=editar 3=crear/borrar, y el
    # `min_crud` por defecto es 1 — así que omitirlo deja una ESCRITURA
    # abierta a quien tiene el permiso en modo lectura. Destapado en B13:
    # el usuario `consulta` (nivel 1) editó los metadatos de un expediente.
    # Los pares del propio router lo delataban: excluir un radicado exigía
    # 3 y vincularlo no exigía nada; cerrar exigía 3 y crear no.
    dependencies=[Depends(require_permission("USUA_PERM_EXPEDIENTE", min_crud=2))],
)
async def link_radicados_batch(
    expediente_id: uuid.UUID,
    payload: BatchLinkRequest,
    tenant_slug: str = Depends(_require_tenant),
    user_id: uuid.UUID | None = Depends(_optional_user),
    conn: asyncpg.Connection = Depends(get_db_conn),
) -> BatchLinkResult:
    # `user_id` (M2, RF-SEG-08): ver `link_radicado` — misma respuesta acotada.
    return await ArchiveService(conn, tenant_slug).link_radicados_batch(
        expediente_id, payload.radicados, user_id
    )


@router.delete(
    "/{expediente_id}/radicados/{radicado_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Excluir (soft-delete) un radicado del expediente",
    dependencies=[Depends(require_permission("USUA_PERM_EXPEDIENTE", min_crud=3))],
)
async def unlink_radicado(
    expediente_id: uuid.UUID,
    radicado_id: uuid.UUID,
    causal: str = Query(..., min_length=1, max_length=500),
    tenant_slug: str = Depends(_require_tenant),
    actor: uuid.UUID | None = Depends(_optional_user),
    conn: asyncpg.Connection = Depends(get_db_conn),
) -> None:
    # La causal es obligatoria y se cuenta sin los blancos de los extremos:
    # excluir un radicado es un acto con consecuencias archivísticas y el hueco
    # que deja en el índice tiene que quedar motivado. Antes solo lo exigía el
    # proxy de la pantalla; quien llamaba a la API directamente excluía sin motivo.
    causal = causal.strip()
    if not causal:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail={
                "error": "causal_requerida",
                "detail": "El motivo de la exclusión es obligatorio.",
                "status": 422,
            },
        )
    # E15 perfil v3 (RT-15 art. 4.3.2.3): la exclusión es SOFT-DELETE — el
    # vínculo permanece marcado 'excluido' para que el índice muestre el
    # hueco trazable, en vez de un DELETE físico. `actor` (X-User-Id de quien
    # excluye) se propaga a la hoja de ruta + audit_log (trazabilidad del
    # agente responsable, Ley 594/2000; Ac. AGN 001/2024 art. 4.3.2.3).
    service = ArchiveService(conn, tenant_slug)
    await service.unlink_radicado(expediente_id, radicado_id, causal=causal, actor=actor)
