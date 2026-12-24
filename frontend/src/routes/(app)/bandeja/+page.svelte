<!--
  Docuboto — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
  Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
  Contacto: aurigadl@gmail.com

  Software libre: este archivo se distribuye bajo la Licencia Pública General
  Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
  conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
  SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.
-->

<!--
  /bandeja — Bandeja unificada de radicados (T-08, RF-UI-03).

  Criterio de hecho: filtrar y abrir el detalle (drawer) NO provoca
  navegación a otra pantalla. Todo ocurre en esta vista.

  Filtros soportados por el backend (/api/v1/documents):
    - doc_type: E (Entrada) | S (Salida) | I (Interno)
    - status: registered | distributed | in_progress | closed

  Filtros NO disponibles en /documents pero sí en /search (T-11):
    - date_from, date_to, dest_dept_code, q (texto libre)
    → Implementar en T-11; aquí solo los que el backend soporta directamente.

  Acciones inline implementadas (T-08; anular, devolver, responder y VoBo
  también, contra /api/v1/… por el proxy BFF único, ADR-056):
    - Ver detalle en drawer (sin navegar)
    - El estado del radicado NO se edita aquí (ADR-028): lo mueve el flujo en
      el backend. Desde el detalle, el POSEEDOR del paso activo puede «Marcar en
      trámite» (marcar_leido) y «Finalizar trámite» (cierra, irreversible).
