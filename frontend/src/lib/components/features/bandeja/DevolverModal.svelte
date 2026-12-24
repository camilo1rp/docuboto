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
  Devolver el radicado a otra dependencia dentro del flujo.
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
  /** @type {{ value: string, label: string }[]} */
  export let causales = [];
  /** Hay un acto en curso: bloquea también los botones del cajón. */
  export let ocupado = false;
  /** Refresca la bandeja y cierra el detalle. @type {() => Promise<void>} */
  export let alTerminar = async () => {};

  const dispatch = createEventDispatcher();
  const cerrar = () => dispatch("close");

  // Devolver — dependencia destino por CÓDIGO (req), causal (req, ≤15), comentario (opt)
  let devToDept = "";
  let devCausal = "";
  let devComentario = "";
  let devToDeptError = "";
  let devCausalError = "";

  // El formulario empieza limpio en cada apertura.
  let abierto = false;
  $: if (open !== abierto) {
    abierto = open;
    if (open) reiniciar();
  }

  function reiniciar() {
    devToDept = "";
    devCausal = "";
    devComentario = "";
    devToDeptError = "";
    devCausalError = "";
  }

  /**
   * Devuelve el radicado seleccionado en flujo.
   * POST /api/v1/workflows/{id}/devolver
   */
  async function devolver() {
    if (!radicado || ocupado) return;

    // Validación cliente
    devToDeptError = "";
    devCausalError = "";
    let valid = true;
    if (!devToDept.trim()) {
      devToDeptError = "La dependencia destino es obligatoria.";
      valid = false;
    } else if (!/^\d{1,6}$/.test(String(devToDept).trim())) {
      devToDeptError = "Seleccione una dependencia del catálogo.";
      valid = false;
    }
    if (!devCausal.trim()) {
      devCausalError = "La causal es obligatoria.";
      valid = false;
    } else if (devCausal.trim().length > 15) {
      devCausalError = "Máximo 15 caracteres.";
      valid = false;
    }
    if (!valid) return;

    ocupado = true;
    try {
      const res = await fetch(`/api/v1/workflows/${encodeURIComponent(radicado.id)}/devolver`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          to_dept_code: Number(devToDept),
          causal: devCausal.trim(),
          ...(devComentario.trim() ? { comentario: devComentario.trim() } : {}),
        }),
      });
      const result = await res.json();
      if (!res.ok) throw result;

      cerrar();
      notifySuccess("Radicado devuelto correctamente.");
      await alTerminar();
    } catch (err) {
      notifyError(mensajeError(err, "No se pudo devolver el radicado."));
    } finally {
      ocupado = false;
    }
  }
</script>

<Modal {open} title="Devolver radicado" size="sm" on:close={cerrar}>
  <p class="modal-desc">
    Devuelve el radicado
    <strong>{radicado?.tracking_number ?? ""}</strong> a otra dependencia dentro del flujo.
  </p>
  <div class="modal-form">
    <!-- Selector, no texto libre: la dependencia viaja por CÓDIGO (`to_dept_code`,
      ADR-032) y el catálogo es la única fuente de códigos válidos; el nombre
      solo se muestra.
      Distribuir y Trasladar ya usan este mismo `dependenciaOptions`; pedir aquí
      el mismo dato de otra manera era la asimetría, no una decisión. -->
    <FormField
      id="dev-to-dept"
      label="Dependencia destino"
      type="select"
      bind:value={devToDept}
      required={true}
      options={dependencias}
      placeholder="Seleccione la dependencia destino…"
      error={devToDeptError}
    />
    {#if causales.length}
      <FormField
        id="dev-causal"
        label="Causal"
        type="select"
        bind:value={devCausal}
        required={true}
        options={causales}
        placeholder="Seleccione la causal de devolución…"
        error={devCausalError}
      />
    {:else}
      <!-- Sin catálogo cargado se dice, no se finge: el campo sigue siendo
        obligatorio y escribirlo a ciegas es peor que saber que falta. -->
      <FormField
        id="dev-causal"
        label="Causal"
        type="text"
        bind:value={devCausal}
        required={true}
        placeholder="Código de causal"
        hint="No se pudo cargar el catálogo de causales; escriba el código."
        error={devCausalError}
      />
    {/if}
    <FormField
      id="dev-comentario"
      label="Comentario (opcional)"
      type="textarea"
      bind:value={devComentario}
      placeholder="Información adicional para la dependencia destino…"
      rows={3}
    />
  </div>
  <svelte:fragment slot="footer">
    <Button variant="primary" size="sm" loading={ocupado} on:click={devolver}>
      <i class="fas fa-undo" aria-hidden="true"></i>
      Devolver
    </Button>
    <Button variant="ghost" size="sm" disabled={ocupado} on:click={cerrar}>Cancelar</Button>
  </svelte:fragment>
</Modal>

<style lang="scss">
  @use "./modal";
</style>
