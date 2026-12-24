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
  Aprobar o rechazar un visto bueno pendiente.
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
  /** Hay un acto en curso: bloquea también los botones del cajón. */
  export let ocupado = false;
  /** Refresca la bandeja y cierra el detalle. @type {() => Promise<void>} */
  export let alTerminar = async () => {};

  const dispatch = createEventDispatcher();
  const cerrar = () => dispatch("close");

  // VoBo — aprobar (req), comentario (opt)
  let voboAprobarStr = ""; // "true" | "false" | "" (vacío = sin seleccionar)
  let voboComentario = "";

  // El formulario empieza limpio en cada apertura.
  let abierto = false;
  $: if (open !== abierto) {
    abierto = open;
    if (open) reiniciar();
  }

  function reiniciar() {
    voboAprobarStr = ""; // sin preselección — el operador elige explícitamente
    voboComentario = "";
  }

  /**
   * Registra la decisión del usuario sobre un Visto Bueno pendiente.
   * POST /api/v1/workflows/{id}/vistos-buenos/decidir
   */
  async function voboDecidir() {
    if (!radicado || ocupado) return;
    if (!voboAprobarStr) {
      notifyError("Seleccione una decisión antes de confirmar.");
      return;
    }

    ocupado = true;
    try {
      const aprobar = voboAprobarStr === "true";
      const res = await fetch(
        `/api/v1/workflows/${encodeURIComponent(radicado.id)}/vistos-buenos/decidir`,
        {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            aprobar,
            ...(voboComentario.trim() ? { comentario: voboComentario.trim() } : {}),
          }),
        },
      );
      const result = await res.json();
      if (!res.ok) throw result;

      cerrar();
      notifySuccess(aprobar ? "Visto bueno aprobado." : "Visto bueno rechazado.");
      await alTerminar();
    } catch (err) {
      notifyError(mensajeError(err, "No se pudo registrar la decisión del visto bueno."));
    } finally {
      ocupado = false;
    }
  }
</script>

<Modal {open} title="Visto bueno" size="sm" on:close={cerrar}>
  <p class="modal-desc">
    Registre su decisión sobre el radicado
    <strong>{radicado?.tracking_number ?? ""}</strong>.
  </p>
  <div class="modal-form">
    <FormField
      id="vobo-decision"
      label="Decisión"
      type="select"
      bind:value={voboAprobarStr}
      required={true}
      placeholder="Seleccione una decisión…"
      options={[
        { value: "true", label: "Aprobar" },
        { value: "false", label: "Rechazar" },
      ]}
    />
    <FormField
      id="vobo-comentario"
      label="Comentario (opcional)"
      type="textarea"
      bind:value={voboComentario}
      placeholder="Justificación de la decisión…"
      rows={3}
    />
  </div>
  <svelte:fragment slot="footer">
    <Button
      variant="primary"
      size="sm"
      loading={ocupado}
      disabled={ocupado || !voboAprobarStr}
      on:click={voboDecidir}
    >
      <i class="fas fa-check-double" aria-hidden="true"></i>
      Confirmar decisión
    </Button>
    <Button variant="ghost" size="sm" disabled={ocupado} on:click={cerrar}>Cancelar</Button>
  </svelte:fragment>
</Modal>

<style lang="scss">
  @use "./modal";
</style>
