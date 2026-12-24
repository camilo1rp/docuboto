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
  Responder una Entrada con un radicado de Salida vinculado.
-->
<script>
  import { createEventDispatcher } from "svelte";
  import { notifyError, notifySuccess } from "$lib/stores/notifications.js";
  import { mensajeError } from "$lib/utils/apiError.js";
  import Button from "$lib/components/ui/Button.svelte";
  import FormField from "$lib/components/ui/FormField.svelte";
  import Modal from "$lib/components/ui/Modal.svelte";

  export let open = false;
  /** @type {import('$lib/types/api.js').DocumentResponse|null} */
  export let radicado = null;
  /** @type {{ value: string, label: string }[]} */
  export let dependencias = [];
  /** Hay un acto en curso: bloquea también los botones del cajón. */
  export let ocupado = false;
  /** Refresca la bandeja y cierra el detalle. @type {() => Promise<void>} */
  export let alTerminar = async () => {};

  const dispatch = createEventDispatcher();
  const cerrar = () => dispatch("close");

  // Responder — todos opcionales en RespuestaRapidaCreate
  let respSubject = "";
  let respDestDept = "";
  let respObservations = "";
  let respResponseDays = "";

  // El formulario empieza limpio en cada apertura.
  let abierto = false;
  $: if (open !== abierto) {
    abierto = open;
    if (open) reiniciar();
  }

  function reiniciar() {
    // Precargar asunto del Entrada como punto de partida
    respSubject = radicado?.subject ? `RE: ${radicado.subject}` : "";
    respDestDept = radicado?.origin_dept_code ? String(radicado.origin_dept_code) : "";
    respObservations = "";
    respResponseDays = "";
  }

  /**
   * Crea un radicado de Salida vinculado al Entrada seleccionado.
   * POST /api/v1/documents/{id}/respuesta
   */
  async function responder() {
    if (!radicado || ocupado) return;

    ocupado = true;
    try {
      const days = parseInt(respResponseDays, 10);
      const res = await fetch(`/api/v1/documents/${encodeURIComponent(radicado.id)}/respuesta`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          ...(respSubject.trim() ? { subject: respSubject.trim() } : {}),
          ...(respDestDept ? { dest_dept_code: Number(respDestDept) } : {}),
          ...(respObservations.trim() ? { observations: respObservations.trim() } : {}),
          ...(!isNaN(days) && days > 0 ? { response_days: days } : {}),
        }),
      });
      const result = await res.json();
      if (!res.ok) throw result;

      cerrar();
      const newTracking = result.tracking_number ?? "";
      notifySuccess(
        newTracking
          ? `Respuesta radicada: ${newTracking}`
          : "Radicado de respuesta creado correctamente.",
      );
      await alTerminar();
    } catch (err) {
      notifyError(mensajeError(err, "No se pudo crear el radicado de respuesta."));
    } finally {
      ocupado = false;
    }
  }
</script>

<Modal {open} title="Responder radicado" size="md" on:close={cerrar}>
  <p class="modal-desc">
    Crea un radicado de Salida vinculado a
    <strong>{radicado?.tracking_number ?? ""}</strong>. Todos los campos son opcionales; el backend
    genera el número de radicado.
  </p>
  <div class="modal-form">
    <FormField
      id="resp-subject"
      label="Asunto de la respuesta"
      type="text"
      bind:value={respSubject}
      placeholder="Asunto del radicado de salida"
    />
    <FormField
      id="resp-dest-dept"
      label="Dependencia destino"
      type="select"
      bind:value={respDestDept}
      options={[{ value: "", label: "— Ninguna (sin dependencia) —" }, ...dependencias]}
    />
    <FormField
      id="resp-observations"
      label="Observaciones"
      type="textarea"
      bind:value={respObservations}
      placeholder="Observaciones para el radicado de respuesta…"
      rows={3}
    />
    <FormField
      id="resp-days"
      label="Días de respuesta"
      type="text"
      bind:value={respResponseDays}
      placeholder="Ej. 15"
      hint="Número de días hábiles de plazo para la respuesta."
    />
  </div>
  <svelte:fragment slot="footer">
    <Button variant="primary" size="sm" loading={ocupado} on:click={responder}>
      <i class="fas fa-reply" aria-hidden="true"></i>
      Crear respuesta
    </Button>
    <Button variant="ghost" size="sm" disabled={ocupado} on:click={cerrar}>Cancelar</Button>
  </svelte:fragment>
</Modal>

<style lang="scss">
  @use "./modal";
</style>
