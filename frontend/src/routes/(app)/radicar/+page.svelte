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
  radicar/+page.svelte — Radicación guiada E/S/I (T-09, RF-UI-04).

  Stepper en una sola vista — sin multi-pestaña:
    Paso 0: Documento (subir archivo o llenar el formulario)
    Paso 1: Tipo de radicado (E / S / I)
    Paso 2: Metadatos (asunto, remitente, dependencias, campos extra del tipo documental)
    Paso 3: Anexos (drag-drop svelte-dnd-action)
    Paso 4: Clasificación TRD/CCD
    Paso 5: Flujo / destino
    [Confirmación atómica → POST /api/v1/documents]

  El número de radicado lo asigna el backend. Se muestra al confirmar.

  Nota: El cuerpo de Salida/Interno usa el editor rico TipTap (RichEditor, T-12b);
        la app sanea el HTML al guardar y al leer (html_sanitizer.py). Las Entradas mantienen
        observaciones de texto plano.
-->

<script>
  import { onDestroy } from "svelte";
  import { vigilarInactividad } from "$lib/utils/inactividad.js";
  import { permissions } from "$lib/stores/auth.js";
  import {
    DOC_TYPE_OPTIONS,
    construirPayload,
    crearFormularioRadicar,
    formatSize,
    nuevoAnexo,
  } from "$lib/stores/radicarForm.js";
  import { notify } from "$lib/stores/notifications.js";
  import { campoError, codigoError, mensajeError } from "$lib/utils/apiError.js";
  import Stepper from "$lib/components/ui/Stepper.svelte";
  import FormField from "$lib/components/ui/FormField.svelte";
  import Button from "$lib/components/ui/Button.svelte";
  import Loader from "$lib/components/ui/Loader.svelte";
  import { resolveSchemaControl, ubicarErrorDeCampo } from "$lib/utils/schemaField.js";
  import CargaAnexos from "$lib/components/features/radicar/CargaAnexos.svelte";
  import ClasificacionTrd from "$lib/components/features/radicar/ClasificacionTrd.svelte";
  import ConfirmarRadicado from "$lib/components/features/radicar/ConfirmarRadicado.svelte";
  import DestinoBloque from "$lib/components/features/radicar/DestinoBloque.svelte";
  import DocumentoBloque from "$lib/components/features/radicar/DocumentoBloque.svelte";
  import ExitoRadicado from "$lib/components/features/radicar/ExitoRadicado.svelte";
  import MetadatosBloque from "$lib/components/features/radicar/MetadatosBloque.svelte";
  import RemitenteBloque from "$lib/components/features/radicar/RemitenteBloque.svelte";
  import ResumenRadicado from "$lib/components/features/radicar/ResumenRadicado.svelte";
  import TipoRadicadoBloque from "$lib/components/features/radicar/TipoRadicadoBloque.svelte";
  import {
    TOPE_INGESTA_BYTES,
    EXTRACT_INTENTOS,
    EXTRACT_ESPERA_MS,
    EXTRACT_PLAZO_MS,
    EXTRACT_PLAZO_TOTAL_MS,
    camposBase,
    camposPlantilla,
    aplicarExtracto,
    extractoSeReintenta,
  } from "$lib/utils/extractFields.js";
  // Las llamadas a la app (subida de archivos, creación de radicado, plantillas)
  // van a /api/v1/* por el proxy BFF único, que lee la cookie httpOnly en el
  // servidor — el token nunca alcanza el JS del cliente (D-05, ADR-056).

  /** @type {{ user: any, dependencias: any[], trdSeries: any[], tiposDocumentales: any[] }} */
  export let data;

  // ---------------------------------------------------------------------------
  // Stepper
  // ---------------------------------------------------------------------------
  const STEP_DOCUMENTO = 0;
  const STEP_TIPO = 1;
  const STEP_METADATOS = 2;
  const STEP_ANEXOS = 3;
  const STEP_TRD = 4;
  const STEP_FLUJO = 5;
  const STEP_LABELS = [
    "Documento",
    "Tipo",
    "Metadatos",
    "Anexos",
    "Clasificación TRD",
    "Flujo / Destino",
  ];
  let currentStep = 0;

  // ---------------------------------------------------------------------------
  // Paso 0 — Tipo de radicado
  // ---------------------------------------------------------------------------

  // ---------------------------------------------------------------------------
  // Paso 1 — Metadatos
  // ---------------------------------------------------------------------------
  // Los campos del formulario viven en un store propio de esta página, que
  // comparten los bloques (`$lib/components/features/radicar/`).
  const form = crearFormularioRadicar();

  /** @type {any} plantilla activa del tipo documental (null = sin plantilla) */
  let activeTemplate = null;
  /** @type {boolean} */
  let loadingTemplate = false;

  // Errores de validación por campo
  let errors = /** @type {Record<string, string>} */ ({});

  // ---------------------------------------------------------------------------
  // Paso 0 — Documento (archivo o formulario)
  // ---------------------------------------------------------------------------
  /** @type {''|'form'|'file'} */
  let entryMode = "";
  /** @type {File|null} */
  let entryFile = null;
  /** @type {string|null} */
  let entryFileId = null;
  /** @type {string|null} */
  let stagingRef = null;
  /** @type {string|null} */
  let fileRef = null;
  /** @type {''|'received'|'processing'|'indexed'|'failed'} */
  let ingestState = "";
  let ingestError = "";
  let ingestBusy = false;
  /** Evita un segundo extracto si el poll y el arranque coinciden. */
  let extractEnCurso = false;
  let extractTerminado = false;
  /** @type {ReturnType<typeof setInterval>|null} */
  let pollTimer = null;
  /** Campos rellenados por extracto; editar uno quita su chip. */
  let aiMarked = new Set();
  /** Valor que dejó el extracto, para detectar edición. */
  let aiValues = /** @type {Record<string, string>} */ ({});
  const ETIQUETA_ESTADO = {
    received: "Recibido",
    processing: "Procesando",
    indexed: "Indexado",
    failed: "Falló",
  };

  function unmark(key) {
    if (!aiMarked.has(key)) return;
    const next = new Set(aiMarked);
    next.delete(key);
    aiMarked = next;
  }

  /**
   * @param {Record<string, string>} applied
   * @param {string} [prefix]
   */
  function markApplied(applied, prefix = "") {
    const next = new Set(aiMarked);
    const values = { ...aiValues };
    for (const [k, v] of Object.entries(applied)) {
      const key = `${prefix}${k}`;
      next.add(key);
      values[key] = v;
    }
    aiValues = values;
    aiMarked = next;
  }

  /** @param {string} key @param {any} current */
  function unmarkEdited(key, current) {
    if (!aiMarked.has(key)) return;
    if (String(current ?? "") === String(aiValues[key] ?? "")) return;
    unmark(key);
  }

  $: unmarkEdited("direction", $form.docType);
  $: unmarkEdited("subject", $form.subject);
  $: unmarkEdited("doc_class", $form.docClass);
  $: unmarkEdited("nivel_seguridad", $form.nivelSeguridad);
  $: unmarkEdited("origin_dept_code", $form.originDeptCode);
  $: unmarkEdited("dest_dept_code", $form.destDeptCode);
  $: unmarkEdited("sender_name", $form.senderName);
  $: unmarkEdited("sender_entity", $form.senderEntity);
  $: unmarkEdited("pages", $form.pages);
  $: unmarkEdited("response_days", $form.responseDays);
  $: unmarkEdited("observations", $form.observations);

  // Cada sondeo renueva la sesión: sin interacción real se para, y
  // al volver se retoma si la ingesta seguía en curso.
  const INACTIVIDAD_MS = 5 * 60 * 1000;
  let sondeoPausado = false;
  const dejarDeVigilarInactividad =
    typeof window === "undefined"
      ? () => {}
      : vigilarInactividad({
          msSinActividad: INACTIVIDAD_MS,
          alInactivo: () => {
            if (pollTimer) {
              detenerPoll();
              sondeoPausado = true;
            }
          },
          alActivo: () => {
            if (!sondeoPausado) return;
            sondeoPausado = false;
            iniciarPoll();
            void consultarEstado();
          },
        });

  onDestroy(() => {
    dejarDeVigilarInactividad();
    detenerPoll();
  });

  function iniciarPoll() {
    detenerPoll();
    pollTimer = setInterval(() => void consultarEstado(), 2000);
  }

  function detenerPoll() {
    if (pollTimer) {
      clearInterval(pollTimer);
      pollTimer = null;
    }
  }

  // Dependencias como opciones para select
  $: dependenciaOptions = [
    { value: "", label: "— seleccionar —" },
    ...data.dependencias.map((d) => ({
      value: String(d.codigo ?? d.id),
      label: `${d.sigla ? d.sigla + " — " : ""}${d.nombre}`,
    })),
  ];

  // Tipos documentales filtrados por tipo de radicado (E/S/I)
  // El backend no filtra por doc_type aquí; mostramos todos los activos
  // OJO con el nombre del campo: los tipos documentales lo traen como `nombre`
  // y las series TRD como `name` (dos routers distintos de archive-service que
  // no comparten convención). Esto leía `t.name` y el desplegable pintaba
  // literalmente «undefined» para cada tipo — en la pantalla más usada del
  // sistema, sin forma de saber qué se estaba eligiendo. Se lee el campo real y
  // sin `?? t.name` de cortesía: un valor por defecto convertiría el próximo
  // cambio de contrato en otro «undefined» silencioso en vez de un fallo.
  $: tiposOptions = [
    { value: "", label: "— sin clasificar —" },
    ...data.tiposDocumentales.map((t) => ({
      value: t.code ?? t.id,
      label: t.nombre,
    })),
  ];

  // Cuando cambia el tipo documental, cargamos la plantilla de metadatos.
  /**
   * @param {string} tipo
   * @returns {Promise<any|null>}
   */
  async function cargarPlantilla(tipo) {
    activeTemplate = null;
    $form.extraMetadata = {};
    if (!tipo) return null;
    loadingTemplate = true;
    try {
      const params = new URLSearchParams();
      params.set("tipo_documental", tipo);
      const res = await fetch(`/api/v1/metadata/templates?${params}`);
      /** @type {any[]} */
      const templates = await res.json();
      if (!res.ok) throw templates;
      /** @type {any} */
      const found = Array.isArray(templates) ? templates.find((t) => t.activo) : null;
      activeTemplate = found ?? null;
      if (activeTemplate?.json_schema?.properties) {
        $form.extraMetadata = Object.fromEntries(
          Object.keys(activeTemplate.json_schema.properties).map((k) => [k, ""]),
        );
      }
      return activeTemplate;
    } catch {
      activeTemplate = null;
      return null;
    } finally {
      loadingTemplate = false;
    }
  }

  function onDocClassChange() {
    for (const key of [...aiMarked].filter((k) => k.startsWith("extra:"))) {
      unmark(key);
    }
    unmark("doc_class");
    void cargarPlantilla($form.docClass);
  }

  async function borrarPreparacion() {
    const ref = stagingRef;
    stagingRef = null;
    fileRef = null;
    ingestState = "";
    ingestError = "";
    extractEnCurso = false;
    extractTerminado = false;
    detenerPoll();
    if (!ref) return;
    try {
      await fetch(`/api/v1/knowledge/ingesta/${encodeURIComponent(ref)}`, { method: "DELETE" });
    } catch {
      // El stub puede quedar; el usuario ya salió de esta preparación.
    }
  }

  function elegirFormulario() {
    void borrarPreparacion();
    entryMode = "form";
    entryFile = null;
    entryFileId = null;
    aiMarked = new Set();
    aiValues = {};
    errors = {};
    currentStep = STEP_TIPO;
  }

  function elegirArchivo() {
    entryMode = "file";
    errors = {};
  }

  /**
   * @param {Event} e
   */
  function onEntryFile(e) {
    const input = /** @type {HTMLInputElement} */ (e.currentTarget);
    const file = input.files?.[0] ?? null;
    input.value = "";
    if (file) void recibirArchivo(file);
  }

  /**
   * @param {DragEvent} e
   */
  function onEntryDrop(e) {
    e.preventDefault();
    dragOver = false;
    const file = e.dataTransfer?.files?.[0];
    if (file) void recibirArchivo(file);
  }

  /**
   * @param {File} file
   */
  async function recibirArchivo(file) {
    if (file.size > TOPE_INGESTA_BYTES) {
      errors = { entry: "El archivo supera el tope de 100 MB." };
      return;
    }
    await borrarPreparacion();
    entryMode = "file";
    entryFile = file;
    entryFileId = null;
    errors = {};
    await iniciarIngesta();
  }

  async function iniciarIngesta() {
    if (!entryFile) return;
    ingestBusy = true;
    ingestState = "received";
    ingestError = "";
    extractTerminado = false;
    extractEnCurso = false;
    try {
      const form = new FormData();
      form.append("file", entryFile);
      const up = await fetch("/api/v1/storage/upload", { method: "POST", body: form });
      const stored = await up.json();
      if (!up.ok) throw stored;
      entryFileId = stored.id;
      const ing = await fetch("/api/v1/knowledge/ingesta", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ file_id: stored.id }),
      });
      const body = await ing.json();
      if (!ing.ok) throw body;
      stagingRef = body.staging_ref;
      fileRef = body.file_ref;
      ingestState = "received";
      sondeoPausado = false;
      iniciarPoll();
      await consultarEstado();
    } catch (err) {
      ingestState = "failed";
      ingestError = mensajeError(err, "No se pudo ingerir el archivo");
    } finally {
      ingestBusy = false;
    }
  }

  async function consultarEstado() {
    if (!fileRef) return;
    try {
      const res = await fetch(`/api/v1/knowledge/ingesta/${encodeURIComponent(fileRef)}`);
      const body = await res.json();
      if (!res.ok) throw body;
      ingestState = body.ingest_state ?? ingestState;
      ingestError = typeof body.error_code === "string" ? body.error_code : ingestError;
      if (ingestState === "indexed") {
        detenerPoll();
        if (!extractTerminado && !extractEnCurso) await extraerYPrefill();
      } else if (ingestState === "failed") {
        detenerPoll();
      }
    } catch (err) {
      ingestState = "failed";
      ingestError = mensajeError(err, "No se pudo consultar el estado");
      detenerPoll();
    }
  }

  async function extraerYPrefill() {
    if (!fileRef || extractEnCurso) return;
    extractEnCurso = true;
    ingestBusy = true;
    ingestError = "";
    try {
      const base = camposBase({
        direccion: DOC_TYPE_OPTIONS.map((o) => ({ value: o.value, label: o.label })),
        tipos: tiposOptions,
        niveles: nivelSeguridadOptions,
        dependencias: dependenciaOptions,
      });
      const valores = await pedirExtracto(fileRef, base);
      const { applied } = aplicarExtracto(valores, base);
      aplicarBase(applied);
      markApplied(applied);
      if (applied.doc_class) {
        const plantilla = await cargarPlantilla(applied.doc_class);
        const extras = camposPlantilla(plantilla?.json_schema?.properties);
        if (extras.length) {
          const extraVals = await pedirExtracto(fileRef, extras);
          const extra = aplicarExtracto(extraVals, extras);
          $form.extraMetadata = { ...$form.extraMetadata, ...extra.applied };
          markApplied(extra.applied, "extra:");
        }
      }
      ingestError = "";
      ponerAnexoIngerido();
      currentStep = STEP_TIPO;
    } catch (err) {
      const codigo = codigoError(err);
      // `app_timeout` es el plazo agotado según el proxy BFF; `proveedor`, como
      // el router traduce el plazo del proveedor cuando responde antes. Ambos
      // significan lo mismo para quien espera.
      ingestError =
        codigo === "app_timeout" || codigo === "proveedor"
          ? "La lectura del documento tardó demasiado. Vuelva a intentarlo o llene el formulario."
          : mensajeError(err, "No se pudieron extraer los datos");
      ponerAnexoIngerido();
      currentStep = STEP_TIPO;
    } finally {
      extractTerminado = true;
      extractEnCurso = false;
      ingestBusy = false;
    }
  }

  /**
   * @param {string} ref
   * @param {object[]} fields
   */
  async function pedirExtracto(ref, fields) {
    if (!fields.length) return {};
    /** @type {any} */
    let ultimo = { error: "connection_error" };
    const limite = Date.now() + EXTRACT_PLAZO_TOTAL_MS;
    for (let intento = 1; intento <= EXTRACT_INTENTOS; intento++) {
      const res = await fetch("/api/v1/knowledge/ingesta/extract", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ external_ref: ref, fields }),
      });
      const body = await res.json().catch(() => ({ error: "connection_error" }));
      if (res.ok) return body.values ?? {};
      ultimo = body;
      // El presupuesto manda sobre el contador de intentos: si el siguiente no
      // cabe, no se empieza. Así un fallo lento no se convierte en tres esperas.
      const espera = EXTRACT_ESPERA_MS * 2 ** (intento - 1);
      if (
        !extractoSeReintenta(res.status, codigoError(body)) ||
        intento === EXTRACT_INTENTOS ||
        Date.now() + espera + EXTRACT_PLAZO_MS > limite
      ) {
        throw body;
      }
      await new Promise((r) => setTimeout(r, espera));
    }
    throw ultimo;
  }

  /** @param {Record<string, string>} applied */
  function aplicarBase(applied) {
    if (applied.direction) $form.docType = /** @type {'E'|'S'|'I'} */ (applied.direction);
    if (applied.doc_class) $form.docClass = applied.doc_class;
    if (applied.nivel_seguridad) $form.nivelSeguridad = applied.nivel_seguridad;
    if (applied.origin_dept_code) $form.originDeptCode = applied.origin_dept_code;
    if (applied.dest_dept_code) $form.destDeptCode = applied.dest_dept_code;
    if (applied.subject) $form.subject = applied.subject;
    if (applied.sender_name) $form.senderName = applied.sender_name;
    if (applied.sender_entity) $form.senderEntity = applied.sender_entity;
    if (applied.pages) $form.pages = applied.pages;
    if (applied.response_days) $form.responseDays = applied.response_days;
    if (applied.observations) $form.observations = applied.observations;
  }

  function ponerAnexoIngerido() {
    if (!entryFile || !entryFileId) return;
    if (anexos.some((a) => a.fileId === entryFileId)) return;
    anexos = [nuevoAnexo(entryFile, entryFileId), ...anexos];
  }

  // Nivel de seguridad — opciones
  const nivelSeguridadOptions = [
    { value: "1", label: "1 — Pública" },
    { value: "2", label: "2 — Reservada" },
    { value: "3", label: "3 — Clasificada" },
  ];

  // ---------------------------------------------------------------------------
  // Paso 2 — Anexos (drag-drop)
  // ---------------------------------------------------------------------------
  /** @type {import('$lib/stores/radicarForm.js').AnexoItem[]} */
  let anexos = [];
  /** Zona de carga del documento del paso 0. */
  let dragOver = false;

  // ---------------------------------------------------------------------------
  // Paso 3 — Clasificación TRD/CCD
  // ---------------------------------------------------------------------------

  // ---------------------------------------------------------------------------
  // Paso 4 — Flujo / Destino
  // ---------------------------------------------------------------------------
  // El workflow-service crea el flujo después de radicar; aquí solo registramos
  // la dependencia destino (dest_dept_code) que ya está en el paso de metadatos.
  // El flujo NO se asigna en la llamada de radicar: lo crea workflow-service al
  // consumir `document.radicado.created` y aplicar `workflow_rules`
  // (`distribution.auto_distribute`). El destino del paso 1 es solo la
  // sugerencia; se captura en el paso 1 y se confirma aquí.

  // Sincroniza el destino de Flujo con el del paso 1 al llegar al paso 4
  $: if (currentStep === STEP_FLUJO) {
    if (!$form.destDeptCodeFlujo && $form.destDeptCode)
      $form.destDeptCodeFlujo = $form.destDeptCode;
  }

  // ---------------------------------------------------------------------------
  // Confirmación atómica
  // ---------------------------------------------------------------------------
  let showConfirmModal = false;
  let submitting = false;
  /** @type {import('$lib/types/api.js').DocumentResponse|null} */
  let createdDocument = null;

  function openConfirmModal() {
    showConfirmModal = true;
  }

  function closeConfirmModal() {
    if (!submitting) showConfirmModal = false;
  }

  async function submitRadicacion() {
    submitting = true;

    const payload = construirPayload($form, { anexos, plantilla: activeTemplate });

    try {
      // La app sanea el cuerpo rico de una Salida/Interno al crear (T-12b).
      const res = await fetch("/api/v1/documents", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      const doc = await res.json();
      if (!res.ok) throw doc;
      createdDocument = doc;
      showConfirmModal = false;
      void borrarPreparacion();
      notify({ type: "success", message: `Radicado creado: ${doc.tracking_number}` });
    } catch (err) {
      // `mensajeError`/`codigoError` y no `err.detail`/`err.error`: el backend
      // envuelve su `{error, detail, status}` dentro del `detail` de FastAPI, de
      // modo que `err.detail` es un OBJETO —el aviso salía como
      // «[object Object]»— y `err.error` no existe, así que el error nunca se
      // mapeaba al campo que lo causó.
      const detail = mensajeError(err, "Error al crear el radicado");
      notify({ type: "error", message: detail });
      const codigo = codigoError(err);
      if (codigo === "metadata_validation_failed") {
        // AREA-12-05: el backend nombra la propiedad (`field`, `a.b`): se marca
        // ese control. Sin ruta, o con una propiedad que no está en pantalla,
        // el mensaje queda en el aviso general.
        const ubicado = ubicarErrorDeCampo(
          campoError(err),
          detail,
          Object.entries(activeTemplate?.json_schema?.properties ?? {})
            .filter(([, propSchema]) => resolveSchemaControl(propSchema) !== null)
            .map(([k]) => k),
        );
        errors = ubicado
          ? {
              ...errors,
              [`meta_${ubicado.key}`]: ubicado.error,
              metaSub: {
                .../** @type {Record<string, any>} */ (errors).metaSub,
                [ubicado.key]: ubicado.subErrors,
              },
            }
          : { ...errors, extraMetadata: detail };
      } else if (codigo === "invalid_dependencia") {
        errors = { ...errors, destDeptCode: detail };
      }
    } finally {
      submitting = false;
    }
  }

  // ---------------------------------------------------------------------------
  // Validación por paso
  // ---------------------------------------------------------------------------
  function validateStep(step) {
    errors = {};
    switch (step) {
      case STEP_DOCUMENTO:
        if (entryMode === "form") return true;
        if (entryMode === "file" && ingestState === "indexed") return true;
        if (!entryMode) {
          errors.entry = "Elija subir un documento o llenar el formulario.";
          return false;
        }
        errors.entry = "Espere a que termine la lectura del documento, o llene el formulario.";
        return false;
      case STEP_TIPO:
        if (!$form.docType) {
          errors.docType = "Seleccione el tipo de radicado";
          return false;
        }
        break;
      case STEP_METADATOS:
        if (!$form.subject.trim()) {
          errors.subject = "El asunto es obligatorio";
          return false;
        }
        if ($form.docType === "E" && !$form.senderName.trim()) {
          errors.senderName = "El nombre del remitente es obligatorio para Entradas";
          return false;
        }
        break;
      case STEP_ANEXOS: {
        const pending = anexos.filter((a) => !a.uploaded && !a.error);
        if (pending.length > 0) {
          errors.anexos = `Hay ${pending.length} archivo(s) sin subir. Use «Subir archivos» antes de continuar.`;
          return false;
        }
        const failed = anexos.filter((a) => a.error);
        if (failed.length > 0) {
          errors.anexos = `Hay ${failed.length} archivo(s) con error. Elimínalos o reinténtalos.`;
          return false;
        }
        break;
      }
      case STEP_TRD:
        break;
      case STEP_FLUJO:
        break;
    }
    return true;
  }

  function goNext() {
    if (!validateStep(currentStep)) return;
    if (currentStep < STEP_LABELS.length - 1) currentStep++;
  }

  function goBack() {
    if (currentStep > 0) currentStep--;
  }

  // Resetear el formulario para una nueva radicación
  function resetForm() {
    void borrarPreparacion();
    entryMode = "";
    entryFile = null;
    entryFileId = null;
    aiMarked = new Set();
    aiValues = {};
    form.reiniciar();
    activeTemplate = null;
    anexos = [];
    errors = {};
    createdDocument = null;
    currentStep = 0;
  }

  // Anuncio de accesibilidad al cambiar de paso
  let stepAnnounce = "";
  $: stepAnnounce = `Paso ${currentStep + 1} de ${STEP_LABELS.length}: ${STEP_LABELS[currentStep]}`;

  // Permiso de radicación
  // D-07: RADICAR_* → PERM_RADI_* (nombres reales del catálogo RBAC, migración 004)
  //
  // Referencia $permissions directamente (no el `can()` del store, que usa
  // `get()` internamente y no dispararía esta declaración `$:` si la sesión
  // cambia sin desmontar el componente — mismo patrón que
  // expedientes/[id]/+page.svelte, A6 revisión UX).
  $: canRadicar =
    $permissions.includes("PERM_RADI_ENTRADA") ||
    $permissions.includes("PERM_RADI_SALIDA") ||
    $permissions.includes("PERM_RADI_INTERNO");
</script>

<svelte:head>
  <title>Radicar documento — Docuboto</title>
</svelte:head>

<!-- Región ARIA para anuncios de cambio de paso -->
<div class="sr-only" role="status" aria-live="polite" aria-atomic="true">
  {stepAnnounce}
</div>

<div class="radicar-page">
  {#if !canRadicar}
    <!-- Acceso denegado en cliente (el backend re-valida) -->
    <div class="radicar-page__denied">
      <i class="fas fa-lock" aria-hidden="true"></i>
      <p>Usted no tiene permiso para radicar documentos.</p>
    </div>
  {:else if createdDocument}
    <ExitoRadicado documento={createdDocument} on:otro={resetForm} />
  {:else}
    <!-- -------------------------------------------------------------------- -->
    <!-- Stepper principal                                                       -->
    <!-- -------------------------------------------------------------------- -->
    <div class="radicar-header">
      <h1 class="radicar-header__title">
        <i class="fas fa-file-alt" aria-hidden="true"></i>
        Radicar documento
      </h1>
    </div>

    <div class="radicar-stepper-wrap">
      <Stepper steps={STEP_LABELS} bind:current={currentStep} canGoBack={true} />
    </div>

    <div class="radicar-content">
      <!-- ================================================================ -->
      <!-- PASO 0 — Documento                                               -->
      <!-- ================================================================ -->
      {#if currentStep === STEP_DOCUMENTO}
        <section class="radicar-step" aria-labelledby="step0-title">
          <h2 id="step0-title" class="radicar-step__title">
            ¿Empieza con un documento o el formulario?
          </h2>
          <p class="radicar-step__subtitle">
            Suba el archivo para que se lean sus datos, o llene el formulario a mano.
          </p>

          <div class="entry-grid">
            <button
              type="button"
              class="entry-card"
              class:entry-card--selected={entryMode === "file"}
              on:click={elegirArchivo}
            >
              <i class="fas fa-file-upload entry-card__icon" aria-hidden="true"></i>
              <span class="entry-card__label">Subir documento</span>
              <span class="entry-card__desc">Se lee el archivo y se proponen los campos</span>
            </button>
            <button
              type="button"
              class="entry-card"
              class:entry-card--selected={entryMode === "form"}
              on:click={elegirFormulario}
            >
              <i class="fas fa-keyboard entry-card__icon" aria-hidden="true"></i>
              <span class="entry-card__label">Llenar el formulario</span>
              <span class="entry-card__desc">Siga los pasos sin leer un documento</span>
            </button>
          </div>

          {#if entryMode === "file"}
            <div
              class="drop-zone"
              class:drop-zone--over={dragOver}
              role="region"
              aria-label="Zona de carga del documento"
              on:dragover|preventDefault={() => (dragOver = true)}
              on:dragleave={() => (dragOver = false)}
              on:drop={onEntryDrop}
            >
              <i class="fas fa-cloud-upload-alt drop-zone__icon" aria-hidden="true"></i>
              <p class="drop-zone__text">Arrastre el archivo aquí o</p>
              <label class="drop-zone__label">
                <span class="button is-small">Seleccionar archivo</span>
                <input
                  type="file"
                  class="sr-only"
                  aria-label="Seleccionar archivo para radicar"
                  on:change={onEntryFile}
                />
              </label>
            </div>

            {#if entryFile}
              <p class="entry-file" data-testid="entry-file">
                <i class="fas fa-file-alt" aria-hidden="true"></i>
                {entryFile.name}
                <span class="entry-file__size">{formatSize(entryFile.size)}</span>
              </p>
            {/if}

            {#if ingestState}
              <p
                class="entry-status"
                class:entry-status--failed={ingestState === "failed"}
                data-testid="ingest-state"
                aria-live="polite"
              >
                {ETIQUETA_ESTADO[ingestState] ?? ingestState}
                {#if ingestError}
                  <span class="entry-status__code">{ingestError}</span>
                {/if}
              </p>
            {/if}

            {#if ingestBusy}
              <Loader size="sm" />
            {/if}

            {#if ingestState === "failed"}
              <div class="entry-failed">
                <Button
                  variant="secondary"
                  on:click={() => void iniciarIngesta()}
                  disabled={!entryFile}
                >
                  Reintentar
                </Button>
                <Button variant="primary" on:click={elegirFormulario}>Llenar el formulario</Button>
              </div>
            {/if}

            {#if ingestState === "indexed" && ingestError}
              <div class="entry-failed">
                <Button
                  variant="secondary"
                  on:click={() => void extraerYPrefill()}
                  disabled={ingestBusy}
                  loading={ingestBusy}
                >
                  Volver a extraer
                </Button>
                <Button variant="primary" on:click={() => (currentStep = STEP_TIPO)}>
                  Continuar el formulario
                </Button>
              </div>
            {/if}
          {/if}

          {#if errors.entry}
            <p class="radicar-step__error" role="alert">{errors.entry}</p>
          {/if}
        </section>

        <!-- ================================================================ -->
        <!-- PASO 1 — Tipo de radicado                                        -->
        <!-- ================================================================ -->
      {:else if currentStep === STEP_TIPO}
        <section class="radicar-step" aria-labelledby="step1-tipo-title">
          {#if ingestError && fileRef}
            <div class="extract-retry" data-testid="extract-error" role="alert">
              <p>{ingestError}</p>
              <Button
                variant="secondary"
                size="sm"
                on:click={() => void extraerYPrefill()}
                disabled={ingestBusy}
                loading={ingestBusy}
              >
                Volver a extraer
              </Button>
            </div>
          {/if}
          <TipoRadicadoBloque
            {form}
            error={errors.docType ?? ""}
            marcados={aiMarked}
            desmarcar={unmark}
          />
        </section>

        <!-- ================================================================ -->
        <!-- PASO 1 — Metadatos                                               -->
        <!-- ================================================================ -->
      {:else if currentStep === STEP_METADATOS}
        <section class="radicar-step" aria-labelledby="step1-title">
          <h2 id="step1-title" class="radicar-step__title">
            Datos del documento
            <span class="radicar-step__badge radicar-step__badge--{$form.docType.toLowerCase()}">
              {$form.docType === "E" ? "Entrada" : $form.docType === "S" ? "Salida" : "Interno"}
            </span>
          </h2>

          <div class="radicar-step__grid">
            <DocumentoBloque
              {form}
              errores={errors}
              marcados={aiMarked}
              desmarcar={unmark}
              {tiposOptions}
              {nivelSeguridadOptions}
              cargandoPlantilla={loadingTemplate}
              alCambiarTipo={onDocClassChange}
            >
              <RemitenteBloque {form} errores={errors} marcados={aiMarked} desmarcar={unmark} />
              <DestinoBloque
                {form}
                errores={errors}
                marcados={aiMarked}
                desmarcar={unmark}
                {dependenciaOptions}
              />
            </DocumentoBloque>
            <MetadatosBloque
              {form}
              plantilla={activeTemplate}
              errores={errors}
              marcados={aiMarked}
              desmarcar={unmark}
            />
          </div>
        </section>

        <!-- ================================================================ -->
        <!-- PASO 2 — Anexos                                                  -->
        <!-- ================================================================ -->
      {:else if currentStep === STEP_ANEXOS}
        <section class="radicar-step" aria-labelledby="step2-title">
          <h2 id="step2-title" class="radicar-step__title">Anexos</h2>
          <p class="radicar-step__subtitle">
            Arrastre los archivos aquí o haga clic para seleccionarlos. El sistema guarda la huella
            de cada archivo para comprobar que no cambie.
          </p>

          <CargaAnexos bind:anexos error={errors.anexos ?? ""} />
        </section>

        <!-- ================================================================ -->
        <!-- PASO 3 — Clasificación TRD/CCD                                  -->
        <!-- ================================================================ -->
      {:else if currentStep === STEP_TRD}
        <section class="radicar-step" aria-labelledby="step3-title">
          <h2 id="step3-title" class="radicar-step__title">Clasificación TRD/CCD</h2>
          <p class="radicar-step__subtitle">
            Asocia el documento a una serie de la Tabla de Retención Documental (opcional).
          </p>

          <ClasificacionTrd {form} trdSeries={data.trdSeries} />
        </section>

        <!-- ================================================================ -->
        <!-- PASO 4 — Flujo / Destino                                         -->
        <!-- ================================================================ -->
      {:else if currentStep === STEP_FLUJO}
        <section class="radicar-step" aria-labelledby="step4-title">
          <h2 id="step4-title" class="radicar-step__title">Flujo y destino</h2>
          <p class="radicar-step__subtitle">
            Confirme la dependencia destinataria. El flujo de distribución se asigna tras radicar
            desde la bandeja.
          </p>

          <div class="radicar-step__field">
            <FormField
              id="dest_dept_code_flujo"
              label="Dependencia destinataria"
              type="select"
              bind:value={$form.destDeptCodeFlujo}
              options={dependenciaOptions}
              hint="Puede cambiarla si es distinta de la indicada en el paso de metadatos."
              error={errors.destDeptCode ?? ""}
            />
          </div>

          <ResumenRadicado {form} {anexos} trdSeries={data.trdSeries} />

          <p class="radicar-step__note">
            <i class="fas fa-info-circle" aria-hidden="true"></i>
            Al confirmar, el sistema asignará un número de radicado único e inmutable.
          </p>
        </section>
      {/if}

      <!-- ---------------------------------------------------------------- -->
      <!-- Navegación del stepper                                             -->
      <!-- ---------------------------------------------------------------- -->
      <div class="radicar-nav">
        <Button variant="secondary" disabled={currentStep === STEP_DOCUMENTO} on:click={goBack}>
          <i class="fas fa-arrow-left" aria-hidden="true"></i>
          Anterior
        </Button>

        {#if currentStep === STEP_DOCUMENTO}
          {#if ingestState === "indexed"}
            <Button variant="primary" on:click={goNext}>
              Siguiente
              <i class="fas fa-arrow-right" aria-hidden="true"></i>
            </Button>
          {/if}
        {:else if currentStep < STEP_LABELS.length - 1}
          <Button variant="primary" on:click={goNext}>
            Siguiente
            <i class="fas fa-arrow-right" aria-hidden="true"></i>
          </Button>
        {:else}
          <!-- Último paso: botón de confirmación -->
          <Button variant="primary" on:click={openConfirmModal} disabled={submitting}>
            <i class="fas fa-check" aria-hidden="true"></i>
            Radicar
          </Button>
        {/if}
      </div>
    </div>
  {/if}
</div>

<!-- ======================================================================== -->
<!-- Modal de confirmación atómica                                              -->
<!-- ======================================================================== -->
<ConfirmarRadicado
  open={showConfirmModal}
  {form}
  {anexos}
  enviando={submitting}
  on:cerrar={closeConfirmModal}
  on:confirmar={submitRadicacion}
/>

<style lang="scss">
  .radicar-page {
    max-width: 860px;
    margin: 0 auto;
    padding: var(--op-space-5);

    &__denied {
      text-align: center;
      padding: var(--op-space-8);
      color: var(--op-text-secondary);

      i {
        font-size: 2rem;
        color: var(--op-error);
        margin-bottom: var(--op-space-3);
        display: block;
      }
    }
  }

  .radicar-header {
    margin-bottom: var(--op-space-5);

    &__title {
      font-weight: var(--op-weight-bold);
      color: var(--op-text);
      display: flex;
      align-items: center;
      gap: var(--op-space-2);

      i {
        color: var(--op-primary);
      }
    }
  }

  .radicar-stepper-wrap {
    background: var(--op-surface);
    border: 1px solid var(--op-border);
    border-radius: var(--op-radius-lg);
    padding: var(--op-space-4) var(--op-space-5);
    margin-bottom: var(--op-space-5);
  }

  .radicar-content {
    background: var(--op-surface);
    border: 1px solid var(--op-border);
    border-radius: var(--op-radius-lg);
    padding: var(--op-space-6);
    box-shadow: var(--op-shadow-sm);
  }

  .entry-grid {
    display: grid;
    grid-template-columns: repeat(2, minmax(0, 1fr));
    gap: var(--op-space-3);
    margin-bottom: var(--op-space-5);
  }

  .entry-card {
    display: flex;
    flex-direction: column;
    align-items: center;
    gap: var(--op-space-2);
    padding: var(--op-space-5) var(--op-space-3);
    border: 2px solid var(--op-border);
    border-radius: var(--op-radius-lg);
    background: var(--op-surface);
    cursor: pointer;
    font: inherit;
    color: inherit;
    transition:
      border-color var(--op-transition),
      box-shadow var(--op-transition),
      background var(--op-transition);

    &:hover,
    &:focus-visible {
      border-color: var(--db-brand);
      background: var(--db-brand-light);
      outline: none;
    }

    &--selected {
      border-color: var(--db-brand);
      background: var(--db-brand-light);
      box-shadow: 0 0 0 3px var(--op-focus-ring);
    }

    &__icon {
      font-size: 1.75rem;
      color: var(--db-brand);
    }

    &__label {
      font-weight: var(--op-weight-bold);
    }

    &__desc {
      font-size: var(--op-font-xs);
      color: var(--op-text-secondary);
      text-align: center;
    }
  }

  .entry-file {
    display: flex;
    align-items: center;
    gap: var(--op-space-2);
    margin: 0 0 var(--op-space-3);
    font-size: var(--op-font-sm);

    &__size {
      color: var(--op-text-secondary);
    }
  }

  .entry-status {
    font-size: var(--op-font-sm);
    font-weight: var(--op-weight-medium);
    color: var(--db-brand-dark);
    margin: 0 0 var(--op-space-3);

    &--failed {
      color: var(--op-error-fg);
    }

    &__code {
      display: block;
      font-weight: var(--op-weight-regular);
      margin-top: var(--op-space-1);
    }
  }

  .entry-failed {
    display: flex;
    flex-wrap: wrap;
    gap: var(--op-space-2);
    margin-bottom: var(--op-space-3);
  }

  .extract-retry {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: var(--op-space-2);
    margin: 0 0 var(--op-space-3);
    padding: var(--op-space-3);
    border: 1px solid var(--op-border);
    border-radius: var(--op-radius);
    background: var(--op-surface);

    p {
      margin: 0;
      flex: 1 1 16rem;
      font-size: var(--op-font-sm);
      color: var(--op-text);
    }
  }

  .radicar-step {
    &__subtitle {
      color: var(--op-text-secondary);
      font-size: var(--op-font-sm);
      margin-bottom: var(--op-space-4);
    }

    &__badge {
      font-size: var(--op-font-xs);
      font-weight: var(--op-weight-medium);
      padding: 2px var(--op-space-2);
      border-radius: var(--op-radius-full);
      background: var(--op-primary-light);
      color: var(--op-primary-dark);

      &--e {
        background: var(--op-info-bg);
        color: var(--op-info-fg);
      }
      &--s {
        background: var(--op-warning-bg);
        color: var(--op-warning-fg);
      }
      &--i {
        background: var(--op-bg);
        color: var(--op-text-secondary);
        border: 1px solid var(--op-border);
      }
    }

    &__note {
      font-size: var(--op-font-xs);
      color: var(--op-text-secondary);
      margin-top: var(--op-space-4);
      padding: var(--op-space-3);
      background: var(--op-bg);
      border-radius: var(--op-radius);
      border-left: 3px solid var(--op-primary);

      i {
        color: var(--op-primary);
        margin-right: var(--op-space-1);
      }
    }
  }

  // Lo que comparten la página y sus bloques (`features/radicar/`): los campos
  // de esos bloques son hijos de la rejilla de la página, y el alcance de Svelte
  // no llega a otro componente. Queda limitado a `.radicar-page`.
  .radicar-page :global {
    .radicar-step {
      &__title {
        font-size: var(--op-font-lg);
        font-weight: var(--op-weight-bold);
        color: var(--op-text);
        margin-bottom: var(--op-space-4);
        display: flex;
        align-items: center;
        gap: var(--op-space-2);
      }

      &__grid {
        display: grid;
        grid-template-columns: 1fr 1fr;
        gap: var(--op-space-4);

        @media (max-width: 640px) {
          grid-template-columns: 1fr;
        }
      }

      &__field {
        &--full {
          grid-column: 1 / -1;
        }
      }

      &__section-label {
        font-size: var(--op-font-sm);
        font-weight: var(--op-weight-medium);
        color: var(--op-text);
        margin-bottom: var(--op-space-2);

        i {
          color: var(--op-primary);
          margin-right: var(--op-space-1);
        }
      }

      &__error {
        color: var(--op-error);
        font-size: var(--op-font-sm);
        margin-top: var(--op-space-2);
      }

      &__meta-warning {
        margin: var(--op-space-2) 0 0;
        font-size: var(--op-font-xs);
        color: var(--op-warning-fg);
      }

      &__empty {
        color: var(--op-text-secondary);
        font-size: var(--op-font-sm);
        padding: var(--op-space-4);
        text-align: center;
        background: var(--op-bg);
        border-radius: var(--op-radius);
        border: 1px dashed var(--op-border);

        i {
          margin-right: var(--op-space-1);
          color: var(--op-info);
        }
      }
    }

    .drop-zone {
      border: 2px dashed var(--op-border);
      border-radius: var(--op-radius-lg);
      padding: var(--op-space-6);
      text-align: center;
      background: var(--op-bg);
      transition:
        border-color var(--op-transition),
        background var(--op-transition);
      margin-bottom: var(--op-space-4);

      &--over {
        border-color: var(--op-primary);
        background: var(--op-primary-light);

        // Contraste AA (revisión UX lote 2): `--op-text-secondary` sobre el
        // fondo `--op-primary-light` de `.drop-zone--over` mide ~4.0:1, bajo
        // AA. `--op-text` sí cumple sobre ese mismo fondo.
        .drop-zone__text {
          color: var(--op-text);
        }
      }

      &__icon {
        font-size: 2rem;
        color: var(--op-text-secondary);
        display: block;
        margin-bottom: var(--op-space-2);
      }

      &__text {
        font-size: var(--op-font-sm);
        color: var(--op-text-secondary);
        margin-bottom: var(--op-space-2);
      }

      &__label {
        cursor: pointer;

        .button {
          background: var(--op-primary);
          color: var(--op-surface);
          border: none;

          &:hover {
            background: var(--op-primary-dark);
          }
        }
      }
    }
  }

  // ---------------------------------------------------------------------------
  // Paso 0 — Selector de tipo
  // ---------------------------------------------------------------------------
  // ---------------------------------------------------------------------------
  // Paso 2 — Zona de drop
  // ---------------------------------------------------------------------------

  // ---------------------------------------------------------------------------
  // Paso 3 — TRD
  // ---------------------------------------------------------------------------
  // ---------------------------------------------------------------------------
  // Navegación del stepper
  // ---------------------------------------------------------------------------
  .radicar-nav {
    display: flex;
    justify-content: space-between;
    align-items: center;
    margin-top: var(--op-space-6);
    padding-top: var(--op-space-4);
    border-top: 1px solid var(--op-border);
  }

  // ---------------------------------------------------------------------------
  // Modal de confirmación
  // ---------------------------------------------------------------------------
  // ---------------------------------------------------------------------------
  // Utilitarios
  // ---------------------------------------------------------------------------
  .sr-only {
    position: absolute;
    width: 1px;
    height: 1px;
    padding: 0;
    margin: -1px;
    overflow: hidden;
    clip: rect(0, 0, 0, 0);
    white-space: nowrap;
    border: 0;
  }
</style>