-->
<script>
  import { onMount, tick } from "svelte";
  import { goto } from "$app/navigation";
  import { page } from "$app/state";
  import { toStore } from "svelte/store";
  import { setBreadcrumbs } from "$lib/stores/ui.js";
  import { crearContextoDependencias } from "$lib/stores/dependencias.js";
  import { mapaNombres } from "$lib/utils/dependenciaNombre.js";
  import { permissions, permissionLevels, userId, sessionUser } from "$lib/stores/auth.js";
  import { notifyError, notifySuccess } from "$lib/stores/notifications.js";
  // Las llamadas van a /api/v1/… por el proxy BFF único, que pone el token de la
  // cookie httpOnly en el servidor — el token nunca llega al cliente (D-05, ADR-056).
  import AnulacionModal from "$lib/components/features/bandeja/AnulacionModal.svelte";
  import BandejaDetalle from "$lib/components/features/bandeja/BandejaDetalle.svelte";
  import BandejaLista from "$lib/components/features/bandeja/BandejaLista.svelte";
  import BarraAcciones from "$lib/components/features/bandeja/BarraAcciones.svelte";
  import CrearCadenaModal from "$lib/components/features/bandeja/CrearCadenaModal.svelte";
  import DevolverModal from "$lib/components/features/bandeja/DevolverModal.svelte";
  import ReclasificarModal from "$lib/components/features/bandeja/ReclasificarModal.svelte";
  import ResponderModal from "$lib/components/features/bandeja/ResponderModal.svelte";
  import VistoBuenoModal from "$lib/components/features/bandeja/VistoBuenoModal.svelte";
  import Drawer from "$lib/components/ui/Drawer.svelte";
  import CadenaFirmaModal from "$lib/components/features/firmas/CadenaFirmaModal.svelte";
  import WorkflowBoard from "$lib/components/workflow/WorkflowBoard.svelte";
  import FinalizarTramiteModal from "$lib/components/workflow/FinalizarTramiteModal.svelte";
  import { codigosDeDependenciasDelUsuario, poseiaUltimoPaso } from "$lib/utils/tenencia.js";
  import AsignarModal from "$lib/components/workflow/AsignarModal.svelte";
  import DisposicionRadicadoDrawer from "$lib/components/features/disposicion/DisposicionRadicadoDrawer.svelte";
  import PublicacionRadicadoDrawer from "$lib/components/features/publicacion/PublicacionRadicadoDrawer.svelte";
  import { mensajeError } from "$lib/utils/apiError.js";
  import { causalesDe } from "$lib/utils/causal.js";
  import {
    CRUD_HISTORIAL,
    NIVEL_DOBLE_FIRMA_DEFECTO,
    PLAZO_MAX_MESES_DEFECTO,
    puedeSolicitar,
    tieneNivelReclasificar,
  } from "$lib/utils/reserva.js";

  /** @type {import('./$types').PageData} */
  export let data;

  // ---------------------------------------------------------------------------
  // Estado local de la bandeja
  // ---------------------------------------------------------------------------

  /** @type {import('$lib/types/api.js').DocumentResponse[]} */
  let documents = data.documents ?? [];
  let total = data.total ?? 0;
  let loading = false;

  // ---------------------------------------------------------------------------
  // T-Fase1: conmutador de vista (tablero de distribución / lista / pendientes
  // del equipo). Resuelto EN SSR por query param (?vista=) — ver
  // bandeja/+page.server.js. Los enlaces de las pestañas son <a href="…">
  // normales (ver `vistaHref`, que preserva doc_type/status/page): SvelteKit
  // los intercepta como navegación cliente (sin recarga completa) pero
  // vuelven a ejecutar `load`, así el deep-link siempre resuelve el mismo
  // estado en servidor y cliente.
  // ---------------------------------------------------------------------------
  $: vista = data.vista ?? "tablero";
  // ADR-032: el valor del selector es el CÓDIGO (se envía); la etiqueta, el nombre.
  // Contexto POR PÁGINA (no store de módulo: en SSR se compartiría entre tenants).
  // Catálogo COMPLETO (con inactivas) para pintar nombres; los selectores usan solo activas.
  const nombresDependencia = crearContextoDependencias(data.dependenciasTodas ?? data.dependencias);
  $: nombresDependencia.set(mapaNombres(data.dependenciasTodas ?? data.dependencias));
  $: dependenciaOptions = (data.dependencias ?? []).map((d) => ({
    value: String(d.codigo),
    label: `${d.sigla ? d.sigla + " — " : ""}${d.nombre}`,
  }));

  // Causales del catálogo del tenant, separadas por el acto al que pertenecen
  // (`ambito`, migración tenant 008). El filtro vive en `$lib/utils/causal.js`
  // porque su fallo es silencioso: si deja de filtrar, este modal ofrece una
  // causal de anulación como causal de devolución sin que nada lo delate.
  $: causalesDevolucion = causalesDe(data.causales, "devolucion");
  $: causalesAnulacion = causalesDe(data.causales, "anulacion");

  /**
   * href de las pestañas del conmutador de vista: preserva doc_type/status/
   * page vigentes en la URL y solo cambia `vista` — así ir de Lista a
   * Tablero y volver a Lista NO descarta los filtros que el operador ya
   * había puesto (hallazgo de revisión UX Fase 1, #1).
   * @param {string} targetVista
   */
  function vistaHref(targetVista) {
    const params = new URLSearchParams(page.url.search);
    params.set("vista", targetVista);
    return `?${params.toString()}`;
  }

  // Filtros activos — resincronizados desde la URL (D-05, mismo patrón que
  // expedientes/+page.svelte): así atrás/adelante del navegador y una
  // recarga completa siempre reflejan el mismo estado que ve el servidor.
  let filterDocType = "";
  let filterStatus = "";
  let currentPage = 1;
  const pageSize = 20;

  /** @param {{docType?: string, status?: string, page?: number}|undefined} filters */
  function syncFiltersFromUrl(filters) {
    filterDocType = filters?.docType ?? "";
    filterStatus = filters?.status ?? "";
    currentPage = filters?.page ?? 1;
  }

  $: syncFiltersFromUrl(data.initialFilters);

  /**
   * Construye la URL de navegación para un cambio de filtro/página,
   * preservando el resto de los parámetros vigentes (p. ej. `vista`).
   * Es SOLO para reflejar el estado en la URL (deep-link/bookmarkeable) —
   * el dato en pantalla lo trae `loadDocuments()` (GET /api/v1/documents por
   * el BFF, D-05). No se leen los datos que devuelve el `load()` que
   * este `goto()` vuelve a ejecutar, así que no hay bucle entre el load del
   * servidor y esta escritura del cliente (#1 de la revisión UX Fase 1).
   * @param {{docType: string, status: string, page: number}} filters
   */
  function buildFilterUrl({ docType, status, page: pageNum }) {
    const params = new URLSearchParams(page.url.search);
    if (docType) params.set("doc_type", docType);
    else params.delete("doc_type");
    if (status) params.set("status", status);
    else params.delete("status");
    if (pageNum > 1) params.set("page", String(pageNum));
    else params.delete("page");
    const qs = params.toString();
    return qs ? `?${qs}` : "?";
  }

  /** @param {{docType: string, status: string, page: number}} filters */
  function syncUrl(filters) {
    // replaceState: no llenar el historial con cada tecleo de filtro/página
    // (el usuario esperaría que "Atrás" lo saque de la bandeja, no que lo
    // pasee por sus propios filtros). reset: false: la escritura de la
    // URL no debe robarle el foco al operador ni saltar el scroll.
    goto(buildFilterUrl(filters), { replaceState: true, reset: false });
  }

  // ---------------------------------------------------------------------------
  // Drawer de detalle
  // ---------------------------------------------------------------------------
  let drawerOpen = false;
  /** @type {import('$lib/types/api.js').DocumentResponse|null} */
  let selectedDoc = null;

  // Metadatos del radicado (B6-25): la plantilla activa de su tipo documental da
  // las etiquetas. Se carga al abrir el detalle; si falla, los datos se muestran
  // con su clave cruda y se avisa.
  /** @type {any} */
  let metaDocSchema = null;
  let metaDocCargando = false;
  let metaDocError = "";
  let metaDocTipoCargado = "";
  let metaDocPeticion = 0;
  $: metaDocClaves =
    selectedDoc?.metadata && typeof selectedDoc.metadata === "object"
      ? Object.keys(selectedDoc.metadata)
      : [];
  $: if (
    typeof window !== "undefined" &&
    metaDocClaves.length > 0 &&
    selectedDoc?.doc_class &&
    metaDocTipoCargado !== selectedDoc.doc_class
  ) {
    cargarPlantillaMetadatosDoc(selectedDoc.doc_class);
  }
  /** @param {string} tipo */
  async function cargarPlantillaMetadatosDoc(tipo) {
    metaDocTipoCargado = tipo;
    // Contador: una respuesta tardía de un documento anterior no pisa la del actual.
    const mio = ++metaDocPeticion;
    metaDocCargando = true;
    metaDocError = "";
    metaDocSchema = null;
    try {
      const res = await fetch(
        `/api/v1/metadata/templates?${new URLSearchParams({ tipo_documental: tipo })}`,
      );
      const lista = await res.json().catch(() => null);
      if (!res.ok || !Array.isArray(lista)) throw new Error("plantilla");
      if (mio !== metaDocPeticion) return;
      metaDocSchema = lista.find((t) => t?.activo)?.json_schema ?? null;
    } catch {
      if (mio !== metaDocPeticion) return;
      // `metaDocTipoCargado` se queda fijado: si no, el bloque reactivo reintentaría
      // en bucle contra un backend caído. El aviso explica el degradado.
      metaDocError =
        "No se pudo cargar la plantilla del tipo documental: se muestran los metadatos con su nombre técnico.";
    } finally {
      if (mio === metaDocPeticion) metaDocCargando = false;
    }
  }
  let detailLoading = false;

  // Estado de la anulación del radicado abierto en el drawer (si tiene una),
  // para que el solicitante vea en qué quedó su solicitud (T-Fase0 anulaciones).
  // GET /api/v1/documents/{id}/anulacion.
  /** @type {import('$lib/types/api.js').AnulacionResponse|null} */
  let anulacionStatus = null;
  let anulacionStatusLoading = false;

  // T-ASIGNAR: si el radicado abierto en el drawer YA tiene un paso de flujo
  // activo (GET /api/v1/workflows/{id}/current). Determina si "Asignar a flujo" es
  // una acción válida aquí (solo aplica a radicados SIN paso — para los que ya
  // tienen uno existe "Trasladar" en el Tablero). null = aún no se sabe (carga
  // en curso o la consulta falló con un error distinto de 404): en ese caso NO
  // se ofrece el botón, para no afirmar algo que la pantalla no puede saber.
  /** @type {boolean|null} */
  let hasActiveStep = null;
  let hasActiveStepLoading = false;
  // Paso activo del radicado del drawer (GET /current): de su TENENCIA dependen
  // «Marcar en trámite», «Finalizar trámite» y «Devolver» (ADR-028).
  /** @type {import('$lib/types/api.js').FlowStepResponse|null} */
  let currentStep = null;
  let modalFinalizar = false;
  /** Pasos del radicado (GET /history): solo se piden SIN paso activo, para el
   * caso «poseía el último paso» de Finalizar (ADR-028 R12). */
  let historialPasos = [];

  // F6: Salidas que responden a este radicado (GET /documents/{id}/respuestas,
  // no-read-up ya aplicado por document-service). Sección "Respuestas" del detalle.
  /** @type {import('$lib/types/api.js').RespuestaItem[]} */
  let respuestas = [];
  let respuestasLoading = false;

  // Actores CONGELADOS del radicado (E01, RF-RAD-05). Hasta ahora el vínculo se
  // escribía al radicar y NO lo leía ninguna pantalla: el detalle mostraba
  // `sender_name`, que solo lleva al principal, así que una Salida con tres
  // destinatarios se veía idéntica a una con uno. Lo que se pinta aquí es la
  // copia congelada —a quién iba dirigido ESTE radicado—, no la ficha vigente
  // del catálogo; `tercero_id` viaja por si alguien quiere ir a ella.
  /** @type {import('$lib/types/api.js').ActorRadicado[]} */
  let actores = [];
  let actoresLoading = false;

  // ---------------------------------------------------------------------------
  // Acciones inline
  // ---------------------------------------------------------------------------
  let actionLoading = false;

  // ---------------------------------------------------------------------------
  // T-08b: estado de modales de operador
  // ---------------------------------------------------------------------------
  let modalAnulacion = false;
  let modalDevolver = false;
  let modalResponder = false;
  let modalVoBo = false;
  let modalCrearCadena = false;
  let modalAsignar = false;
  let modalCadenaFirma = false;

  // ---------------------------------------------------------------------------
  // T-RECLASIFICAR: modal de reclasificación de nivel de seguridad (RF-SEG-08)
  // ---------------------------------------------------------------------------
  let modalReclasificar = false;

  // C-2 (ADR-039): solicitud de desclasificación VIVA del radicado abierto en el
  // drawer (la más reciente con `estado_efectivo` pendiente), o `null`.
  /** @type {any|null} */
  let descPendiente = null;
  let descLoading = false;
  let descRetirando = false;
  /** @type {HTMLElement | undefined} Título de la página: destino de foco estable. */
  let tituloEl;

  // ---------------------------------------------------------------------------
  // Breadcrumbs
  // ---------------------------------------------------------------------------
  onMount(() => {
    setBreadcrumbs([{ label: "Bandeja de radicados" }]);
  });

  // ---------------------------------------------------------------------------
  // Carga de datos
  // ---------------------------------------------------------------------------

  /**
   * Carga la página actual de radicados con los filtros activos.
   * GET /api/v1/documents: lista sin envoltorio y el total en `X-Total-Count`.
   */
  async function loadDocuments() {
    loading = true;
    try {
      const params = new URLSearchParams({
        page: String(currentPage),
        size: String(pageSize),
      });
      if (filterDocType) params.set("doc_type", filterDocType);
      if (filterStatus) params.set("status", filterStatus);

      const res = await fetch(`/api/v1/documents?${params}`);
      const result = await res.json();
      if (!res.ok) {
        throw result;
      }
      documents = Array.isArray(result) ? result : [];
      total = Number(res.headers.get("X-Total-Count") ?? documents.length);
    } catch (err) {
      notifyError(mensajeError(err, "Error al cargar los radicados."));
    } finally {
      loading = false;
    }
  }

  // ---------------------------------------------------------------------------
  // Filtros
  // ---------------------------------------------------------------------------

  function applyFilters() {
    currentPage = 1;
    loadDocuments();
    syncUrl({ docType: filterDocType, status: filterStatus, page: 1 });
  }

  function clearFilters() {
    filterDocType = "";
    filterStatus = "";
    currentPage = 1;
    loadDocuments();
    syncUrl({ docType: "", status: "", page: 1 });
  }

  // ---------------------------------------------------------------------------
  // Paginación
  // ---------------------------------------------------------------------------

  $: totalPages = Math.ceil(total / pageSize);

  function goToPage(targetPage) {
    if (targetPage < 1 || targetPage > totalPages) return;
    currentPage = targetPage;
    loadDocuments();
    syncUrl({ docType: filterDocType, status: filterStatus, page: targetPage });
  }

  // ---------------------------------------------------------------------------
  // Drawer de detalle
  // ---------------------------------------------------------------------------

  /**
   * id → username para nombrar al responsable (`flujo_usuario` es un auth_users.id).
   * Carga perezosa y UNA sola vez por sesión de la pantalla. `/auth/users/pickable` exige
   * PERM_RADI: quien solo tiene PERM_TRAMITAR no la llama (sería un 403 en cada apertura)
   * y, si la llamada falla por lo que sea, tampoco se repite ni se avisa: el detalle dice
   * «a cargo de un responsable de la dependencia» (responsableTexto) en vez de un error.
   * @type {Record<string,string>}
   */
  let usuariosPorId = {};
  let usuariosPorIdIntentado = false;
  async function cargarUsuariosPorId() {
    if (usuariosPorIdIntentado || !$permissions.includes("PERM_RADI")) return;
    usuariosPorIdIntentado = true;
    try {
      const res = await fetch("/api/v1/auth/users/pickable?size=500");
      const result = await res.json();
      if (!res.ok) throw result;
      usuariosPorId = Object.fromEntries(
        (Array.isArray(result) ? result : []).map(
          (/** @type {{id:string; username:string}} */ u) => [u.id, u.username],
        ),
      );
    } catch {
      // Silencioso a propósito (ver arriba): no se reintenta en cada apertura.
    }
  }

  /**
   * Abre el drawer con el detalle completo del radicado.
   * Si el item ya está en el listado usamos esos datos; luego cargamos el
   * detalle completo (con anexos, metadata) en background.
   * GET /api/v1/documents/{id} por el BFF — el token permanece en el servidor.
   * Acepta un objeto parcial (ver openDrawerFromStep): el fetch de detalle de
   * abajo reemplaza `selectedDoc` con el `DocumentResponse` completo apenas llega.
   * @param {Pick<import('$lib/types/api.js').DocumentResponse, 'id'> & Partial<import('$lib/types/api.js').DocumentResponse>} doc
   */
  async function openDrawer(doc) {
    // El detalle completo llega abajo (fetch); hasta entonces el drawer puede
    // mostrar un doc parcial (ver openDrawerFromStep) sin romper el tipo de
    // `selectedDoc` en el resto del componente.
    selectedDoc = /** @type {import('$lib/types/api.js').DocumentResponse} */ (doc);
    drawerOpen = true;
    anulacionStatus = null;
    hasActiveStep = null;
    currentStep = null;

    // Cargar detalle completo (incluye anexos y metadata)
    detailLoading = true;
    try {
      const res = await fetch(`/api/v1/documents/${encodeURIComponent(doc.id)}`);
      const result = await res.json();
      if (!res.ok) throw result;
      selectedDoc = result;
      if (result?.flujo_usuario) void cargarUsuariosPorId();
    } catch (err) {
      notifyError(mensajeError(err, "No se pudo cargar el detalle del radicado."));
    } finally {
      detailLoading = false;
    }

    // Estado de anulación (si el radicado tiene una solicitud, en cualquier
    // estado): 404 es el caso normal (nunca se solicitó anulación) y no se
    // notifica como error — solo se omite la sección.
    anulacionStatusLoading = true;
    try {
      const res = await fetch(`/api/v1/documents/${encodeURIComponent(doc.id)}/anulacion`);
      if (res.ok) {
        anulacionStatus = await res.json();
      } else {
        anulacionStatus = null;
      }
    } catch {
      anulacionStatus = null;
    } finally {
      anulacionStatusLoading = false;
    }

    // Solicitud de desclasificación pendiente (solo si el radicado está en el
    // nivel que exige segunda persona). No bloquea el resto del detalle.
    void cargarDesclasificacion(doc.id);

    // ¿Ya tiene un paso de flujo? Determina si "Asignar a flujo" aplica aquí
    // (T-ASIGNAR). GET /api/v1/workflows/{id}/current: 200 = tiene paso activo,
    // 404 no_active_step = no tiene (caso normal, no se notifica como error).
    // Cualquier otro resultado (403, 5xx, red caída) deja hasActiveStep en
    // null — no se ofrece el botón, pero tampoco se afirma que no tiene paso.
    await cargarPasoActual(doc.id);

    // F6: Salidas que responden a este radicado. Lista vacía es el caso normal
    // (no toda Entrada tiene respuesta vinculada) — no se notifica como error.
    respuestasLoading = true;
    try {
      const res = await fetch(`/api/v1/documents/${encodeURIComponent(doc.id)}/respuestas`);
      respuestas = res.ok ? await res.json() : [];
    } catch {
      respuestas = [];
    } finally {
      respuestasLoading = false;
    }

    // Actores del radicado. Lista vacía es un caso legítimo —un Interno no
    // tiene actores externos, y los radicados anteriores al modelo tampoco—,
    // así que no se avisa como error: la sección sencillamente no aparece.
    actoresLoading = true;
    try {
      const res = await fetch(`/api/v1/terceros/radicado/${encodeURIComponent(doc.id)}/actores`);
      const datos = res.ok ? await res.json() : [];
      actores = Array.isArray(datos) ? datos : [];
    } catch {
      actores = [];
    } finally {
      actoresLoading = false;
    }
  }

  /**
   * Carga el paso activo del radicado (`GET /current`): 200 = lo hay, 404
   * `no_active_step` = no (caso normal). Cualquier otro resultado deja el estado
   * en «no se sabe» (null) y NO se ofrece ningún acto: no se afirma lo que la
   * pantalla no puede saber.
   * @param {string} docId
   */
  async function cargarPasoActual(docId) {
    hasActiveStepLoading = true;
    try {
      const res = await fetch(`/api/v1/workflows/${encodeURIComponent(docId)}/current`);
      if (res.status === 200) {
        currentStep = await res.json().catch(() => null);
        hasActiveStep = true;
        historialPasos = [];
      } else {
        currentStep = null;
        hasActiveStep = res.status === 404 ? false : null;
        historialPasos = hasActiveStep === false ? await cargarHistorialPasos(docId) : [];
      }
    } catch {
      currentStep = null;
      hasActiveStep = null;
    } finally {
      hasActiveStepLoading = false;
    }
  }

  /** Pasos del radicado; ante cualquier fallo, null (ni Finalizar ni Asignar: fail-closed). */
  async function cargarHistorialPasos(docId) {
    try {
      const res = await fetch(`/api/v1/workflows/${encodeURIComponent(docId)}/history`);
      if (!res.ok) return null;
      const datos = await res.json().catch(() => null);
      return Array.isArray(datos?.steps) ? datos.steps : null;
    } catch {
      return null;
    }
  }

  /**
   * Carga la solicitud de desclasificación pendiente del radicado del drawer.
   * Solo aplica con el radicado en el nivel que exige segunda persona y con el
   * permiso de historial; una lista vacía es el caso normal (no se avisa).
   * @param {string} id
   */
  async function cargarDesclasificacion(id) {
    descPendiente = null;
    if (!puedeVerHistorialDesc || Number(selectedDoc?.nivel_seguridad ?? 0) < umbralDobleFirma) {
      return;
    }
    descLoading = true;
    try {
      const res = await fetch(`/api/v1/documents/${encodeURIComponent(id)}/desclasificacion`);
      const lista = res.ok ? await res.json() : [];
      // El drawer pudo cambiar de radicado mientras se esperaba la respuesta.
      if (selectedDoc?.id !== id) return;
      descPendiente =
        (Array.isArray(lista) ? lista : []).find((r) => r?.estado_efectivo === "pendiente") ?? null;
    } catch {
      descPendiente = null;
    } finally {
      descLoading = false;
    }
  }

  /** Retira la propia solicitud pendiente (el backend exige que sea de quien la hizo). */
  async function retirarDesclasificacion() {
    if (!descPendiente || descRetirando) return;
    descRetirando = true;
    try {
      const res = await fetch(
        `/api/v1/desclasificaciones/${encodeURIComponent(descPendiente.id)}/retirar`,
        { method: "POST", headers: { "Content-Type": "application/json" }, body: "{}" },
      );
      const result = await res.json().catch(() => ({}));
      if (!res.ok) throw result;
      notifySuccess("Solicitud de desclasificación retirada. El nivel del radicado no cambió.");
      descPendiente = null;
    } catch (/** @type {any} */ err) {
      notifyError(mensajeError(err, "No se pudo retirar la solicitud."));
    } finally {
      descRetirando = false;
    }
  }

  function closeDrawer() {
    drawerOpen = false;
    selectedDoc = null;
    descPendiente = null;
    anulacionStatus = null;
    currentStep = null;
    historialPasos = [];
    hasActiveStep = null;
    hasActiveStepLoading = false;
    respuestas = [];
    respuestasLoading = false;
    actores = [];
    actoresLoading = false;
  }

  /**
   * Abre el modal de "Asignar a flujo" para el radicado actualmente en el drawer.
   * Cierra el drawer ANTES de abrir el modal — mismo patrón que
   * openModalReclasificar: no apilar focus traps (A11y, frontend/CLAUDE.md).
   * No se llama a closeDrawer() porque esa función anula `selectedDoc`, que
   * AsignarModal necesita como prop `radicado` mientras está abierto.
   */
  function openModalAsignar() {
    drawerOpen = false;
    modalAsignar = true;
  }

  /**
   * Cierra el modal de "Asignar a flujo" devolviendo el foco al título de la
   * página — el disparador vivía en el drawer ya cerrado, así que el retorno
   * de foco nativo del Modal caería en <body> (patrón de cerrarModalReclasificar).
   */
  function cerrarModalAsignar() {
    modalAsignar = false;
    tick().then(() => tituloEl?.focus());
  }

  /**
   * El paso de flujo se creó desde el drawer de detalle.
   * POST /api/v1/workflows/assign se ejecuta dentro de AsignarModal; aquí solo se
   * cierra y se refresca (mismo patrón que las demás acciones de operador).
   */
  async function onAsignarSuccess() {
    modalAsignar = false;
    await loadDocuments();
    tick().then(() => tituloEl?.focus());
  }

  /**
   * A3 (revisión UX): "Ver detalle" en una tarjeta del tablero abre el mismo
   * cajón que la vista Lista. FlowStepResponse no trae el asunto del
   * documento (limitación real del contrato, ver WorkflowBoard.svelte); por
   * eso openDrawer() vuelve a resolverlo con GET /api/v1/documents/{id}.
   * @param {import('$lib/types/api.js').FlowStepResponse} step
   */
  function openDrawerFromStep(step) {
    openDrawer({
      id: step.radicado_id,
      tracking_number: step.tracking_number,
      doc_type: step.doc_type,
    });
  }

  // ---------------------------------------------------------------------------
  // T-08b: modales de operador. El formulario de cada uno vive en su componente
  // (`features/bandeja/*Modal.svelte`) y empieza limpio en cada apertura.
  // ---------------------------------------------------------------------------

  /**
   * Abre el modal de anulación desde la fila de la tabla sin abrir el drawer.
   * @param {import('$lib/types/api.js').DocumentResponse} doc
   */
  function openAnulacionFromRow(doc) {
    selectedDoc = doc; // target del modal
    modalAnulacion = true;
  }

  /** Tras un acto de operador: la lista se relee y el detalle se cierra. */
  async function trasActo() {
    await loadDocuments();
    if (drawerOpen) closeDrawer();
  }

  // ---------------------------------------------------------------------------
  // T-RECLASIFICAR: reclasificar nivel de seguridad (RF-SEG-08, Ley 1712)
  // ---------------------------------------------------------------------------

  /**
   * Abre el modal de reclasificación para el radicado actualmente en el drawer.
   * Cierra el drawer ANTES para no apilar focus traps (A11y — mismo patrón que firmas).
   */
  function openModalReclasificar() {
    if (!selectedDoc) return;
    // Cerrar drawer ANTES de abrir modal — evitar apilar focus traps (A11y)
    drawerOpen = false;
    modalReclasificar = true;
  }

  /**
   * Cierra el modal de reclasificación devolviendo el foco al título de la página.
   * El disparador ("Reclasificar nivel") vivía en el drawer ya desmontado, por lo que
   * el retorno de foco nativo del Modal caería en <body>; lo movemos al h1 (patrón firmas).
   */
  function cerrarModalReclasificar() {
    modalReclasificar = false;
    tick().then(() => tituloEl?.focus());
  }

  // ---------------------------------------------------------------------------
  // Disposición final (RF-MET-08, Fase 4 cierre desfase API↔UI)
  // ---------------------------------------------------------------------------
  let disposicionOpen = false;
  /** @type {{id: string; tracking_number: string} | null} */
  let disposicionRadicado = null;

  /**
   * Abre el drawer de disposición final para el radicado actualmente en el
   * drawer de detalle. Cierra el drawer de detalle ANTES de abrir este —
   * mismo patrón que openModalReclasificar/openModalAsignar: no apilar
   * focus traps (A11y).
   */
  function openDisposicion() {
    if (!selectedDoc) return;
    disposicionRadicado = { id: selectedDoc.id, tracking_number: selectedDoc.tracking_number };
    drawerOpen = false;
    disposicionOpen = true;
  }

  /**
   * Cierra el drawer de disposición devolviendo el foco al título de la
   * página — el disparador vivía en el drawer de detalle ya desmontado
   * (mismo patrón que cerrarModalReclasificar).
   */
  function cerrarDisposicion() {
    disposicionOpen = false;
    tick().then(() => tituloEl?.focus());
  }

  let publicacionOpen = false;
  /** @type {{id: string; tracking_number: string} | null} */
  let publicacionRadicado = null;

  /**
   * Abre el drawer del acto de publicación (Ley 1712 art. 12) para el radicado
   * del drawer de detalle. Mismo patrón que openDisposicion: cierra el drawer
   * de detalle ANTES para no apilar focus traps (A11y).
   */
  function openPublicacion() {
    if (!selectedDoc) return;
    publicacionRadicado = { id: selectedDoc.id, tracking_number: selectedDoc.tracking_number };
    drawerOpen = false;
    publicacionOpen = true;
  }

  function cerrarPublicacion() {
    publicacionOpen = false;
    tick().then(() => tituloEl?.focus());
  }

  // ---------------------------------------------------------------------------
  // Acciones inline (T-08 scope — sin T-08b)
  // ---------------------------------------------------------------------------

  /**
   * «Marcar en trámite»: transacción de catálogo `marcar_leido` (ADR-028). Solo
   * la ofrece la tenencia del paso activo; el backend la re-valida (404
   * `no_active_step` a un no-poseedor) y es quien mueve el estado a `in_progress`.
   * POST /api/v1/workflows/{id}/transactions
   * @param {string} docId
   */
  async function marcarEnTramite(docId) {
    if (actionLoading) return;
    actionLoading = true;
    try {
      const res = await fetch(`/api/v1/workflows/${encodeURIComponent(docId)}/transactions`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ tipo_tx: "marcar_leido" }),
      });
      const result = await res.json().catch(() => ({}));
      if (!res.ok) throw result;
      notifySuccess("El radicado quedó en trámite.");
      await refrescarTrasActo(docId);
    } catch (err) {
      notifyError(mensajeError(err, "No se pudo marcar el radicado en trámite."));
    } finally {
      actionLoading = false;
    }
  }

  /** Tras un acto de trámite: el estado y el paso salen de nuevo del servidor. */
  async function refrescarTrasActo(docId) {
    await loadDocuments();
    try {
      const res = await fetch(`/api/v1/documents/${encodeURIComponent(docId)}`);
      if (res.ok && selectedDoc?.id === docId) selectedDoc = await res.json();
    } catch {
      /* el listado ya se refrescó; el detalle se actualiza al reabrir */
    }
    if (selectedDoc?.id === docId) await cargarPasoActual(docId);
  }

  /** El trámite quedó finalizado (modal de confirmación). */
  async function onFinalizado() {
    const id = selectedDoc?.id;
    modalFinalizar = false;
    if (id) await refrescarTrasActo(id);
  }

  // ---------------------------------------------------------------------------
  // Autorización (la UI filtra; el backend re-valida — D-05, ADR-013/020)
  // Los permisos en $permissions vienen de /auth/me (layout.server.js).
  // D-07: 'GESTIONAR_RADICADO' y 'RADICAR_ENTRADA' no existen en el catálogo
  // RBAC real (migración 004/005/007). Mapeados a los permisos reales:
  //   PERM_RADI            — permiso base de radicación (acceso general a radicados)
  //   PERM_RADI_ENTRADA    — radicar documentos de entrada
  //   PERM_SOL_ANULAR      — solicitar anulación de radicado (migración 007)
  //   PERM_RESPUESTA_VINCULADA — crear respuesta vinculada Salida RE: (migración 007)
  //   PERM_RADI_SALIDA     — radicar documentos de salida (cubre crear respuesta)
  // El backend re-valida RBAC en cada endpoint; la UI no es fuente de verdad.
  // ---------------------------------------------------------------------------

  // T-08b: permisos para acciones de operador
  $: canAnular = $permissions.includes("PERM_SOL_ANULAR");

  // ADR-028: el acto depende de la TENENCIA del paso activo, no del estado del
  // radicado (que ahora lo mueve el flujo). El backend re-valida.
  // Aquí se usa para saber si el último paso fue propio; los botones, en `BarraAcciones`.
  $: misDependencias = codigosDeDependenciasDelUsuario($sessionUser);
  $: ultimoPasoPropio =
    !currentStep &&
    hasActiveStep === false &&
    poseiaUltimoPaso(historialPasos, selectedDoc?.status, $userId, misDependencias)
      ? historialPasos.reduce((a, b) => (b.step_number > a.step_number ? b : a))
      : null;
  // `?radicado=<uuid>` abre su detalle. Es lo que permite que un resultado de
  // búsqueda lleve REALMENTE al radicado: la bandeja lista lo que tramita la
  // dependencia activa, así que lo buscado casi nunca está en ella, y el enlace
  // anterior —`/bandeja` a secas— dejaba a la persona en una lista donde su
  // documento no aparecía, sin decirle por qué.
  //
  // Va en un bloque REACTIVO y no en `onMount`: SvelteKit reutiliza el
  // componente al navegar dentro de la misma ruta, así que con `onMount` el
  // enlace solo funcionaba la primera vez — ir de un radicado a otro dejaba en
  // pantalla el detalle del anterior, con la URL diciendo otra cosa. Es el
  // mismo patrón que ya se corrigió en `/busqueda`.
  //
  // `ultimoRadicadoAbierto` evita reabrir el drawer en cada actualización del
  // store (y por tanto releer el detalle) cuando el parámetro no ha cambiado.
  let ultimoRadicadoAbierto = null;
  // `$:` no sigue el estado de `$app/state`: se envuelve en un store.
  const pageUrl = toStore(() => page.url);
  $: {
    const idPedido = $pageUrl.searchParams.get("radicado");
    if (idPedido && idPedido !== ultimoRadicadoAbierto) {
      ultimoRadicadoAbierto = idPedido;
      // El drawer se alimenta de `/api/v1/documents/{id}`, que resuelve cualquier
      // radicado y aplica sus propias reglas de acceso: uno por encima del
      // clearance responde 404 y se ve el error, no una pantalla en blanco.
      openDrawer({ id: idPedido });
    }
  }

  // Reclasificar (PATCH) y solicitar desclasificación exigen PERM_RECLASIFICAR crud>=3;
  // con solo lectura el botón produciría un 403 (la UI nunca ofrece lo que la API rechaza).
  $: canReclasificar =
    $permissions.includes("PERM_RECLASIFICAR") && puedeSolicitar($permissionLevels);
  $: puedeVerHistorialDesc = tieneNivelReclasificar($permissionLevels, CRUD_HISTORIAL);
  // Catálogo cerrado de causales (SSR); `null` si no cargó: el modal lo declara.
  $: catalogoCausales = data.catalogoReserva?.causales ?? null;
  $: umbralDobleFirma = data.catalogoReserva?.nivel_doble_firma ?? NIVEL_DOBLE_FIRMA_DEFECTO;
  $: plazoMaxMeses = data.catalogoReserva?.plazo_max_meses ?? PLAZO_MAX_MESES_DEFECTO;
  // Corregir el vencimiento es PERM_DUE_DATE nivel 3, aparte de radicar: la
  // pantalla no ofrece el acto a quien el backend va a rechazar.
  $: canCorregirPlazo =
    $permissions.includes("PERM_DUE_DATE") && ($permissionLevels["PERM_DUE_DATE"] ?? 0) >= 3;
  // T-Fase1 (tablero de distribución): PERM_TRAMITAR gatea assign/transfer/complete
  // en workflow-service (ver workflow-service/CLAUDE.md). "Pendientes del equipo"
  // (GET /workflows/pending) es una bandeja gerencial — se oculta a quien no
  // administra ni tramita, aunque el backend no la restrinja por permiso (solo
  // por clearance/no-read-up): espejo de RBAC, no fuente de verdad (D-05).
  $: canAsignarFlujo = $permissions.includes("PERM_TRAMITAR");
  $: canVerPendientesEquipo =
    $permissions.includes("USUA_PERM_ADMIN") || $permissions.includes("PERM_TRAMITAR");
