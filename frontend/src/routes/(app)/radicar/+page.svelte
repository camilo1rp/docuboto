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
  import { onDestroy, onMount } from "svelte";
  import { vigilarInactividad } from "$lib/utils/inactividad.js";
  import { permissions } from "$lib/stores/auth.js";
  import {
    DOC_TYPE_OPTIONS,
    construirPayload,
    crearFormularioRadicar,
    nuevoAnexo,
    textoPlano,
  } from "$lib/stores/radicarForm.js";
  import { crearAutoguardado } from "$lib/stores/radicarAutoguardado.js";
  import { notify } from "$lib/stores/notifications.js";
  import {
    NOMBRES_DE_PASO,
    PASO,
    comienzo,
    empiezaPorDocumento,
    erroresDePaso,
    erroresDeVentanilla,
  } from "$lib/utils/radicarReglas.js";
  import { campoError, codigoError, mensajeError } from "$lib/utils/apiError.js";
  import Stepper from "$lib/components/ui/Stepper.svelte";
  import FormField from "$lib/components/ui/FormField.svelte";
  import Button from "$lib/components/ui/Button.svelte";
  import { resolveSchemaControl, ubicarErrorDeCampo } from "$lib/utils/schemaField.js";
  import CargaAnexos from "$lib/components/features/radicar/CargaAnexos.svelte";
  import ClasificacionTrd from "$lib/components/features/radicar/ClasificacionTrd.svelte";
  import ConfirmarRadicado from "$lib/components/features/radicar/ConfirmarRadicado.svelte";
  import DestinoBloque from "$lib/components/features/radicar/DestinoBloque.svelte";
  import DocumentoBloque from "$lib/components/features/radicar/DocumentoBloque.svelte";
  import ExitoRadicado from "$lib/components/features/radicar/ExitoRadicado.svelte";
  import LecturaDocumento from "$lib/components/features/radicar/LecturaDocumento.svelte";
  import MetadatosBloque from "$lib/components/features/radicar/MetadatosBloque.svelte";
  import RecuperarBorrador from "$lib/components/features/radicar/RecuperarBorrador.svelte";
  import RemitenteBloque from "$lib/components/features/radicar/RemitenteBloque.svelte";
  import ResumenRadicado from "$lib/components/features/radicar/ResumenRadicado.svelte";
  import TipoRadicadoBloque from "$lib/components/features/radicar/TipoRadicadoBloque.svelte";
  import VentanillaRadicar from "$lib/components/features/radicar/VentanillaRadicar.svelte";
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
  // Sin proveedor de inteligencia no hay paso «Documento», y quien radica entradas
  // abre directamente en la pantalla de ventanilla (`$lib/utils/radicarReglas.js`).
  const inteligencia = empiezaPorDocumento(data.user);
  const inicio = comienzo(data.user);
  const primerPaso = inteligencia ? PASO.DOCUMENTO : PASO.TIPO;
  const nombresDePaso = NOMBRES_DE_PASO.slice(primerPaso);
  let currentStep = inicio.paso;

  // ---------------------------------------------------------------------------
  // Formulario
  // ---------------------------------------------------------------------------
  // Los campos del formulario viven en un store propio de esta página, que
  // comparten los bloques (`$lib/components/features/radicar/`).
  const form = crearFormularioRadicar({ docType: inicio.docType });

  /** Una entrada se radica en una sola pantalla; salidas e internas, por pasos. */
  $: ventanilla = $form.docType === "E" && currentStep > PASO.TIPO;

  // Al pasar a Entrada, el cuerpo del editor se queda en texto plano.
  $: if ($form.docType === "E" && $form.observations.startsWith("<")) {
    $form.observations = textoPlano($form.observations);
  }

  /** @type {any} plantilla activa del tipo documental (null = sin plantilla) */
  let activeTemplate = null;
  /** @type {boolean} */
  let loadingTemplate = false;
  /** El tipo elegido no tiene plantilla: el servidor no lo deja radicar. */
  let sinPlantilla = false;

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
    sinPlantilla = false;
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
      sinPlantilla = !found;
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
    currentStep = PASO.TIPO;
  }

  function elegirArchivo() {
    entryMode = "file";
    errors = {};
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
      currentStep = PASO.TIPO;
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
      currentStep = PASO.TIPO;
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
  $: if (currentStep === PASO.FLUJO) {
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
      guardado?.borrar();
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
      } else if (codigo === "metadatos_no_declarados") {
        sinPlantilla = true;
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
    errors = erroresDePaso(step, {
      form: $form,
      anexos,
      plantilla: activeTemplate,
      modoEntrada: entryMode,
      lectura: ingestState,
    });
    return Object.keys(errors).length === 0;
  }

  /** Ventanilla: dice todo lo que falta de una vez, y si no falta nada, radica. */
  function radicarEntrada() {
    if (submitting) return;
    errors = erroresDeVentanilla({ form: $form, anexos, plantilla: activeTemplate });
    if (Object.keys(errors).length === 0) void submitRadicacion();
  }

  function goNext() {
    if (!validateStep(currentStep)) return;
    if (currentStep < PASO.FLUJO) currentStep++;
  }

  function goBack() {
    if (currentStep > primerPaso) currentStep--;
  }

  // «Radicar otro» conserva el tipo y el destino, y vuelve a los datos (UI-27).
  function resetForm() {
    void borrarPreparacion();
    entryMode = "form";
    entryFile = null;
    entryFileId = null;
    aiMarked = new Set();
    aiValues = {};
    form.reiniciar({ docType: $form.docType, destDeptCode: $form.destDeptCode });
    activeTemplate = null;
    sinPlantilla = false;
    anexos = [];
    errors = {};
    faltantes = [];
    createdDocument = null;
    currentStep = PASO.DATOS;
  }

  // ---------------------------------------------------------------------------
  // Autoguardado en este navegador (UI-28)
  // ---------------------------------------------------------------------------
  /** @type {ReturnType<typeof crearAutoguardado>|null} */
  let guardado = null;
  /** @type {import('$lib/stores/radicarAutoguardado.js').Borrador|null} */
  let recuperable = null;
  /** Archivos que hay que volver a adjuntar tras recuperar. @type {string[]} */
  let faltantes = [];

  onMount(() => {
    guardado = crearAutoguardado({
      usuario: data.user?.user_id ?? data.user?.sub ?? "",
      entidad: data.user?.tenant_slug ?? "",
    });
    recuperable = guardado.leer();
    return () => guardado?.guardarYa();
  });

  $: if (guardado && !createdDocument) {
    guardado.programar({ form: $form, anexos: anexos.map((a) => a.name) });
  }

  async function recuperar() {
    if (!recuperable) return;
    const { form: escrito, anexos: nombres } = recuperable;
    const metadatos = { ...escrito.extraMetadata };
    recuperable = null;
    faltantes = nombres;
    entryMode = "form";
    errors = {};
    form.set(escrito);
    currentStep = escrito.docType ? PASO.DATOS : PASO.TIPO;
    // Cargar la plantilla vacía sus campos: se reponen después.
    await cargarPlantilla(escrito.docClass);
    $form.extraMetadata = { ...$form.extraMetadata, ...metadatos };
  }

  function descartar() {
    recuperable = null;
    guardado?.borrar();
  }

  // Anuncio de accesibilidad al cambiar de paso
  let stepAnnounce = "";
  $: stepAnnounce = ventanilla
    ? ""
    : `Paso ${currentStep - primerPaso + 1} de ${nombresDePaso.length}: ${NOMBRES_DE_PASO[currentStep]}`;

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

<div class="radicar-page" class:radicar-page--ventanilla={ventanilla && !createdDocument}>
  {#if !canRadicar}
    <!-- Acceso denegado en cliente (el backend re-valida) -->
    <div class="radicar-page__denied">
      <i class="fas fa-lock" aria-hidden="true"></i>
      <p>Usted no tiene permiso para radicar documentos.</p>
    </div>
  {:else if createdDocument}
    <ExitoRadicado documento={createdDocument} on:otro={resetForm} />
  {:else}
    <div class="radicar-header">
      <h1 class="radicar-header__title">
        <i class="fas fa-file-alt" aria-hidden="true"></i>
        {ventanilla ? "Radicar entrada" : "Radicar documento"}
      </h1>
      {#if ventanilla}
        <Button size="sm" variant="ghost" on:click={() => (currentStep = PASO.TIPO)}>
          Radicar una salida o un interno
        </Button>
      {/if}
    </div>

    <RecuperarBorrador
      borrador={recuperable}
      {faltantes}
      on:recuperar={recuperar}
      on:descartar={descartar}
      on:entendido={() => (faltantes = [])}
    />

    {#if !ventanilla}
      <div class="radicar-stepper-wrap">
        <Stepper
          steps={nombresDePaso}
          current={currentStep - primerPaso}
          canGoBack={true}
          on:stepChange={(e) => (currentStep = e.detail.step + primerPaso)}
        />
      </div>
    {/if}

    <div class="radicar-content">
      {#if ventanilla}
        <VentanillaRadicar
          {form}
          bind:anexos
          errores={errors}
          marcados={aiMarked}
          desmarcar={unmark}
          {tiposOptions}
          {nivelSeguridadOptions}
          {dependenciaOptions}
          plantilla={activeTemplate}
          {sinPlantilla}
          cargandoPlantilla={loadingTemplate}
          alCambiarTipo={onDocClassChange}
          enviando={submitting}
          on:radicar={radicarEntrada}
        />
      {/if}
      <!-- ================================================================ -->
      <!-- PASO 0 — Documento                                               -->
      <!-- ================================================================ -->
      {#if !ventanilla && currentStep === PASO.DOCUMENTO}
        <section class="radicar-step" aria-labelledby="step0-title">
          <h2 id="step0-title" class="radicar-step__title">
            ¿Empieza con un documento o el formulario?
          </h2>
          <p class="radicar-step__subtitle">
            Suba el archivo para que se lean sus datos, o llene el formulario a mano.
          </p>

          <LecturaDocumento
            modo={entryMode}
            archivo={entryFile}
            estado={ingestState}
            aviso={ingestError}
            ocupado={ingestBusy}
            error={errors.entry ?? ""}
            on:archivo={elegirArchivo}
            on:formulario={elegirFormulario}
            on:recibir={(e) => void recibirArchivo(e.detail)}
            on:reintentar={() => void iniciarIngesta()}
            on:extraer={() => void extraerYPrefill()}
            on:continuar={() => (currentStep = PASO.TIPO)}
          />
        </section>

        <!-- ================================================================ -->
        <!-- PASO 1 — Tipo de radicado                                        -->
        <!-- ================================================================ -->
      {:else if currentStep === PASO.TIPO}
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
      {:else if !ventanilla && currentStep === PASO.DATOS}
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
              {sinPlantilla}
              errores={errors}
              marcados={aiMarked}
              desmarcar={unmark}
            />
          </div>
        </section>

        <!-- ================================================================ -->
        <!-- PASO 2 — Anexos                                                  -->
        <!-- ================================================================ -->
      {:else if currentStep === PASO.ANEXOS}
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
      {:else if currentStep === PASO.TRD}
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
      {:else if currentStep === PASO.FLUJO}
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

          <ResumenRadicado {form} {anexos} {tiposOptions} trdSeries={data.trdSeries} />

          <p class="radicar-step__note">
            <i class="fas fa-info-circle" aria-hidden="true"></i>
            Al confirmar, el sistema asignará un número de radicado único e inmutable.
          </p>
        </section>
      {/if}

      <!-- ---------------------------------------------------------------- -->
      <!-- Navegación del stepper                                             -->
      <!-- ---------------------------------------------------------------- -->
      {#if !ventanilla}
        <div class="radicar-nav">
          <Button variant="secondary" disabled={currentStep === primerPaso} on:click={goBack}>
            <i class="fas fa-arrow-left" aria-hidden="true"></i>
            Anterior
          </Button>

          {#if currentStep === PASO.DOCUMENTO}
            {#if ingestState === "indexed"}
              <Button variant="primary" on:click={goNext}>
                Siguiente
                <i class="fas fa-arrow-right" aria-hidden="true"></i>
              </Button>
            {/if}
          {:else if currentStep < PASO.FLUJO}
            <Button variant="primary" on:click={goNext}>
              Siguiente
              <i class="fas fa-arrow-right" aria-hidden="true"></i>
            </Button>
          {:else}
            <!-- Último paso: botón de confirmación -->
            <Button
              variant="primary"
              on:click={openConfirmModal}
              disabled={submitting || sinPlantilla}
            >
              <i class="fas fa-check" aria-hidden="true"></i>
              Radicar
            </Button>
          {/if}
        </div>
      {/if}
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

    &--ventanilla {
      max-width: none;
      padding: var(--op-space-3) var(--op-space-4);

      .radicar-header {
        margin-bottom: var(--op-space-2);
      }

      .radicar-content {
        padding: var(--op-space-4);
      }
    }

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
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    justify-content: space-between;
    gap: var(--op-space-2);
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

        // El control enfocado es el `input` invisible: se marca su botón.
        &:focus-within .button {
          outline: 2px solid var(--op-primary);
          outline-offset: 2px;
        }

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
