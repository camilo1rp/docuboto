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
  Solicitar la anulación de un radicado; la decide después un supervisor.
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
  export let causales = [];
  /** Hay un acto en curso: bloquea también los botones del cajón. */
  export let ocupado = false;
  /** Refresca la bandeja y cierra el detalle. @type {() => Promise<void>} */
  export let alTerminar = async () => {};

  const dispatch = createEventDispatcher();
  const cerrar = () => dispatch("close");

  // Anulacion — causal (req, ≤15 chars), motivo (opt, ≤2000)
  let anulCausal = "";
  let anulMotivo = "";
  let anulCausalError = "";

  // El formulario empieza limpio en cada apertura.
  let abierto = false;
  $: if (open !== abierto) {
    abierto = open;
    if (open) reiniciar();
  }

  function reiniciar() {
    anulCausal = "";
    anulMotivo = "";
    anulCausalError = "";
  }

  /**
   * Solicita la anulación del radicado seleccionado.
   * POST /api/v1/documents/{id}/anulacion
   */
  async function requestAnulacion() {
    if (!radicado || ocupado) return;

    // Validación cliente
    anulCausalError = "";
    if (!anulCausal.trim()) {
      anulCausalError = "La causal es obligatoria.";
      return;
    }
    if (anulCausal.trim().length > 15) {
      anulCausalError = "Máximo 15 caracteres.";
      return;
    }

    ocupado = true;
    try {
      const res = await fetch(`/api/v1/documents/${encodeURIComponent(radicado.id)}/anulacion`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          causal: anulCausal.trim(),
          ...(anulMotivo.trim() ? { motivo: anulMotivo.trim() } : {}),
        }),
      });
      const result = await res.json();
      if (!res.ok) throw result;

      cerrar();
      notifySuccess("Solicitud de anulación registrada correctamente.");
      await alTerminar();
    } catch (err) {
      notifyError(mensajeError(err, "No se pudo registrar la solicitud de anulación."));
    } finally {
      ocupado = false;
    }
  }
</script>

<Modal {open} title="Solicitar anulación" size="sm" on:close={cerrar}>
  <p class="modal-desc">
    Solicita la anulación del radicado
    <strong>{radicado?.tracking_number ?? ""}</strong>. La anulación requiere aprobación posterior
    por un supervisor.
  </p>
  <div class="modal-form">
    {#if causales.length}
      <FormField
        id="anul-causal"
        label="Causal"
        type="select"
        bind:value={anulCausal}
        required={true}
        options={causales}
        placeholder="Seleccione la causal de anulación…"
        error={anulCausalError}
      />
    {:else}
      <FormField
        id="anul-causal"
        label="Causal"
        type="text"
        bind:value={anulCausal}
        required={true}
        placeholder="Código de causal"
        hint="No se pudo cargar el catálogo de causales; escriba el código."
        error={anulCausalError}
      />
    {/if}
    <FormField
      id="anul-motivo"
      label="Motivo (opcional)"
      type="textarea"
      bind:value={anulMotivo}
      placeholder="Descripción detallada de la razón de anulación…"
      rows={3}
    />
  </div>
  <svelte:fragment slot="footer">
    <Button variant="danger" size="sm" loading={ocupado} on:click={requestAnulacion}>
      Solicitar anulación
    </Button>
    <Button variant="ghost" size="sm" disabled={ocupado} on:click={cerrar}>Cancelar</Button>
  </svelte:fragment>
</Modal>

<style lang="scss">
  @use "./modal";
</style>
