<!--
  Docuboto — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
  Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
  Contacto: aurigadl@gmail.com

  Software libre: este archivo se distribuye bajo la Licencia Pública General
  Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
  conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
  SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.
-->

<!-- Ofrece lo que quedó escrito y sin radicar en esta pestaña (CR-001 UI-28). -->
<script>
  import { createEventDispatcher } from "svelte";
  import Button from "$lib/components/ui/Button.svelte";

  /** @type {import('$lib/stores/radicarAutoguardado.js').Borrador|null} */
  export let borrador = null;
  /** Archivos que hay que volver a adjuntar tras recuperar. @type {string[]} */
  export let faltantes = [];

  const dispatch = createEventDispatcher();
</script>

{#if borrador}
  <div class="recuperar" role="status">
    <p>
      Quedó un radicado a medio escribir{borrador.form.subject
        ? `: «${borrador.form.subject}»`
        : ""}.
    </p>
    <Button size="sm" variant="secondary" on:click={() => dispatch("recuperar")}>
      Recuperar lo que estaba escribiendo
    </Button>
    <Button size="sm" variant="ghost" on:click={() => dispatch("descartar")}>Descartar</Button>
  </div>
{:else if faltantes.length}
  <div class="recuperar" role="status">
    <p>Los archivos no se guardan. Vuelva a adjuntar: {faltantes.join(", ")}.</p>
    <Button size="sm" variant="ghost" on:click={() => dispatch("entendido")}>Entendido</Button>
  </div>
{/if}

<style lang="scss">
  .recuperar {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: var(--op-space-2);
    margin-bottom: var(--op-space-3);
    padding: var(--op-space-2) var(--op-space-3);
    background: var(--op-info-bg);
    color: var(--op-info-fg);
    border-radius: var(--op-radius);
    font-size: var(--op-font-sm);

    p {
      flex: 1 1 16rem;
      margin: 0;
      overflow-wrap: anywhere;
    }
  }
</style>
