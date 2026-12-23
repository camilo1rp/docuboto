<!--
  Docuboto — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
  Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
  Contacto: aurigadl@gmail.com

  Software libre: este archivo se distribuye bajo la Licencia Pública General
  Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
  conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
  SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.
-->

<!-- Confirmación antes de radicar (CR-001 UI-20). -->
<script>
  import { createEventDispatcher } from "svelte";
  import Button from "$lib/components/ui/Button.svelte";
  import Loader from "$lib/components/ui/Loader.svelte";
  import Modal from "$lib/components/ui/Modal.svelte";

  export let open = false;
  /** @type {ReturnType<typeof import('$lib/stores/radicarForm.js').crearFormularioRadicar>} */
  export let form;
  /** @type {import('$lib/stores/radicarForm.js').AnexoItem[]} */
  export let anexos = [];
  export let enviando = false;

  const dispatch = createEventDispatcher();
</script>

<!-- BUGFIX (hallazgo incidental, fuera del alcance de la migración SchemaField):
     el diálogo de confirmación de radicación NUNCA era visible en producción --
     `Modal` gatea su markup tras `{#if open}` y no se le pasaba `open`. Se controla
     la visibilidad SOLO con `open` (mismo patrón que el Modal de expedientes; sin un
     `{#if}` externo que desmonte el componente antes de que devuelva el foco al
     abridor al cerrar). -->
<Modal {open} title="Confirmar radicación" on:close={() => dispatch("cerrar")}>
  <p>
    Está a punto de radicar un documento de
    <strong
      >{$form.docType === "E" ? "Entrada" : $form.docType === "S" ? "Salida" : "Interno"}</strong
    >
    con asunto:
  </p>
  <blockquote class="radicar-modal__subject">"{$form.subject}"</blockquote>
  {#if anexos.filter((a) => a.uploaded).length > 0}
    <p>
      <i class="fas fa-paperclip" aria-hidden="true"></i>
      {anexos.filter((a) => a.uploaded).length} anexo(s) adjunto(s).
    </p>
  {/if}
  <p class="radicar-modal__note">
    El número de radicado se asignará de forma inmutable. Esta acción no se puede deshacer (solo es
    posible solicitar anulación posterior con causal).
  </p>

  <div slot="footer" class="radicar-modal__footer">
    <Button variant="secondary" on:click={() => dispatch("cerrar")} disabled={enviando}
      >Cancelar</Button
    >
    <Button variant="primary" on:click={() => dispatch("confirmar")} disabled={enviando}>
      {#if enviando}
        <Loader size="sm" />
        Radicando...
      {:else}
        <i class="fas fa-check" aria-hidden="true"></i>
        Confirmar radicación
      {/if}
    </Button>
  </div>
</Modal>

<style lang="scss">
  .radicar-modal {
    &__subject {
      margin: var(--op-space-3) 0;
      padding: var(--op-space-3);
      border-left: 3px solid var(--op-primary);
      background: var(--op-bg);
      border-radius: 0 var(--op-radius) var(--op-radius) 0;
      font-style: italic;
      color: var(--op-text);
    }

    &__note {
      font-size: var(--op-font-xs);
      color: var(--op-text-secondary);
      margin-top: var(--op-space-3);
    }

    &__footer {
      display: flex;
      justify-content: flex-end;
      gap: var(--op-space-3);
    }
  }
</style>