</script>

<svelte:head>
  <title>Bandeja de radicados — Docuboto</title>
</svelte:head>

<div class="bandeja">
  <!-- -----------------------------------------------------------------------
    Encabezado
  ----------------------------------------------------------------------- -->
  <header class="bandeja__header">
    <h1 class="bandeja__title" bind:this={tituloEl} tabindex="-1">Bandeja de radicados</h1>
    {#if vista === "lista"}
      <!-- A6 (revisión UX): este total viene de GET /documents — solo describe
        la vista Lista. En Tablero/Pendientes se leería como si contara pasos
        de flujo (WorkflowBoard ya muestra su propio contador de pasos). -->
      <span class="bandeja__total" aria-live="polite">
        {#if !loading}
          {total.toLocaleString("es-CO")} radicado{total !== 1 ? "s" : ""}
        {/if}
      </span>
    {/if}
  </header>

  <!-- -----------------------------------------------------------------------
    Conmutador de vista (T-Fase1) — resuelto en SSR por ?vista=, ver
    bandeja/+page.server.js. Enlaces normales (funcionan sin JS); SvelteKit
    los intercepta como navegación cliente sin recarga completa. Los href
    preservan doc_type/status/page vigentes (vistaHref) — cambiar de pestaña
    y volver a Lista NO descarta los filtros (revisión UX Fase 1, #1).
  ----------------------------------------------------------------------- -->
  <nav class="bandeja__vista-tabs" aria-label="Vista de la bandeja">
    <a
      href={vistaHref("tablero")}
      class="bandeja__vista-tab"
      class:bandeja__vista-tab--active={vista === "tablero"}
      aria-current={vista === "tablero" ? "page" : undefined}
    >
      <i class="fas fa-table-columns" aria-hidden="true"></i>
      Tablero
    </a>
    <a
      href={vistaHref("lista")}
      class="bandeja__vista-tab"
      class:bandeja__vista-tab--active={vista === "lista"}
      aria-current={vista === "lista" ? "page" : undefined}
    >
      <i class="fas fa-list" aria-hidden="true"></i>
      Lista
    </a>
    {#if canVerPendientesEquipo}
      <a
        href={vistaHref("pendientes")}
        class="bandeja__vista-tab"
        class:bandeja__vista-tab--active={vista === "pendientes"}
        aria-current={vista === "pendientes" ? "page" : undefined}
      >
        <i class="fas fa-users" aria-hidden="true"></i>
        Pendientes del equipo
      </a>
    {/if}
  </nav>

  {#if vista === "tablero"}
    <!-- -----------------------------------------------------------------------
      Vista Tablero (default, T-Fase1): tablero de distribución sobre
      GET /workflows/inbox — qué PASO tengo asignado, no solo qué documento
      existe. Ver la cabecera de WorkflowBoard.svelte para el porqué de las
      columnas y de qué acciones van por arrastre vs. por botón.
    ----------------------------------------------------------------------- -->
    <WorkflowBoard
      source="inbox"
      dependencias={dependenciaOptions}
      canTramitar={canAsignarFlujo}
      on:verDetalle={(e) => openDrawerFromStep(e.detail)}
    />
  {:else if vista === "pendientes"}
    <!-- Vista Pendientes del equipo (T-Fase1): GET /workflows/pending, misma
      pieza de UI que el Tablero pero sin filtro por tipo (el endpoint no lo
      soporta) y sin "Asignar a flujo" (esa acción es individual, no gerencial). -->
    <WorkflowBoard
      source="pending"
      dependencias={dependenciaOptions}
      canTramitar={canAsignarFlujo}
      on:verDetalle={(e) => openDrawerFromStep(e.detail)}
    />
  {:else}
    <!-- -----------------------------------------------------------------------
    Vista Lista (T-08 original, preservada sin degradar): la única con
    exportación, filtros y búsqueda masiva vía DataTable. No se reescribe.
  ----------------------------------------------------------------------- -->
    <BandejaLista
      {documents}
      {loading}
      loadError={data.loadError}
      {currentPage}
      {totalPages}
      seleccionado={selectedDoc?.id ?? null}
      {canAnular}
      ocupado={actionLoading}
      bind:filterDocType
      bind:filterStatus
      on:filtrar={applyFilters}
      on:limpiar={clearFilters}
      on:reintentar={loadDocuments}
      on:pagina={(e) => goToPage(e.detail)}
      on:detalle={(e) => openDrawer(e.detail)}
      on:anular={(e) => openAnulacionFromRow(e.detail)}
    />
  {/if}
</div>

<!-- =========================================================================
  Drawer de detalle del radicado
  No navega a otra pantalla: la URL no cambia, el foco queda en el drawer.
========================================================================= -->
<Drawer
  open={drawerOpen}
  title={selectedDoc ? selectedDoc.tracking_number : "Detalle del radicado"}
  side="right"
  width="480px"
  on:close={closeDrawer}
>
  <BandejaDetalle
    doc={selectedDoc}
    cargando={detailLoading}
    {usuariosPorId}
    plantilla={{
      schema: metaDocSchema,
      claves: metaDocClaves,
      cargando: metaDocCargando,
      error: metaDocError,
    }}
    {actores}
    {actoresLoading}
    {respuestas}
    {respuestasLoading}
    {anulacionStatus}
    {anulacionStatusLoading}
    {descPendiente}
    {descLoading}
    {descRetirando}
    {canCorregirPlazo}
    {canReclasificar}
    on:plazo={(e) => (selectedDoc = { ...selectedDoc, due_date: e.detail })}
    on:retirarDesclasificacion={retirarDesclasificacion}
  />

  <!-- Footer de acciones del drawer -->
  <svelte:fragment slot="footer">
    <BarraAcciones
      doc={selectedDoc}
      {currentStep}
      {hasActiveStep}
      {hasActiveStepLoading}
      {historialPasos}
      {umbralDobleFirma}
      {canAnular}
      {canReclasificar}
      ocupado={actionLoading}
      on:responder={() => (modalResponder = true)}
      on:devolver={() => (modalDevolver = true)}
      on:vistoBueno={() => (modalVoBo = true)}
      on:crearCadena={() => (modalCrearCadena = true)}
      on:cadenaFirmas={() => (modalCadenaFirma = true)}
      on:anular={() => (modalAnulacion = true)}
      on:tramitar={() => selectedDoc && marcarEnTramite(selectedDoc.id)}
      on:finalizar={() => (modalFinalizar = true)}
      on:asignar={openModalAsignar}
      on:reclasificar={openModalReclasificar}
      on:disposicion={openDisposicion}
      on:publicacion={openPublicacion}
      on:cerrar={closeDrawer}
    />
  </svelte:fragment>
</Drawer>

<!-- =========================================================================
  Drawer de disposición final (RF-MET-08)
========================================================================= -->
<DisposicionRadicadoDrawer
  open={disposicionOpen}
  radicado={disposicionRadicado}
  on:close={cerrarDisposicion}
/>

<!-- =========================================================================
  Drawer del acto de publicación de oficio (Ley 1712/2014 art. 12)
========================================================================= -->
<PublicacionRadicadoDrawer
  open={publicacionOpen}
  radicado={publicacionRadicado}
  on:close={cerrarPublicacion}
/>

<!-- =========================================================================
  T-08b: Modales de acciones de operador
  Cada modal pide confirmación explícita antes de la acción (ADR-020 §3).
  El proxy BFF único lee el token de la cookie httpOnly (nunca el cliente).
========================================================================= -->

<AnulacionModal
  open={modalAnulacion}
  radicado={selectedDoc}
  causales={causalesAnulacion}
  bind:ocupado={actionLoading}
  alTerminar={trasActo}
  on:close={() => (modalAnulacion = false)}
/>

<!-- Modal: Finalizar trámite (irreversible, ADR-028) -->
<FinalizarTramiteModal
  open={modalFinalizar}
  step={currentStep ?? ultimoPasoPropio}
  on:close={() => (modalFinalizar = false)}
  on:success={onFinalizado}
/>

<DevolverModal
  open={modalDevolver}
  radicado={selectedDoc}
  dependencias={dependenciaOptions}
  causales={causalesDevolucion}
  bind:ocupado={actionLoading}
  alTerminar={trasActo}
  on:close={() => (modalDevolver = false)}
/>

<ResponderModal
  open={modalResponder}
  radicado={selectedDoc}
  dependencias={dependenciaOptions}
  bind:ocupado={actionLoading}
  alTerminar={trasActo}
  on:close={() => (modalResponder = false)}
/>

<VistoBuenoModal
  open={modalVoBo}
  radicado={selectedDoc}
  bind:ocupado={actionLoading}
  alTerminar={trasActo}
  on:close={() => (modalVoBo = false)}
/>

<!-- Modal: Cadena de FIRMAS sobre el radicado (E06, RF-FIR-04).
     Hermano del de abajo y deliberadamente distinto: aquel recoge vistos buenos
     sobre el trámite, este compromete a la entidad con la firma de cada turno.
     Reutiliza el mismo componente que la ficha del expediente. -->
{#if selectedDoc}
  <CadenaFirmaModal
    open={modalCadenaFirma}
    objetoTipo="radicado"
    objetoId={selectedDoc.id}
    titulo={`Cadena de firmas — ${selectedDoc.tracking_number ?? selectedDoc.id}`}
    on:close={() => (modalCadenaFirma = false)}
    on:created={() => {
      modalCadenaFirma = false;
      notifySuccess(
        "Cadena de firmas abierta. Cada firmante la verá en su bandeja cuando le toque.",
      );
    }}
  />
{/if}

<CrearCadenaModal
  open={modalCrearCadena}
  radicado={selectedDoc}
  bind:ocupado={actionLoading}
  alTerminar={trasActo}
  on:close={() => (modalCrearCadena = false)}
/>

<!-- Modal: Asignar a flujo (T-ASIGNAR) — el radicado va ya resuelto, sin campos
  de identificador a mano (ver AsignarModal.svelte). -->
<AsignarModal
  open={modalAsignar}
  radicado={selectedDoc}
  dependencias={dependenciaOptions}
  on:close={cerrarModalAsignar}
  on:success={onAsignarSuccess}
/>

<ReclasificarModal
  open={modalReclasificar}
  radicado={selectedDoc}
  {catalogoCausales}
  {umbralDobleFirma}
  {plazoMaxMeses}
  on:close={cerrarModalReclasificar}
  on:nivel={(e) => (selectedDoc = { ...selectedDoc, nivel_seguridad: e.detail })}
/>

<style lang="scss">
  .bandeja {
    padding: var(--op-space-6);
    max-width: var(--op-content-max);
    margin: 0 auto;
    display: flex;
    flex-direction: column;
    gap: var(--op-space-4);
  }

  .bandeja__header {
    display: flex;
    align-items: baseline;
    gap: var(--op-space-4);
    flex-wrap: wrap;
    padding-bottom: var(--op-space-4);
    border-bottom: 1px solid var(--op-border);
  }

  .bandeja__title {
    font-weight: var(--op-weight-bold);
    color: var(--op-text);
    margin: 0;
  }

  .bandeja__total {
    font-size: var(--op-font-sm);
    color: var(--op-text-secondary);
    flex-shrink: 0;
  }

  // ---------------------------------------------------------------------------
  // Conmutador de vista (T-Fase1)
  // ---------------------------------------------------------------------------

  .bandeja__vista-tabs {
    display: flex;
    gap: var(--op-space-2);
    border-bottom: 1px solid var(--op-border);
  }

  .bandeja__vista-tab {
    display: inline-flex;
    align-items: center;
    gap: var(--op-space-2);
    font-size: var(--op-font-sm);
    font-weight: var(--op-weight-medium);
    color: var(--op-text-secondary);
    text-decoration: none;
    padding: var(--op-space-2) var(--op-space-3);
    border-bottom: 2px solid transparent;
    transition:
      color var(--op-transition),
      border-color var(--op-transition);

    // Objetivo táctil >=44px (v1.0 A11y) en dispositivos táctiles.
    @media (pointer: coarse) {
      min-height: 44px;
    }

    &:hover {
      color: var(--op-text);
    }
    &:focus-visible {
      outline: 2px solid var(--op-primary);
      outline-offset: 2px;
    }
    &--active {
      color: var(--op-primary-dark);
      border-bottom-color: var(--op-primary);
    }
  }

  @media (max-width: 768px) {
    .bandeja {
      padding: var(--op-space-4);
    }
  }
</style>
