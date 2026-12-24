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
  /borradores — Gestor de borradores de Salida/Interno (T-12c).

  Criterio de hecho: crear un borrador desde una plantilla, aprobarlo y radicarlo
  genera el radicado real — su tracking_number se muestra en pantalla.

  Acciones del flujo:
    borrador → [editar] → [aprobar] → aprobado → [radicar] → radicado (DocumentResponse)

  RBAC (espejo del backend, D-11):
    - Ver lista, crear, editar, aprobar, radicar → PERM_RADI
    - Acciones de escritura deshabilitadas si el usuario no tiene PERM_RADI.
    El backend re-valida en cada llamada; la UI solo filtra la visibilidad.

  D-05 — access_token NUNCA en cliente:
    Las llamadas van a /api/v1/… por el proxy BFF único (ADR-056), que pone el
    token de la sesión en el servidor. El token nunca llega al JS del cliente.
    El cuerpo HTML lo sanea la app al guardarlo y al combinarlo.
-->
<script>
  import { onMount, tick } from "svelte";
  import { goto } from "$app/navigation";
  import { page } from "$app/state";
  import { setBreadcrumbs } from "$lib/stores/ui.js";
  import { permissions, sessionUser } from "$lib/stores/auth.js";
  import { notifyError, notifySuccess } from "$lib/stores/notifications.js";

  import Drawer from "$lib/components/ui/Drawer.svelte";
  import Modal from "$lib/components/ui/Modal.svelte";
  import StatusChip from "$lib/components/ui/StatusChip.svelte";
  import Loader from "$lib/components/ui/Loader.svelte";
  import EmptyState from "$lib/components/ui/EmptyState.svelte";
  import Button from "$lib/components/ui/Button.svelte";
  import FormField from "$lib/components/ui/FormField.svelte";
  import RichEditor from "$lib/components/editor/RichEditor.svelte";
  import SchemaField from "$lib/components/ui/SchemaField.svelte";
  import { mensajeError, codigoError, campoError } from "$lib/utils/apiError.js";
  import LineaEstado from "$lib/components/features/radicados/LineaEstado.svelte";
  import { lineaEstado, leerBorrador, leerEnvios } from "$lib/utils/lineaEstado.js";
  import { circuitRequestBody } from "./circuitRequest.js";
  import {
    resolveSchemaControl,
    coerceSchemaValue,
    ubicarErrorDeCampo,
  } from "$lib/utils/schemaField.js";

  /** Nombre de la dependencia destino de un borrador; cae al texto guardado. */
  function nombreDestino(borrador) {
    const hallada = (data.dependencias ?? []).find(
      (d) => Number(d.codigo) === Number(borrador.dest_dept_code),
    );
    return hallada?.nombre ?? borrador.dest_dept ?? `Dependencia ${borrador.dest_dept_code}`;
  }
  import { faltantes } from "$lib/utils/datosMinimos.js";
  import { codigosDeDependenciasDelUsuario } from "$lib/utils/tenencia.js";

  /** @type {import('./$types').PageData} */
  export let data;

  // ---------------------------------------------------------------------------
  // Estado de la lista
  // ---------------------------------------------------------------------------

  /** @type {import('$lib/types/api.js').BorradorResponse[]} */
  let borradores = data.borradores ?? [];
  let plantillas = data.plantillas ?? [];
  // ADR-032: el destino viaja por CÓDIGO; el selector muestra el nombre.
  $: dependenciaOptions = (data.dependencias ?? []).map((d) => ({
    value: String(d.codigo),
    label: `${d.sigla ? d.sigla + " — " : ""}${d.nombre}`,
  }));
  /**
   * Valor del selector para un borrador: su código; si es anterior al código y
   * el nombre identifica UNA dependencia activa, ese código; si no, vacío (el
   * operador debe elegirla — nunca se adivina entre homónimos).
   */
  function codigoDeBorrador(b) {
    if (b?.dest_dept_code) return String(b.dest_dept_code);
    const nombre = (b?.dest_dept ?? "").trim().toLowerCase();
    if (!nombre) return "";
    const coincidencias = (data.dependencias ?? []).filter(
      (d) => (d.nombre ?? "").trim().toLowerCase() === nombre,
    );
    return coincidencias.length === 1 ? String(coincidencias[0].codigo) : "";
  }
  let loading = false;
  let estadoFilter = data.initialEstado ?? "";

  const ESTADOS = [
    { value: "", label: "Todos" },
    { value: "borrador", label: "Borrador" },
    { value: "aprobado", label: "Aprobado" },
    { value: "radicado", label: "Radicado" },
  ];

  // ---------------------------------------------------------------------------
  // Drawer de creación / edición
  // ---------------------------------------------------------------------------
  let drawerOpen = false;
  let drawerMode = /** @type {'create'|'edit'} */ ("create");
  /** @type {import('$lib/types/api.js').BorradorResponse|null} */
  let editingBorrador = null;
  let actionLoading = false;

  // Campos del formulario
  let fDocType = "S";
  let fSubject = "";
  let fDestDept = "";
  /** Valor del selector al abrir el borrador: si no cambia, NO se reenvía el destino
   *  (un borrador legado con solo `dest_dept` no debe perder su destino al editar). */
  let fDestDeptInicial = "";
  $: destinoAnterior =
    drawerMode === "edit" && editingBorrador && !editingBorrador.dest_dept_code && !fDestDept
      ? (editingBorrador.dest_dept ?? "").trim()
      : "";
  let fCuerpo = "";
  let fPlantillaId = "";
  let fSubjectError = "";
  /** Radicado de Entrada que se responde: fuente del contexto de combinación. */
  let fRadicadoPadreId = "";
  /** El radicado que se responde, para decir cuál es. @type {any|null} */
  let padre = null;
  /**
   * La respuesta va a quien escribió, que casi nunca es una dependencia: su nombre
   * viaja como texto en `dest_dept`, que el servidor admite sin código.
   */
  let destinatarioExterno = false;
  let fDestinatario = "";
  let fDestinatarioInicial = "";
  $: pideDestinatario = destinatarioExterno && fDocType === "S";
  /** Otro borrador sin radicar que ya responde al mismo radicado. */
  $: respuestaExistente =
    drawerMode === "create" && fRadicadoPadreId
      ? borradores.find((b) => b.radicado_padre_id === fRadicadoPadreId && b.estado !== "radicado")
      : undefined;
  /** Campos del vocabulario que quedaron sin valor al combinar (RF-PRO-01). */
  let combinacionFaltantes = [];
  /**
   * Campos que no tenían dato cuando se combinó la plantilla, tal y como los
   * guarda el borrador (E23, RF-PRO-01).
   *
   * La lista se calculaba al combinar, se enseñaba una vez en el cajón de
   * creación y se perdía. Como el cuerpo se guarda YA combinado —los huecos son
   * cadenas vacías, no marcadores—, nada podía volver a deducirla: al reabrir el
   * borrador no había aviso ninguno. El aviso existía justo en el instante en
   * que el hueco todavía no importaba, y desaparecía antes de importar.
   */
  let faltantesGuardados = [];
  let combinacionError = "";

  /**
   * Carga en el editor el cuerpo de la plantilla con los campos YA COMBINADOS
   * (E23, RF-PRO-02). Solo activo en modo creación; en edición el cambio de
   * plantilla NO pisa el cuerpo existente del borrador (ALTO #1 — pérdida de
   * datos).
   *
   * La combinación la hace el SERVIDOR, no esta función. Antes se sembraba el
   * editor con `found.cuerpo` —la plantilla literal, con sus `*NOM_R*`
   * dentro— y se enviaba tal cual al crear: como el `cuerpo` llegaba lleno, la
   * rama que combina en el backend no se ejecutaba nunca. El marcador acababa
   * impreso en el oficio que recibe el ciudadano.
   *
   * Si la combinación falla, se cae a la plantilla cruda y se avisa: es
   * preferible poder redactar a quedarse con el editor vacío, pero el
   * funcionario tiene que saber que los campos NO están resueltos.
   */
  async function handlePlantillaChange() {
    if (drawerMode !== "create" || !fPlantillaId) return;
    const found = plantillas.find((p) => p.id === fPlantillaId);
    combinacionFaltantes = [];
    combinacionError = "";
    try {
      const res = await fetch(`/api/v1/plantillas/${fPlantillaId}/combinar`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ radicado_padre_id: fRadicadoPadreId || null }),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(mensajeError(data, "No se pudo combinar la plantilla."));
      fCuerpo = data.cuerpo ?? "";
      combinacionFaltantes = Array.isArray(data.faltantes) ? data.faltantes : [];
    } catch (err) {
      fCuerpo = found?.cuerpo ?? "";
      combinacionError =
        "No se pudieron combinar los campos: el texto se cargó SIN resolver. " +
        "Revise los marcadores antes de radicar.";
    }
  }

  // ---------------------------------------------------------------------------
  // Modal de confirmación de radicación
  // ---------------------------------------------------------------------------
  let modalRadicar = false;
  /** @type {string|null} — tracking_number tras radicación exitosa */
  let trackingNumberResult = null;
  let modalRadicadoOpen = false;

  // ---------------------------------------------------------------------------
  // Breadcrumbs
  // ---------------------------------------------------------------------------
  onMount(() => {
    setBreadcrumbs([{ label: "Borradores" }]);
    abrirDesdeEnlace();
  });

  /** `?nuevo=1&padre=…` responde a un radicado; `?id=…` abre un borrador (CR-001 UI-44). */
  async function abrirDesdeEnlace() {
    const params = page.url?.searchParams;
    const padreId = params?.get("padre");
    const borradorId = params?.get("id");
    if (params?.get("nuevo") === "1" && padreId) {
      await openRespuesta(padreId);
    } else if (borradorId) {
      const borrador = await leerBorrador(borradorId);
      if (borrador) openEdit(borrador);
      else notifyError("No se pudo abrir el borrador. Puede que ya no exista.");
    }
  }

  /**
   * Borrador nuevo que responde a una entrada, con asunto y destinatario puestos.
   * @param {string} padreId
   */
  async function openRespuesta(padreId) {
    if (!$permissions.includes("PERM_RADI")) return;
    const id = encodeURIComponent(padreId);
    let doc;
    let actores = [];
    try {
      const [resDoc, resActores] = await Promise.all([
        fetch(`/api/v1/documents/${id}`),
        fetch(`/api/v1/terceros/radicado/${id}/actores`),
      ]);
      if (!resDoc.ok) throw new Error();
      doc = await resDoc.json();
      const lista = resActores.ok ? await resActores.json() : [];
      if (Array.isArray(lista)) actores = lista;
    } catch {
      notifyError("No se pudo abrir el radicado que va a responder. Vuelva a intentarlo.");
      return;
    }
    openCreate();
    const remitentes = actores.filter((a) => a.rol === "remitente");
    const remitente = remitentes.find((a) => a.principal) ?? remitentes[0];
    padre = doc;
    fRadicadoPadreId = padreId;
    fSubject = `Respuesta a ${doc.subject}`.slice(0, 2000);
    if (!remitente && !doc.sender_name && doc.origin_dept_code) {
      fDestDept = String(doc.origin_dept_code);
    } else {
      destinatarioExterno = true;
      fDestinatario = (
        remitente?.nombre ||
        remitente?.entidad ||
        doc.sender_name ||
        doc.origin_dept ||
        ""
      ).slice(0, 100);
    }
  }

  // ---------------------------------------------------------------------------
  // Filtrar lista
  // ---------------------------------------------------------------------------
  async function applyFilter(estado) {
    estadoFilter = estado;
    loading = true;
    try {
      const params = new URLSearchParams();
      if (estado) params.set("estado", estado);
      const res = await fetch(`/api/v1/borradores?${params}`);
      if (res.ok) {
        borradores = await res.json();
      } else {
        const err = await res.json().catch(() => ({}));
        notifyError(mensajeError(err, "Error al cargar borradores."));
      }
    } catch {
      notifyError("No se pudo conectar al servidor.");
    } finally {
      loading = false;
    }
  }

  // ---------------------------------------------------------------------------
  // Abrir drawer para crear
  // ---------------------------------------------------------------------------
  function openCreate() {
    drawerMode = "create";
    editingBorrador = null;
    fDocType = "S";
    fSubject = "";
    fDestDept = "";
    fDestDeptInicial = "";
    fCuerpo = "";
    fPlantillaId = "";
    fSubjectError = "";
    faltantesGuardados = [];
    combinacionFaltantes = [];
    combinacionError = "";
    fRadicadoPadreId = "";
    padre = null;
    destinatarioExterno = false;
    fDestinatario = "";
    drawerOpen = true;
  }

  // ---------------------------------------------------------------------------
  // Abrir drawer para editar
  // ---------------------------------------------------------------------------
  function openEdit(borrador) {
    drawerMode = "edit";
    editingBorrador = borrador;
    fDocType = borrador.doc_type ?? "S";
    fSubject = borrador.subject ?? "";
    fDestDept = codigoDeBorrador(borrador);
    fDestDeptInicial = fDestDept;
    padre = null;
    destinatarioExterno = !!borrador.radicado_padre_id && !fDestDept;
    fDestinatario = borrador.dest_dept ?? "";
    fDestinatarioInicial = fDestinatario;
    // BAJO #6: el cuerpo llega YA saneado: la app lo sanea al guardarlo.
    fCuerpo = borrador.cuerpo ?? "";
    fPlantillaId = borrador.plantilla_id ?? "";
    fSubjectError = "";
    faltantesGuardados = Array.isArray(borrador.faltantes) ? borrador.faltantes : [];
    drawerOpen = true;
    cargarCircuito(borrador.id);
    cargarEnvios(borrador);
  }

  function closeDrawer() {
    drawerOpen = false;
  }

  // ---------------------------------------------------------------------------
  // Guardar (crear o editar)
  // ---------------------------------------------------------------------------
  async function guardar() {
    fSubjectError = "";
    if (!fSubject.trim()) {
      fSubjectError = "El asunto es obligatorio.";
      return;
    }

    actionLoading = true;
    try {
      let res;
      if (drawerMode === "create") {
        res = await fetch("/api/v1/borradores", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            doc_type: fDocType,
            subject: fSubject.trim(),
            dest_dept_code: !pideDestinatario && fDestDept ? Number(fDestDept) : null,
            ...(pideDestinatario ? { dest_dept: fDestinatario.trim() || null } : {}),
            cuerpo: fCuerpo || null,
            plantilla_id: fPlantillaId || null,
            radicado_padre_id: fRadicadoPadreId || null,
          }),
        });
      } else {
        res = await fetch(`/api/v1/borradores/${editingBorrador.id}`, {
          method: "PATCH",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            subject: fSubject.trim(),
            // Solo si el operador tocó el selector: omitirlo conserva el destino actual.
            ...(fDestDept !== fDestDeptInicial
              ? { dest_dept_code: fDestDept ? Number(fDestDept) : null }
              : {}),
            ...(pideDestinatario && fDestinatario !== fDestinatarioInicial
              ? { dest_dept: fDestinatario.trim() || null }
              : {}),
            cuerpo: fCuerpo || null,
          }),
        });
      }

      const data = await res.json();
      if (!res.ok) {
        notifyError(mensajeError(data, "Error al guardar el borrador."));
        return;
      }

      if (drawerMode === "create") {
        borradores = [data, ...borradores];
        notifySuccess("Borrador creado.");
        if (data.radicado_padre_id) {
          // Sigue en el mismo borrador: ahí están aprobar, firmas y radicar. Y la
          // dirección deja de decir «nuevo», para que recargar no cree otro.
          openEdit(data);
          goto(`/borradores?id=${encodeURIComponent(data.id)}`, {
            replaceState: true,
            reset: false,
          });
          await tick();
          document.querySelector(".borrador-form")?.scrollIntoView?.();
        }
      } else {
        borradores = borradores.map((b) => (b.id === data.id ? data : b));
        editingBorrador = data;
        notifySuccess("Borrador actualizado.");
      }
    } catch {
      notifyError("No se pudo conectar al servidor.");
    } finally {
      actionLoading = false;
    }
  }

  // ---------------------------------------------------------------------------
  // Aprobar
  // ---------------------------------------------------------------------------
  async function aprobar() {
    if (!editingBorrador) return;
    actionLoading = true;
    try {
      const res = await fetch(`/api/v1/borradores/${editingBorrador.id}/aprobar`, {
        method: "POST",
      });
      const data = await res.json();
      if (!res.ok) {
        notifyError(mensajeError(data, "No se pudo aprobar el borrador."));
        return;
      }
      borradores = borradores.map((b) => (b.id === data.id ? data : b));
      editingBorrador = data;
      notifySuccess("Borrador aprobado.");
    } catch {
      notifyError("No se pudo conectar al servidor.");
    } finally {
      actionLoading = false;
    }
  }

  /**
   * Devuelve un borrador aprobado a edición (E23, RF-PRO-10).
   *
   * El ciclo era de una sola dirección —`borrador → aprobado → radicado`— y el
   * texto quedaba congelado al aprobar: la única salida era radicar. Con eso,
   * la mitad del trámite era inalcanzable, porque un circuito de firmas se
   * revierte cuando el documento cambia y no había forma de cambiarlo.
   */
  async function devolverABorrador() {
    if (!editingBorrador) return;
    actionLoading = true;
    try {
      const res = await fetch(`/api/v1/borradores/${editingBorrador.id}/devolver`, {
        method: "POST",
      });
      const data = await res.json();
      if (!res.ok) {
        notifyError(mensajeError(data, "No se pudo devolver el borrador a edición."));
        return;
      }
      borradores = borradores.map((b) => (b.id === data.id ? data : b));
      editingBorrador = data;
      fCuerpo = data.cuerpo ?? fCuerpo;
      notifySuccess("Borrador reabierto para edición.");
    } catch {
      notifyError("No se pudo conectar al servidor.");
    } finally {
      actionLoading = false;
    }
  }

  // ---------------------------------------------------------------------------
  // Circuito de aprobación y firma (E23 Inc.4, RF-PRO-10)
  //
  // La creación de circuitos existía en el backend y NINGUNA pantalla la
  // llamaba: el backend sabía componer cadenas de visto bueno y firma, y desde
  // el navegador no había forma de crear ninguna. `/firmas` era una bandeja que
  // firmaba lo que otro creaba, y no había otro.
  //
  // Lo que el circuito modela es el trámite real: varias personas dan su visto
  // bueno sobre el mismo documento y UNA sola firma —la que produce el
  // documento definitivo—. Si el texto cambia, las aprobaciones anteriores no
  // se arrastran.
  // ---------------------------------------------------------------------------
  let modalCircuito = false;
  /** @type {any[]} Usuarios elegibles, cargados al abrir el modal. */
  let firmantesDisponibles = [];
  /** @type {{firmante_id: string, rol: string}[]} Turnos EN ORDEN. */
  let turnos = [];
  let circuitoError = "";
  let circuitoLoading = false;
  /** @type {any|null} Circuito ya abierto sobre este borrador, si lo hay. */
  let circuitoActual = null;
  /** La consulta falló: no se afirma que no haya circuito. */
  let circuitoSinDato = false;

  async function cargarFirmantes() {
    try {
      // `/auth/users/pickable` (PERM_RADI), no el listado de administración:
      // componer un circuito es trabajo de quien redacta. `size=500` es el tope
      // real del backend; con menos, quien no entrara en la ventana no existiría
      // para quien busca.
      const res = await fetch("/api/v1/auth/users/pickable?size=500");
      const data = await res.json().catch(() => []);
      if (!res.ok) throw new Error(mensajeError(data, "No se pudo cargar el listado."));
      firmantesDisponibles = Array.isArray(data) ? data : (data?.items ?? []);
    } catch (err) {
      firmantesDisponibles = [];
      circuitoError = err instanceof Error ? err.message : String(err);
    }
  }

  async function abrirModalCircuito() {
    if (!editingBorrador) return;
    modalCircuito = true;
    circuitoError = "";
    turnos = [];
    await cargarFirmantes();
  }

  /** Estado del circuito ya abierto, para enseñarlo en el cajón. */
  async function cargarCircuito(borradorId) {
    circuitoActual = null;
    circuitoSinDato = true;
    // El catálogo hace falta para poner NOMBRES a los turnos, no solo para
    // componer: sin él la lista enseñaría UUID.
    if (firmantesDisponibles.length === 0) await cargarFirmantes();
    try {
      const q = new URLSearchParams({ objeto_tipo: "borrador", objeto_id: borradorId });
      const res = await fetch(`/api/v1/signature/requests?${q}`);
      circuitoSinDato = !res.ok && res.status !== 404;
      if (!res.ok) return;
      const data = await res.json().catch(() => null);
      // `GET /signature/requests` devuelve UN `SolicitudResponse`, no una lista
      // (404 cuando no hay ninguno abierto). La primera versión lo trataba como
      // colección y buscaba dentro con `.find`, así que `circuitoActual` era
      // siempre `null` y el panel no aparecía nunca — con el circuito
      // perfectamente creado en la base de datos.
      //
      // Solo interesa el circuito vivo: uno cerrado o invalidado no gobierna
      // nada, y enseñarlo como si mandara confundiría sobre qué falta.
      circuitoActual = data?.estado === "pendiente" ? data : null;
    } catch {
      circuitoActual = null;
    }
  }

  /** Envíos de la salida ya radicada; `undefined` = no se sabe. @type {any[]|undefined} */
  let envios;
  /** @param {any} borrador */
  async function cargarEnvios(borrador) {
    envios = undefined;
    if (!borrador.radicado_id || !$permissions.includes("PERM_RADI_SALIDA")) return;
    const leidos = await leerEnvios(borrador.radicado_id);
    if (editingBorrador?.id === borrador.id) envios = leidos;
  }

  $: linea = editingBorrador
    ? lineaEstado({
        borrador: editingBorrador,
        tipo: editingBorrador.doc_type,
        circuito: circuitoSinDato ? undefined : circuitoActual,
        envios,
      })
    : null;

  /** Turnos del circuito abierto, con los nombres de campo del contrato. */
  $: turnosDelCircuito = circuitoActual?.items ?? [];
  $: turnosCumplidos = turnosDelCircuito.filter((t) => t.estado !== "pendiente").length;
  /** Orden del primer turno sin resolver: el que toca ahora. */
  $: ordenActual = turnosDelCircuito.find((t) => t.estado === "pendiente")?.orden ?? null;

  /**
   * Nombre de una persona por su id, cayendo al id si no está en el catálogo.
   *
   * El catálogo solo se carga al abrir el modal de composición, así que al
   * reabrir el borrador puede no estar: enseñar el UUID es feo, pero es
   * honesto, y mejor que dejar el turno en blanco como si no hubiera nadie.
   */
  function nombreDe(id) {
    const u = firmantesDisponibles.find((x) => (x.id ?? x.user_id) === id);
    return u?.nombre ?? u?.name ?? u?.username ?? id;
  }

  function agregarTurno() {
    turnos = [...turnos, { firmante_id: "", rol: "visto_bueno" }];
  }

  function quitarTurno(idx) {
    turnos = turnos.filter((_, i) => i !== idx);
  }

  $: turnosCompletos = turnos.length > 0 && turnos.every((t) => t.firmante_id);
  $: hayFirma = turnos.some((t) => t.rol === "firma");
  // Un mismo usuario dos veces en la cadena firmaría su propio visto bueno.
  $: hayRepetidos =
    new Set(turnos.map((t) => t.firmante_id).filter(Boolean)).size !==
    turnos.filter((t) => t.firmante_id).length;

  async function crearCircuito() {
    if (!editingBorrador) return;
    circuitoLoading = true;
    circuitoError = "";
    try {
      const res = await fetch("/api/v1/signature/requests", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(
          circuitRequestBody(editingBorrador.id, editingBorrador.subject, turnos),
        ),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(mensajeError(data, "No se pudo abrir el circuito."));
      modalCircuito = false;
      notifySuccess("Circuito abierto. Cada turno lo verá en su bandeja de firmas.");
      await cargarCircuito(editingBorrador.id);
    } catch (err) {
      circuitoError = err instanceof Error ? err.message : String(err);
    } finally {
      circuitoLoading = false;
    }
  }

  // ---------------------------------------------------------------------------
  // Radicar (con confirmación)
  // ---------------------------------------------------------------------------
  // Datos mínimos del radicado (Ac. AGN 060/2001 §5.2, B6-23): tipo documental,
  // origen (Salida) y metadatos del tipo se capturan AQUÍ, en el acto de radicar,
  // con los datos a la vista. El destino de un Interno ya vive en el borrador.
  let radTipo = "";
  let radOrigen = "";
  /** @type {Record<string, any>} */
  let radMeta = {};
  /** @type {any} plantilla activa del tipo elegido (null = el tipo no tiene) */
  let radPlantilla = null;
  let radCargandoPlantilla = false;
  let radPlantillaError = "";
  /** Aviso cuando la plantilla del borrador declara un tipo fuera del catálogo. */
  let radAvisoTipo = "";
  /** @type {Record<string, any>} */
  let radErrores = {};
  let radTokenCarga = 0;

  $: tiposOptions = [
    { value: "", label: "— elija el tipo documental —" },
    // Solo tipos con `code`: el backend identifica el tipo por código, nunca por UUID.
    ...(data.tiposDocumentales ?? [])
      .filter((t) => t.code)
      .map((t) => ({ value: t.code, label: t.nombre })),
  ];

  /** Códigos de las dependencias ACTIVAS del usuario (`/auth/context`). */
  $: origenesDelUsuario = codigosDeDependenciasDelUsuario($sessionUser);
  $: origenOptions = origenesDelUsuario.map((c) => {
    const d = (data.dependencias ?? []).find((x) => Number(x.codigo) === c);
    return {
      value: String(c),
      label: d ? `${d.sigla ? d.sigla + " — " : ""}${d.nombre}` : `Dependencia ${c}`,
    };
  });
  $: esSalida = editingBorrador?.doc_type === "S";
  /** Una Salida sin dependencia activa no puede radicarse: el backend daría 422. */
  $: contextoNoCargado = esSalida && !$sessionUser?.context;
  $: sinOrigen = esSalida && !contextoNoCargado && origenesDelUsuario.length === 0;
  /** Interno/Entrada sin dependencia destino: el backend daría 422. */
  $: sinDestino = !!editingBorrador && !esSalida && !editingBorrador.dest_dept_code;

  $: radPropiedades =
    radPlantilla?.json_schema?.properties && typeof radPlantilla.json_schema.properties === "object"
      ? Object.entries(radPlantilla.json_schema.properties)
      : [];
  $: radPropiedadesSoportadas = radPropiedades.filter(
    ([, ps]) => resolveSchemaControl(ps) !== null,
  );
  $: radNoSoportados = radPropiedades.length - radPropiedadesSoportadas.length;

  /** Metadatos a enviar: solo claves del schema, coaccionadas por tipo declarado. */
  function metadatosAEnviar() {
    /** @type {Record<string, any>} */
    const limpio = {};
    for (const [k, ps] of radPropiedadesSoportadas) {
      const v = coerceSchemaValue(ps, radMeta[k]);
      if (v !== undefined) limpio[k] = v;
    }
    return limpio;
  }

  /** Motivo por el que «Sí, radicar» está deshabilitado; "" si se puede. */
  function motivoBloqueo(
    tipo,
    origen,
    cargando,
    plantillaError,
    tiposError,
    soportadas,
    plantilla,
    dest,
    meta,
  ) {
    if (tiposError) return tiposError;
    const falta = faltantes(editingBorrador?.doc_type ?? "S", {
      doc_class: tipo,
      origin_dept_code: origen || null,
      dest_dept_code: dest,
    });
    if (falta.includes("doc_class")) return "Elija el tipo documental para poder radicar.";
    if (falta.includes("origin_dept_code")) return "Elija la dependencia de origen.";
    if (falta.includes("dest_dept_code")) {
      return "El borrador no tiene dependencia destino: ciérrelo y complételo en «Editar».";
    }
    if (cargando) return "Cargando los metadatos del tipo documental…";
    if (plantillaError) return plantillaError;
    const requeridos = Array.isArray(plantilla?.json_schema?.required)
      ? plantilla.json_schema.required
      : [];
    for (const [k, ps] of soportadas) {
      if (requeridos.includes(k) && coerceSchemaValue(ps, meta[k]) === undefined) {
        return `Complete el metadato obligatorio «${ps?.title ?? k}».`;
      }
    }
    return "";
  }
  $: radMotivo = modalRadicar
    ? motivoBloqueo(
        radTipo,
        radOrigen,
        radCargandoPlantilla,
        radPlantillaError,
        data.tiposError,
        radPropiedadesSoportadas,
        radPlantilla,
        editingBorrador?.dest_dept_code ?? null,
        radMeta,
      )
    : "";

  async function cargarPlantillaRadicar() {
    const token = ++radTokenCarga;
    radPlantilla = null;
    radMeta = {};
    radPlantillaError = "";
    if (!radTipo) return;
    radCargandoPlantilla = true;
    try {
      const res = await fetch(
        `/api/v1/metadata/templates?${new URLSearchParams({ tipo_documental: radTipo })}`,
      );
      const lista = await res.json().catch(() => null);
      if (token !== radTokenCarga) return; // respuesta de un tipo ya abandonado
      if (!res.ok || !Array.isArray(lista)) {
        radPlantillaError =
          "No se pudo cargar la plantilla de metadatos de este tipo. Reintente antes de radicar.";
        return;
      }
      const activa = lista.find((t) => t.activo) ?? null;
      radPlantilla = activa;
      if (activa?.json_schema?.properties) {
        radMeta = Object.fromEntries(
          Object.keys(activa.json_schema.properties).map((k) => [k, ""]),
        );
      }
    } catch {
      if (token !== radTokenCarga) return;
      radPlantillaError =
        "No se pudo cargar la plantilla de metadatos de este tipo. Reintente antes de radicar.";
    } finally {
      if (token === radTokenCarga) radCargandoPlantilla = false;
    }
  }

  /** @param {Event} e */
  async function onTipoRadicarChange(e) {
    // Se lee del evento: no depende del orden entre este manejador y el `bind`.
    radTipo = /** @type {HTMLSelectElement} */ (e.target).value;
    radAvisoTipo = "";
    radErrores = {};
    await cargarPlantillaRadicar();
  }

  async function enfocarPrimerVacio() {
    await tick();
    await tick();
    const id = !radTipo ? "rad-tipo" : esSalida && !radOrigen ? "rad-origen" : null;
    const el = id ? document.getElementById(id) : null;
    el?.focus?.();
  }

  /** Tras un 422: el foco va al control señalado o, si no hay, al aviso general. */
  async function enfocarError() {
    await tick();
    await tick();
    const meta = Object.keys(radErrores).find((k) => k.startsWith("meta_") && k !== "metaSub");
    const id = radErrores.tipo
      ? "rad-tipo"
      : radErrores.origen && origenOptions.length !== 1
        ? "rad-origen"
        : meta
          ? `meta-${meta.slice(5)}`
          : null;
    const el = (id && document.getElementById(id)) || document.getElementById("rad-error-general");
    /** @type {HTMLElement|null} */ (el)?.focus?.();
  }

  function pedirConfirmacionRadicar() {
    // Estado LIMPIO en cada apertura: el 2.º ciclo (abrir→cerrar→reabrir) no
    // hereda lo capturado ni los errores del anterior.
    radErrores = {};
    radMeta = {};
    radPlantilla = null;
    radPlantillaError = "";
    radCargandoPlantilla = false;
    radTokenCarga++;
    radAvisoTipo = "";
    radTipo = "";
    radOrigen = "";

    const declarado = (
      plantillas.find((p) => p.id === editingBorrador?.plantilla_id)?.tipo_documental ?? ""
    ).trim();
    if (declarado) {
      const enCatalogo = (data.tiposDocumentales ?? []).some((t) => t.code === declarado);
      if (enCatalogo) radTipo = declarado;
      else {
        radAvisoTipo = `La plantilla declara «${declarado}», que no está en el catálogo de tipos documentales: elija el tipo.`;
      }
    }
    if (esSalida) {
      const activa = $sessionUser?.context?.active_depe_id;
      if (activa != null && origenesDelUsuario.includes(Number(activa))) {
        radOrigen = String(activa);
      } else if (origenesDelUsuario.length === 1) {
        radOrigen = String(origenesDelUsuario[0]);
      }
    }
    modalRadicar = true;
    if (radTipo) cargarPlantillaRadicar();
    enfocarPrimerVacio();
  }

  function cerrarModalRadicar() {
    if (actionLoading) return;
    modalRadicar = false;
  }

  async function confirmarRadicar() {
    if (!editingBorrador || radMotivo) return;
    radErrores = {};
    actionLoading = true;
    // El modal NO se cierra antes de saber el resultado: un 422 debe poder
    // corregirse sin perder lo capturado.
    try {
      /** @type {Record<string, any>} */
      const cuerpo = { tipo_documental: radTipo };
      if (esSalida && radOrigen) cuerpo.origin_dept_code = Number(radOrigen);
      const meta = metadatosAEnviar();
      if (Object.keys(meta).length > 0) cuerpo.metadata = meta;
      const res = await fetch(`/api/v1/borradores/${editingBorrador.id}/radicar`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(cuerpo),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) {
        const detalle = mensajeError(data, "No se pudo radicar el borrador.");
        const codigo = codigoError(data);
        if (codigo === "metadata_validation_failed") {
          const ubicado = ubicarErrorDeCampo(
            campoError(data),
            detalle,
            radPropiedadesSoportadas.map(([k]) => k),
          );
          radErrores = ubicado
            ? {
                [`meta_${ubicado.key}`]: ubicado.error,
                metaSub: { [ubicado.key]: ubicado.subErrors },
                general: "Revise el metadato señalado.",
              }
            : { general: detalle };
        } else if (codigo === "invalid_dependencia") {
          radErrores = { origen: detalle, general: detalle };
        } else if (codigo === "tipo_documental_desconocido") {
          const msg =
            "El tipo documental no existe o está inactivo en el catálogo. Elija otro tipo.";
          radErrores = { tipo: msg, general: msg };
        } else if (codigo === "datos_minimos_incompletos") {
          const campo = campoError(data);
          if (campo === "doc_class") radErrores = { tipo: detalle, general: detalle };
          else if (campo === "origin_dept_code") radErrores = { origen: detalle, general: detalle };
          else radErrores = { general: detalle };
        } else {
          radErrores = { general: detalle };
        }
        enfocarError();
        return;
      }
      modalRadicar = false;
      // data es DocumentResponse con tracking_number
      trackingNumberResult = data.tracking_number ?? null;
      // MEDIO #4: persistir tracking_number y radicado_id en la fila de la lista
      // para que sigan visibles tras cerrar el modal.
      // Cast explícito para que `estado` mantenga la unión literal, no `string`.
      /** @type {import('$lib/types/api.js').BorradorResponse} */
      const updatedBorrador = {
        ...editingBorrador,
        estado: /** @type {'borrador'|'aprobado'|'radicado'} */ ("radicado"),
        radicado_id: data.id ?? editingBorrador.radicado_id,
        _tracking_number: data.tracking_number ?? null,
      };
      borradores = borradores.map((b) => (b.id === editingBorrador.id ? updatedBorrador : b));
      editingBorrador = updatedBorrador;
      modalRadicadoOpen = true;
      drawerOpen = false;
    } catch {
      radErrores = { general: "No se pudo conectar al servidor. Reintente." };
      enfocarError();
    } finally {
      actionLoading = false;
    }
  }

  // ---------------------------------------------------------------------------
  // Helpers de presentación
  // ---------------------------------------------------------------------------
  const ESTADO_CHIP = {
    borrador: "neutral",
    aprobado: "warning",
    radicado: "success",
  };

  const ESTADO_LABEL = {
    borrador: "Borrador",
    aprobado: "Aprobado",
    radicado: "Radicado",
  };

  const DOCTYPE_LABEL = { S: "Salida", I: "Interno" };

  function formatDate(iso) {
    if (!iso) return "—";
    try {
      return new Intl.DateTimeFormat("es-CO", {
        day: "2-digit",
        month: "2-digit",
        year: "numeric",
      }).format(new Date(iso));
    } catch {
      return iso.slice(0, 10);
    }
  }

  // ¿El borrador activo se puede editar? Solo si estado === 'borrador'
  $: canEdit = editingBorrador?.estado === "borrador";
  $: canAprobar = editingBorrador?.estado === "borrador";
  //  El panel del circuito solo se pintaba en estado «aprobado», así que
  //  mientras el borrador estaba en edicion la pantalla no tenia forma de
  //  saber que habia turnos pendientes: se cargaba igual, pero nadie lo
  //  miraba. `circuitoAbierto` es esa misma carga leida donde hace falta.
  $: circuitoAbierto = circuitoActual !== null && turnosCumplidos < turnosDelCircuito.length;
  $: canRadicar = editingBorrador?.estado === "aprobado";

  // ── Previsualización (E23, RF-PRO-05) ──────────────────────────────────────
  let previsualizando = false;
  let previsualizacionFaltantes = [];
  let previsualizacionError = "";

  /**
   * Abre el documento tal como saldrá, sin persistir nada.
   *
   * El PDF se abre en una pestaña por `blob:`; los campos que no resolvieron
   * llegan en `X-Faltantes` y se enseñan aparte. Sin esa lista, la persona
   * vería un hueco en el documento sin saber que es un hueco — y el oficio
   * saldría así al ciudadano.
   */
  async function previsualizar() {
    if (!editingBorrador) return;
    previsualizando = true;
    previsualizacionError = "";
    previsualizacionFaltantes = [];
    try {
      const res = await fetch(`/api/v1/borradores/${editingBorrador.id}/previsualizar`, {
        method: "POST",
      });
      if (!res.ok) {
        const data = await res.json().catch(() => ({}));
        throw new Error(mensajeError(data, "No se pudo generar la previsualización."));
      }
      const crudo = res.headers.get("X-Faltantes") ?? "";
      previsualizacionFaltantes = crudo ? crudo.split(",").filter(Boolean) : [];
      const url = URL.createObjectURL(await res.blob());
      window.open(url, "_blank", "noopener");
      // Se revoca con retraso: revocarlo en el acto deja la pestaña recién
      // abierta sin nada que mostrar.
      setTimeout(() => URL.revokeObjectURL(url), 60_000);
    } catch (err) {
      previsualizacionError = err instanceof Error ? err.message : String(err);
    } finally {
      previsualizando = false;
    }
  }
  $: hasPerm = $permissions.includes("PERM_RADI");

  // Opciones de plantillas para el select
  $: plantillaOptions = [
    { value: "", label: "Sin plantilla" },
    ...plantillas.map((p) => ({ value: p.id, label: p.nombre })),
  ];
</script>

<svelte:head>
  <title>Borradores — Docuboto</title>
</svelte:head>

<!-- =========================================================================
     Página principal
     ========================================================================= -->
<div class="borradores-page">
  <!-- Cabecera -->
  <div class="borradores-page__header">
    <div class="borradores-page__title-row">
      <h1 class="borradores-page__title">Borradores</h1>
      {#if hasPerm}
        <Button icon="fas fa-plus" on:click={openCreate}>Nuevo borrador</Button>
      {/if}
    </div>

    <!-- Filtros de estado -->
    <div class="borradores-page__filters" role="group" aria-label="Filtrar por estado">
      {#each ESTADOS as e (e.value)}
        <button
          type="button"
          class="borradores-page__filter-btn"
          class:borradores-page__filter-btn--active={estadoFilter === e.value}
          aria-pressed={estadoFilter === e.value}
          on:click={() => applyFilter(e.value)}
        >
          {e.label}
        </button>
      {/each}
    </div>
  </div>

  <!-- Error de carga -->
  {#if data.loadError}
    <div class="borradores-page__error" role="alert">
      <i class="fas fa-exclamation-triangle" aria-hidden="true"></i>
      {data.loadError}
    </div>
  {/if}
  {#if data.dependenciasError}
    <div class="borradores-page__error" role="alert" data-testid="borradores-dependencias-error">
      <i class="fas fa-exclamation-triangle" aria-hidden="true"></i>
      {data.dependenciasError}
    </div>
  {/if}

  <!-- Estado de carga -->
  {#if loading}
    <div class="borradores-page__loader">
      <Loader />
    </div>
  {:else if borradores.length === 0}
    <EmptyState
      icon="fa-file-alt"
      title="No hay borradores"
      description={estadoFilter
        ? `No hay borradores en estado "${ESTADO_LABEL[estadoFilter] ?? estadoFilter}".`
        : "Crea el primer borrador con el botón «Nuevo borrador»."}
    />
  {:else}
    <!-- Tabla de borradores -->
    <!-- svelte-ignore a11y-no-noninteractive-tabindex -->
    <!-- Técnica WCAG SCR29: región con overflow horizontal alcanzable con teclado (WCAG 2.1.1). -->
    <div class="borradores-table-wrap" role="region" aria-label="Lista de borradores" tabindex="0">
      <table class="borradores-table" aria-label="Borradores">
        <thead>
          <tr>
            <th scope="col">Asunto</th>
            <th scope="col">Tipo</th>
            <th scope="col">Destino</th>
            <th scope="col">Estado</th>
            <th scope="col">N.° Radicado</th>
            <th scope="col">Creado</th>
            <th scope="col"><span class="sr-only">Acciones</span></th>
          </tr>
        </thead>
        <tbody>
          {#each borradores as borrador (borrador.id)}
            <tr class="borradores-table__row">
              <td class="borradores-table__subject">{borrador.subject}</td>
              <td>{DOCTYPE_LABEL[borrador.doc_type] ?? borrador.doc_type}</td>
              <td>{borrador.dest_dept ?? "—"}</td>
              <td>
                <StatusChip
                  status={ESTADO_CHIP[borrador.estado] ?? "neutral"}
                  label={ESTADO_LABEL[borrador.estado] ?? borrador.estado}
                  dot
                />
              </td>
              <td class="borradores-table__tracking">
                {#if borrador._tracking_number}
                  <span class="borradores-table__tracking-num">{borrador._tracking_number}</span>
                {:else}
                  <span class="borradores-table__tracking-none">—</span>
                {/if}
              </td>
              <td class="borradores-table__date">{formatDate(borrador.created_at)}</td>
              <td class="borradores-table__actions">
                <Button
                  variant="ghost"
                  size="sm"
                  icon="fas fa-pencil-alt"
                  aria-label="Editar borrador {borrador.subject}"
                  on:click={() => openEdit(borrador)}
                >
                  Abrir
                </Button>
              </td>
            </tr>
          {/each}
        </tbody>
      </table>
    </div>
  {/if}
</div>

<!-- =========================================================================
     Drawer: crear / editar borrador
     ========================================================================= -->
<Drawer
  open={drawerOpen}
  title={drawerMode === "create" ? "Nuevo borrador" : "Editar borrador"}
  width="600px"
  on:close={closeDrawer}
>
  <form
    class="borrador-form"
    on:submit|preventDefault={guardar}
    aria-label={drawerMode === "create" ? "Formulario de nuevo borrador" : "Formulario de edición"}
    novalidate
  >
    <!-- Estado visible (solo en edición) -->
    {#if editingBorrador}
      <div class="borrador-form__estado">
        <span class="borrador-form__estado-label">Estado:</span>
        <StatusChip
          status={ESTADO_CHIP[editingBorrador.estado] ?? "neutral"}
          label={ESTADO_LABEL[editingBorrador.estado] ?? editingBorrador.estado}
          dot
        />
      </div>
      {#if linea}
        <LineaEstado {...linea} rutaActual="/borradores" />
      {/if}
    {:else if padre}
      <p class="borrador-form__aviso">
        Responde al radicado <strong>{padre.tracking_number}</strong>: {padre.subject}
      </p>
      {#if respuestaExistente}
        <p class="borrador-form__aviso" role="status">
          Este radicado ya tiene una respuesta en borrador: «{respuestaExistente.subject}».
          <Button size="sm" variant="secondary" on:click={() => openEdit(respuestaExistente)}>
            Abrir ese borrador
          </Button>
        </p>
      {/if}
    {/if}

    <!-- Tipo de documento -->
    <FormField
      id="borrador-doctype"
      label="Tipo de documento"
      type="select"
      bind:value={fDocType}
      required
      disabled={!hasPerm || (editingBorrador !== null && !canEdit)}
      options={[
        { value: "S", label: "Salida" },
        { value: "I", label: "Interno" },
      ]}
    />

    <!-- Asunto -->
    <FormField
      id="borrador-subject"
      label="Asunto"
      type="text"
      bind:value={fSubject}
      placeholder="Descripción breve del documento"
      required
      disabled={!hasPerm || (editingBorrador !== null && !canEdit)}
      error={fSubjectError}
    />

    <!-- Destino -->
    {#if pideDestinatario}
      <FormField
        id="borrador-destinatario"
        label="Destinatario"
        type="text"
        bind:value={fDestinatario}
        maxlength={100}
        hint="Quien envió el radicado que se responde."
        disabled={!hasPerm || (editingBorrador !== null && !canEdit)}
      />
    {:else}
      <FormField
        id="borrador-destdept"
        label="Dependencia destino"
        type="select"
        options={dependenciaOptions}
        bind:value={fDestDept}
        placeholder="Seleccione la dependencia receptora…"
        hint={destinoAnterior
          ? `Destino anterior: «${destinoAnterior}» — elija la dependencia del catálogo.`
          : ""}
        disabled={!hasPerm || (editingBorrador !== null && !canEdit)}
      />
    {/if}

    <!-- Selector de plantilla (solo en creación) -->
    {#if drawerMode === "create" && plantillas.length > 0}
      <FormField
        id="borrador-plantilla"
        label="Plantilla de contenido"
        type="select"
        bind:value={fPlantillaId}
        disabled={!hasPerm}
        options={plantillaOptions}
        hint="Al elegir una plantilla, sus campos se combinan en el servidor y el resultado se carga en el editor."
        on:change={handlePlantillaChange}
      />

      {#if combinacionError}
        <p class="borrador-form__aviso borrador-form__aviso--error" role="alert">
          {combinacionError}
        </p>
      {:else if combinacionFaltantes.length > 0}
        <!-- Un campo vacío en silencio es el defecto que esta lista evita: el
             oficio saldría con un hueco donde debía ir un dato, y nadie lo
             sabría hasta que llegara al ciudadano. -->
        <p class="borrador-form__aviso" role="status">
          Sin datos para {combinacionFaltantes.length === 1 ? "el campo" : "los campos"}:
          <strong>{combinacionFaltantes.join(", ")}</strong>. Complételos en el texto antes de
          radicar.
        </p>
      {/if}
    {/if}

    <!-- Aviso persistente de campos sin dato (E23, RF-PRO-01).
         Se enseña SIEMPRE que el borrador los tenga guardados, no solo en el
         momento de elegir la plantilla: quien abre el borrador al día siguiente
         —o quien no es quien lo creó— vería un espacio en blanco en mitad del
         oficio sin nada que le diga que ahí faltaba un dato.
         Es un hecho sobre la combinación, no sobre el texto de ahora, y por eso
         no desaparece al editar: borrarlo a la primera pulsación quitaría el
         aviso justo cuando alguien empieza a tocar el documento sin haber
         rellenado necesariamente los huecos. -->
    {#if drawerMode === "edit" && faltantesGuardados.length > 0}
      <p class="borrador-form__aviso" role="status">
        Al combinar la plantilla no había datos para
        {faltantesGuardados.length === 1 ? "el campo" : "los campos"}:
        <strong>{faltantesGuardados.join(", ")}</strong>. Compruebe que el texto está completo antes
        de radicar.
      </p>
    {/if}

    <!-- Editor de cuerpo -->
    <RichEditor
      id="borrador-cuerpo"
      label="Contenido del documento"
      protegerMarcadores
      bind:value={fCuerpo}
      placeholder="Redacte el cuerpo del documento aquí…"
      disabled={!hasPerm || (editingBorrador !== null && !canEdit)}
    />

    <!-- Botón guardar -->
    {#if hasPerm && (editingBorrador === null || canEdit)}
      <div class="borrador-form__save-row">
        <Button type="submit" icon="fas fa-save" loading={actionLoading}>
          {drawerMode === "create" ? "Crear borrador" : "Guardar cambios"}
        </Button>
      </div>
    {/if}
  </form>

  <!-- Acciones de flujo (solo en edición) -->
  {#if editingBorrador && hasPerm}
    <div class="borrador-form__flow-actions">
      <hr class="borrador-form__divider" aria-hidden="true" />
      <p class="borrador-form__flow-title">Acciones de flujo</p>

      <!-- Previsualizar: ver ANTES de gastar el número (E23, RF-PRO-05) -->
      {#if editingBorrador}
        <Button
          variant="secondary"
          icon="fas fa-file-pdf"
          loading={previsualizando}
          on:click={previsualizar}
        >
          Previsualizar documento
        </Button>
        {#if previsualizacionFaltantes.length > 0}
          <p class="borrador-form__aviso" role="status">
            El documento sale sin {previsualizacionFaltantes.length === 1
              ? "el campo"
              : "los campos"}:
            <strong>{previsualizacionFaltantes.join(", ")}</strong>.
          </p>
        {/if}
        {#if previsualizacionError}
          <p class="borrador-form__aviso borrador-form__aviso--error" role="alert">
            {previsualizacionError}
          </p>
        {/if}
      {/if}

      <!-- Aprobar. El circuito ATA (E23, RF-PRO-09): con turnos sin resolver
           el backend responde 409 `circuito_pendiente`, y ofrecer aquí un
           botón que solo puede fallar convierte una regla en un tropiezo. -->
      {#if canAprobar}
        {#if circuitoAbierto}
          <p class="borrador-aviso" role="status">
            <i class="fas fa-hourglass-half" aria-hidden="true"></i>
            Este borrador tiene un circuito de aprobación abierto: quedan
            {turnosDelCircuito.length - turnosCumplidos} de {turnosDelCircuito.length}
            turnos por resolver. Se aprueba solo cuando el circuito termine.
          </p>
        {:else}
          <Button
            variant="secondary"
            icon="fas fa-check-circle"
            loading={actionLoading}
            on:click={aprobar}
          >
            Aprobar borrador
          </Button>
        {/if}
      {/if}

      <!-- Circuito de aprobación y firma (E23 Inc.4, RF-PRO-10).
           Va antes de Radicar porque ese es el orden del trámite: varios dan su
           visto bueno, uno firma, y solo entonces sale el documento. -->
      {#if canRadicar}
        {#if circuitoActual}
          <div class="borrador-circuito" role="status">
            <p class="borrador-circuito__titulo">
              Circuito abierto — {turnosCumplidos} de {turnosDelCircuito.length} cumplidos
            </p>
            <ol class="borrador-circuito__turnos">
              <!-- Los nombres de campo salen del contrato REAL (`TurnoItem`):
                   `items`, `estado`, `decidido_at`. Una primera versión los
                   adivinó —`turnos`, `firmado_at`— y el panel salía «turno 1 de
                   0» con el circuito perfectamente creado en la base de datos:
                   el contrato de un servicio se lee, no se supone. -->
              {#each turnosDelCircuito as turno (turno.orden)}
                <li
                  class="borrador-circuito__turno"
                  class:borrador-circuito__turno--hecho={turno.estado !== "pendiente"}
                  class:borrador-circuito__turno--actual={turno.orden === ordenActual}
                >
                  <span class="borrador-circuito__rol">
                    {turno.rol === "firma" ? "Firma" : "Visto bueno"}
                  </span>
                  <span class="borrador-circuito__quien">
                    {nombreDe(turno.firmante_id)}
                  </span>
                  {#if turno.estado !== "pendiente"}
                    <i class="fas fa-check" aria-label={`turno ${turno.estado}`}></i>
                  {/if}
                </li>
              {/each}
            </ol>
            <p class="borrador-circuito__nota">
              Si el texto del documento cambia, las aprobaciones recogidas dejan de valer y hay que
              abrir el circuito de nuevo.
            </p>
          </div>
        {:else}
          <Button variant="secondary" icon="fas fa-user-check" on:click={abrirModalCircuito}>
            Abrir circuito de firmas
          </Button>
        {/if}
      {/if}

      <!-- Devolver a edición (solo si aprobado y sin radicar) -->
      {#if canRadicar}
        <Button
          variant="secondary"
          icon="fas fa-rotate-left"
          loading={actionLoading}
          on:click={devolverABorrador}
        >
          Devolver a edición
        </Button>
        {#if circuitoActual && turnosCumplidos > 0}
          <!-- Decirlo ANTES de pulsar. Reabrir no tira nada por sí solo, pero
               si se corrige el texto —que es para lo que se reabre— las
               aprobaciones ya recogidas dejan de valer, y quien las pidió
               debería saberlo antes de volver a pedirlas. -->
          <p class="borrador-form__aviso" role="status">
            Hay {turnosCumplidos}
            {turnosCumplidos === 1 ? "turno cumplido" : "turnos cumplidos"} en el circuito. Si corrige
            el texto habrá que recogerlos de nuevo.
          </p>
        {/if}
      {/if}

      <!-- Radicar (solo si aprobado Y con el circuito resuelto).
           El circuito se abre sobre un borrador YA aprobado —ese es el orden
           del trámite—, así que la vía real para saltárselo no era aprobar dos
           veces: era radicar con los turnos sin resolver. Y radicar es peor,
           porque consume el número inmutable: aprobar de más se deshace
           devolviendo a edición, un consecutivo gastado no se devuelve nunca. -->
      {#if canRadicar}
        {#if sinDestino}
          <p class="borrador-aviso" role="status" id="borrador-sin-destino">
            <i class="fas fa-building-circle-exclamation" aria-hidden="true"></i>
            El borrador no tiene dependencia destino: sin ella el radicado no se puede completar.
          </p>
        {/if}
        {#if circuitoAbierto}
          <p class="borrador-aviso" role="status">
            <i class="fas fa-hourglass-half" aria-hidden="true"></i>
            No se puede radicar todavía: quedan
            {turnosDelCircuito.length - turnosCumplidos} de {turnosDelCircuito.length}
            turnos del circuito por resolver. Radicar consume el número, y el número no se devuelve.
          </p>
        {:else if contextoNoCargado}
          <p class="borrador-aviso" role="status" id="borrador-contexto-no-cargado">
            <i class="fas fa-triangle-exclamation" aria-hidden="true"></i>
            No se pudo cargar su contexto de dependencias, así que no se sabe desde qué dependencia radicar.
            Recargue la página; si persiste, avise a un administrador.
          </p>
        {:else if sinOrigen}
          <p class="borrador-aviso" role="status" id="borrador-sin-origen">
            <i class="fas fa-user-lock" aria-hidden="true"></i>
            No tiene una dependencia activa asignada: una Salida se radica desde su dependencia de origen.
            Pida a un administrador que se la asigne.
          </p>
        {:else}
          <Button
            icon="fas fa-paper-plane"
            loading={actionLoading}
            on:click={pedirConfirmacionRadicar}
          >
            Radicar
          </Button>
        {/if}
      {/if}

      <!-- Radicado — estado final, tracking_number visible (MEDIO #4) -->
      {#if editingBorrador.estado === "radicado"}
        <div class="borrador-form__flow-done" role="status">
          <i class="fas fa-check-double" aria-hidden="true"></i>
          <span>Este borrador ya fue radicado.</span>
          {#if editingBorrador._tracking_number}
            <span>
              N.° <strong>{editingBorrador._tracking_number}</strong>
            </span>
          {:else if editingBorrador.radicado_id}
            <span class="sr-only">ID de radicado: {editingBorrador.radicado_id}</span>
          {/if}
        </div>
      {/if}
    </div>
  {/if}
</Drawer>

<!-- =========================================================================
     Modal: confirmación de radicación
     ========================================================================= -->
<Modal open={modalRadicar} title="Confirmar radicación" size="md" on:close={cerrarModalRadicar}>
  <div class="rad-form">
    <p class="modal-confirm__text">
      Se generará un radicado real con número de control inmutable; la acción no puede deshacerse.
      Confirme los datos mínimos del radicado.
    </p>

    {#if data.tiposError}
      <p class="borrador-aviso" role="alert">{data.tiposError}</p>
    {/if}
    {#if radAvisoTipo}
      <p class="borrador-aviso" role="status">{radAvisoTipo}</p>
    {/if}

    <FormField
      id="rad-tipo"
      label="Tipo documental"
      type="select"
      required
      options={tiposOptions}
      bind:value={radTipo}
      on:change={onTipoRadicarChange}
      error={radErrores.tipo ?? ""}
    />

    {#if esSalida}
      {#if origenOptions.length === 1}
        <p class="rad-form__fijo" id="rad-origen-fijo">
          <span class="rad-form__etiqueta">Dependencia de origen</span>
          <strong>{origenOptions[0].label}</strong>
        </p>
      {:else}
        <FormField
          id="rad-origen"
          label="Dependencia de origen"
          type="select"
          required
          options={[{ value: "", label: "— elija la dependencia —" }, ...origenOptions]}
          bind:value={radOrigen}
          error={radErrores.origen ?? ""}
        />
      {/if}
    {:else}
      <p class="rad-form__fijo" id="rad-destino-fijo">
        <span class="rad-form__etiqueta">Dependencia destino</span>
        <strong>
          {#if editingBorrador?.dest_dept_code}
            {nombreDestino(editingBorrador)}
          {:else}
            Sin definir
          {/if}
        </strong>
      </p>
    {/if}

    {#if radCargandoPlantilla}
      <p class="rad-form__estado" role="status">Cargando los metadatos del tipo documental…</p>
    {:else if radPlantillaError}
      <p class="borrador-aviso" role="alert">
        {radPlantillaError}
        <Button variant="ghost" size="sm" on:click={cargarPlantillaRadicar}>Reintentar</Button>
      </p>
    {/if}

    {#if radPropiedades.length > 0}
      <fieldset class="rad-form__meta">
        <legend>Metadatos del tipo documental</legend>
        {#each radPropiedadesSoportadas as [key, propSchema] (key)}
          <SchemaField
            propKey={key}
            schema={propSchema}
            required={Array.isArray(radPlantilla?.json_schema?.required) &&
              radPlantilla.json_schema.required.includes(key)}
            bind:value={radMeta[key]}
            error={radErrores[`meta_${key}`] ?? ""}
            subErrors={radErrores.metaSub?.[key] ?? {}}
          />
        {/each}
        {#if radNoSoportados > 0}
          <p class="rad-form__estado" role="status">
            {radNoSoportados}
            {radNoSoportados === 1 ? "campo" : "campos"} de la plantilla no se
            {radNoSoportados === 1 ? "puede editar" : "pueden editar"} aquí.
          </p>
        {/if}
      </fieldset>
    {/if}

    {#if radErrores.general}
      <p class="borrador-aviso rad-form__error" role="alert" id="rad-error-general" tabindex="-1">
        {radErrores.general}
      </p>
    {/if}
    {#if radMotivo}
      <p class="rad-form__estado" id="rad-motivo">{radMotivo}</p>
    {/if}
  </div>
  <svelte:fragment slot="footer">
    <Button variant="ghost" on:click={cerrarModalRadicar}>Cancelar</Button>
    <Button
      icon="fas fa-paper-plane"
      loading={actionLoading}
      disabled={!!radMotivo}
      aria-describedby={radMotivo ? "rad-motivo" : undefined}
      on:click={confirmarRadicar}
    >
      Sí, radicar
    </Button>
  </svelte:fragment>
</Modal>

<!-- =========================================================================
     Modal: resultado de radicación exitosa
     ========================================================================= -->
<Modal
  open={modalRadicadoOpen}
  title="Radicado generado"
  size="sm"
  on:close={() => (modalRadicadoOpen = false)}
>
  <div class="modal-success">
    <i class="fas fa-check-circle modal-success__icon" aria-hidden="true"></i>
    <p class="modal-success__text">El borrador fue radicado exitosamente.</p>
    {#if trackingNumberResult}
      <p class="modal-success__tracking" aria-live="polite">
        Número de radicado:
        <strong>{trackingNumberResult}</strong>
      </p>
    {/if}
  </div>
  <svelte:fragment slot="footer">
    {#if esSalida && $permissions.includes("PERM_RADI_SALIDA")}
      <Button variant="secondary" href="/envios">Registrar el envío</Button>
    {/if}
    <Button on:click={() => (modalRadicadoOpen = false)}>Cerrar</Button>
  </svelte:fragment>
</Modal>

<!-- =========================================================================
     Modal: componer el circuito de aprobación y firma (E23 Inc.4, RF-PRO-10)
     ========================================================================= -->
<Modal
  open={modalCircuito}
  title="Circuito de firmas"
  size="md"
  on:close={() => (modalCircuito = false)}
>
  <p class="circuito-modal__intro">
    Los turnos se cumplen <strong>en orden</strong>. Quien da visto bueno aprueba el documento;
    quien firma produce el documento definitivo, y va el último.
  </p>

  {#if firmantesDisponibles.length === 0 && !circuitoError}
    <p class="circuito-modal__vacio">Cargando personas…</p>
  {/if}

  {#each turnos as turno, idx (idx)}
    <div class="circuito-modal__turno">
      <span class="circuito-modal__orden" aria-hidden="true">{idx + 1}</span>

      <label class="circuito-modal__campo">
        <span class="circuito-modal__label">Persona</span>
        <select bind:value={turno.firmante_id} class="circuito-modal__select">
          <option value="">Elija una persona…</option>
          {#each firmantesDisponibles as u (u.id ?? u.user_id)}
            <option value={u.id ?? u.user_id}>{u.nombre ?? u.name ?? u.username}</option>
          {/each}
        </select>
      </label>

      <label class="circuito-modal__campo">
        <span class="circuito-modal__label">Actúa como</span>
        <select bind:value={turno.rol} class="circuito-modal__select">
          <option value="visto_bueno">Visto bueno</option>
          <option value="firma">Firma</option>
        </select>
      </label>

      <button
        type="button"
        class="circuito-modal__quitar"
        aria-label={`Quitar el turno ${idx + 1}`}
        on:click={() => quitarTurno(idx)}
      >
        <i class="fas fa-times" aria-hidden="true"></i>
      </button>
    </div>
  {/each}

  <button type="button" class="circuito-modal__agregar" on:click={agregarTurno}>
    <i class="fas fa-plus" aria-hidden="true"></i> Añadir turno
  </button>

  <!-- Las tres condiciones se dicen ANTES de pulsar, no como error después: el
       backend las rechaza igual, pero enterarse por un 400 obliga a rehacer el
       formulario entero para averiguar qué faltaba. -->
  {#if turnos.length > 0 && !hayFirma}
    <p class="borrador-form__aviso" role="status">
      Falta el turno de firma: sin él no hay documento definitivo y el borrador no podría salir.
    </p>
  {/if}
  {#if hayRepetidos}
    <p class="borrador-form__aviso borrador-form__aviso--error" role="alert">
      Una misma persona aparece dos veces: acabaría dando el visto bueno a su propia firma.
    </p>
  {/if}
  {#if circuitoError}
    <p class="borrador-form__aviso borrador-form__aviso--error" role="alert">{circuitoError}</p>
  {/if}

  <svelte:fragment slot="footer">
    <Button variant="ghost" on:click={() => (modalCircuito = false)}>Cancelar</Button>
    <Button
      icon="fas fa-user-check"
      loading={circuitoLoading}
      disabled={!turnosCompletos || !hayFirma || hayRepetidos}
      on:click={crearCircuito}
    >
      Abrir circuito
    </Button>
  </svelte:fragment>
</Modal>

<style lang="scss">
  @use "$styles/_tokens" as t;

  .borradores-page {
    padding: var(--op-space-5);
    max-width: var(--op-content-max);

    &__header {
      display: flex;
      flex-direction: column;
      gap: var(--op-space-3);
      margin-bottom: var(--op-space-5);
    }

    &__title-row {
      display: flex;
      align-items: center;
      justify-content: space-between;
      flex-wrap: wrap;
      gap: var(--op-space-3);
    }

    &__title {
      font-weight: var(--op-weight-bold);
      color: var(--op-text);
      margin: 0;
    }

    &__filters {
      display: flex;
      flex-wrap: wrap;
      gap: var(--op-space-2);
    }

    &__filter-btn {
      padding: var(--op-space-1) var(--op-space-3);
      font-size: var(--op-font-sm);
      font-family: var(--op-font-family);
      border: 1px solid var(--op-border);
      border-radius: var(--op-radius-full);
      background: var(--op-surface);
      color: var(--op-text-secondary);
      cursor: pointer;
      transition:
        background var(--op-transition),
        color var(--op-transition),
        border-color var(--op-transition);

      &:hover {
        background: var(--op-primary-light);
        color: var(--op-primary-dark);
        border-color: var(--op-primary-light);
      }

      &--active {
        background: var(--op-primary-dark);
        color: var(--op-surface);
        border-color: var(--op-primary-dark);

        &:hover {
          background: var(--op-brand-700);
          border-color: var(--op-brand-700);
        }
      }

      &:focus-visible {
        outline: 2px solid var(--op-primary);
        outline-offset: 2px;
      }
    }

    &__error {
      display: flex;
      align-items: center;
      gap: var(--op-space-2);
      padding: var(--op-space-3) var(--op-space-4);
      background: var(--op-error-bg);
      color: var(--op-error-fg);
      border-radius: var(--op-radius);
      font-size: var(--op-font-sm);
      margin-bottom: var(--op-space-4);
    }

    &__loader {
      display: flex;
      justify-content: center;
      padding: var(--op-space-7);
    }
  }

  // ---------------------------------------------------------------------------
  // Tabla de borradores
  // ---------------------------------------------------------------------------
  .borradores-table-wrap {
    overflow-x: auto;
    // `position: relative` NO es cosmético: sin bloque contenedor propio, un
    // `position: absolute` de dentro (el `sr-only` de las cabeceras) se resuelve
    // contra el DOCUMENTO y este `overflow` no lo alcanza — desplazaba la página
    // entera hacia una franja vacía. Ver el hallazgo de los 390 px.
    position: relative;
    border: 1px solid var(--op-border);
    border-radius: var(--op-radius);

    &:focus-visible {
      outline: 2px solid var(--op-primary);
      outline-offset: -2px;
    }
  }

  .borradores-table {
    width: 100%;
    border-collapse: collapse;
    font-size: var(--op-font-sm);

    th,
    td {
      padding: var(--op-space-3) var(--op-space-4);
      text-align: left;
      border-bottom: 1px solid var(--op-border);
    }

    th {
      background: var(--op-bg);
      font-weight: var(--op-weight-medium);
      color: var(--op-text-secondary);
      font-size: var(--op-font-xs);
      text-transform: uppercase;
      letter-spacing: 0.04em;
    }

    tbody tr:last-child td {
      border-bottom: none;
    }

    &__row:hover td {
      background: var(--op-primary-light);

      // Contraste AA (revisión UX lote 2): `--op-text-secondary` sobre
      // `--op-primary-light` mide ~4.0:1, bajo AA — se sube a `--op-text`
      // (que sí cumple) solo mientras el puntero está sobre la fila.
      &.borradores-table__date,
      .borradores-table__tracking-none {
        color: var(--op-text);
      }
    }

    &__subject {
      font-weight: var(--op-weight-medium);
      color: var(--op-text);
      max-width: 280px;
      white-space: nowrap;
      overflow: hidden;
      text-overflow: ellipsis;
    }

    &__date {
      color: var(--op-text-secondary);
      white-space: nowrap;
    }

    &__tracking {
      white-space: nowrap;
    }

    &__tracking-num {
      font-weight: var(--op-weight-medium);
      color: var(--op-primary-dark);
      font-size: var(--op-font-xs);
      background: var(--op-primary-light);
      padding: 2px var(--op-space-2);
      border-radius: var(--op-radius-sm);
    }

    &__tracking-none {
      color: var(--op-text-secondary);
    }

    &__actions {
      width: 80px;
    }
  }

  // ---------------------------------------------------------------------------
  // Formulario del drawer
  // ---------------------------------------------------------------------------
  .borrador-form {
    display: flex;
    flex-direction: column;
    gap: var(--op-space-4);

    &__estado {
      display: flex;
      align-items: center;
      gap: var(--op-space-2);
      padding: var(--op-space-2) var(--op-space-3);
      background: var(--op-bg);
      border-radius: var(--op-radius);
      font-size: var(--op-font-sm);
    }

    &__estado-label {
      color: var(--op-text-secondary);
    }

    &__save-row {
      display: flex;
      justify-content: flex-end;
    }
  }

  // Acciones de flujo debajo del formulario
  .borrador-form__flow-actions {
    display: flex;
    flex-direction: column;
    gap: var(--op-space-3);
    padding-top: var(--op-space-2);
  }

  .borrador-form__divider {
    border: none;
    border-top: 1px solid var(--op-border);
    margin: 0;
  }

  .borrador-form__flow-title {
    font-size: var(--op-font-sm);
    font-weight: var(--op-weight-medium);
    color: var(--op-text-secondary);
    margin: 0;
  }

  .borrador-form__flow-done {
    display: flex;
    align-items: center;
    flex-wrap: wrap;
    gap: var(--op-space-2);
    font-size: var(--op-font-sm);
    color: var(--op-success-fg);
    background: var(--op-success-bg);
    padding: var(--op-space-2) var(--op-space-3);
    border-radius: var(--op-radius);
    margin: 0;

    strong {
      font-weight: var(--op-weight-bold);
    }
  }

  // ---------------------------------------------------------------------------
  // Modales
  // ---------------------------------------------------------------------------
  .modal-confirm__text {
    font-size: var(--op-font-sm);
    color: var(--op-text);
    line-height: var(--op-line-height);
    margin: 0;
  }

  .modal-success {
    display: flex;
    flex-direction: column;
    align-items: center;
    gap: var(--op-space-3);
    text-align: center;
    padding: var(--op-space-3) 0;

    &__icon {
      font-size: var(--op-font-2xl);
      color: var(--op-success);
    }

    &__text {
      font-size: var(--op-font-sm);
      color: var(--op-text);
      margin: 0;
    }

    &__tracking {
      font-size: var(--op-font-md);
      color: var(--op-text);
      background: var(--op-primary-light);
      padding: var(--op-space-2) var(--op-space-4);
      border-radius: var(--op-radius);
      margin: 0;

      strong {
        color: var(--op-primary-dark);
        font-weight: var(--op-weight-bold);
      }
    }
  }

  // ── Circuito de aprobación y firma (E23 Inc.4, RF-PRO-10) ──────────────────
  //  Aviso en prosa: NO va dentro de un contenedor flex. Cinco avisos de esta
  //  familia acabaron troceados en columnas de una palabra por heredar un
  //  `display: flex` del padre — el texto se lee entero o no se lee.
  .borrador-aviso {
    display: block;
    font-size: var(--op-font-sm);
    color: var(--op-text-secondary);
    background: var(--op-surface);
    border: 1px solid var(--op-border);
    border-radius: var(--op-radius);
    padding: var(--op-space-3);
    line-height: 1.5;

    i {
      margin-right: var(--op-space-2);
      color: var(--op-warning);
    }
  }

  .borrador-circuito {
    border: 1px solid var(--op-border);
    border-radius: var(--op-radius);
    padding: var(--op-space-3);
    background: var(--op-surface);

    &__titulo {
      font-size: var(--op-font-sm);
      font-weight: var(--op-weight-bold);
      margin-bottom: var(--op-space-2);
    }

    &__turnos {
      list-style: none;
      margin: 0 0 var(--op-space-2);
      padding: 0;
      counter-reset: turno;
    }

    &__turno {
      display: flex;
      align-items: baseline;
      gap: var(--op-space-2);
      padding: var(--op-space-1) 0;
      font-size: var(--op-font-sm);
      color: var(--op-text-secondary);

      &--hecho {
        color: var(--op-success-fg);
      }

      &--actual {
        color: var(--op-text);
        font-weight: var(--op-weight-medium);
      }
    }

    &__rol {
      flex: 0 0 auto;
      font-size: var(--op-font-xs);
      text-transform: uppercase;
      letter-spacing: 0.03em;
    }

    &__quien {
      // Sin `min-width: 0` el nombre se trocea por palabras dentro del flex.
      flex: 1 1 auto;
      min-width: 0;
    }

    &__nota {
      font-size: var(--op-font-xs);
      color: var(--op-text-secondary);
      line-height: var(--op-line-height);
    }
  }

  .circuito-modal {
    &__intro,
    &__vacio {
      font-size: var(--op-font-sm);
      color: var(--op-text-secondary);
      line-height: var(--op-line-height);
      margin-bottom: var(--op-space-3);
    }

    &__turno {
      display: flex;
      align-items: flex-end;
      gap: var(--op-space-2);
      margin-bottom: var(--op-space-2);
    }

    &__orden {
      flex: 0 0 auto;
      width: 1.75rem;
      height: 1.75rem;
      display: flex;
      align-items: center;
      justify-content: center;
      border-radius: var(--op-radius-full);
      background: var(--op-primary-light);
      color: var(--op-primary-dark);
      font-size: var(--op-font-xs);
      font-weight: var(--op-weight-bold);
    }

    &__campo {
      flex: 1 1 0;
      min-width: 0;
      display: flex;
      flex-direction: column;
      gap: var(--op-space-1);
    }

    &__label {
      font-size: var(--op-font-xs);
      color: var(--op-text-secondary);
    }

    &__select {
      width: 100%;
      padding: var(--op-space-2);
      border: 1px solid var(--op-border);
      border-radius: var(--op-radius);
      background: var(--op-bg);
      color: var(--op-text);
      font-family: var(--op-font-family);
      font-size: var(--op-font-sm);
    }

    &__quitar {
      flex: 0 0 auto;
      background: none;
      border: none;
      cursor: pointer;
      color: var(--op-text-secondary);
      padding: var(--op-space-2);

      &:hover,
      &:focus-visible {
        color: var(--op-error-fg);
      }
    }

    &__agregar {
      display: inline-flex;
      align-items: center;
      gap: var(--op-space-2);
      background: none;
      border: 1px dashed var(--op-border);
      border-radius: var(--op-radius);
      padding: var(--op-space-2) var(--op-space-3);
      cursor: pointer;
      color: var(--op-primary);
      font-family: var(--op-font-family);
      font-size: var(--op-font-sm);
      margin-bottom: var(--op-space-3);
    }
  }

  .rad-form {
    display: flex;
    flex-direction: column;
    gap: var(--op-space-3);

    &__fijo {
      display: flex;
      flex-direction: column;
      gap: var(--op-space-1);
      margin: 0;
    }

    &__etiqueta {
      font-size: var(--op-font-xs);
      color: var(--op-text-secondary);
    }

    &__estado {
      margin: 0;
      font-size: var(--op-font-sm);
      color: var(--op-text-secondary);
    }

    &__meta {
      border: 1px solid var(--op-border);
      border-radius: var(--op-radius);
      padding: var(--op-space-3);
      display: flex;
      flex-direction: column;
      gap: var(--op-space-3);
      min-width: 0;

      legend {
        font-size: var(--op-font-sm);
        font-weight: var(--op-weight-bold);
        padding: 0 var(--op-space-2);
      }
    }
  }
</style>
