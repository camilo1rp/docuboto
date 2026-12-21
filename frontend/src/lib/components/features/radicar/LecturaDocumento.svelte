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
  Empezar por un documento (CR-001 UI-22): solo se ofrece si la entidad tiene
  proveedor de inteligencia. Aquí está lo que se ve; la lectura, que rellena el
  formulario entero, la conduce la página.
-->
<script>
  import { createEventDispatcher } from "svelte";
  import { formatSize } from "$lib/stores/radicarForm.js";
  import Button from "$lib/components/ui/Button.svelte";
  import Loader from "$lib/components/ui/Loader.svelte";

  /** @type {''|'form'|'file'} */
  export let modo = "";
  /** @type {File|null} */
  export let archivo = null;
  /** @type {''|'received'|'processing'|'indexed'|'failed'} */
  export let estado = "";
  export let aviso = "";
  export let ocupado = false;
  export let error = "";

  const dispatch = createEventDispatcher();
  let dragOver = false;

  const ETIQUETA_ESTADO = {
    received: "Recibido",
    processing: "Procesando",
    indexed: "Indexado",
    failed: "Falló",
  };

  /** @param {Event} e */
  function onEntryFile(e) {
    const input = /** @type {HTMLInputElement} */ (e.currentTarget);
    const file = input.files?.[0] ?? null;
    input.value = "";
    if (file) dispatch("recibir", file);
  }

  /** @param {DragEvent} e */
  function onEntryDrop(e) {
    e.preventDefault();
    dragOver = false;
    const file = e.dataTransfer?.files?.[0];
    if (file) dispatch("recibir", file);
  }
</script>

<div class="entry-grid">
  <button
    type="button"
    class="entry-card"
    class:entry-card--selected={modo === "file"}
    on:click={() => dispatch("archivo")}
  >
    <i class="fas fa-file-upload entry-card__icon" aria-hidden="true"></i>
    <span class="entry-card__label">Subir documento</span>
    <span class="entry-card__desc">Se lee el archivo y se proponen los campos</span>
  </button>
  <button
    type="button"
    class="entry-card"
    class:entry-card--selected={modo === "form"}
    on:click={() => dispatch("formulario")}
  >
    <i class="fas fa-keyboard entry-card__icon" aria-hidden="true"></i>
    <span class="entry-card__label">Llenar el formulario</span>
    <span class="entry-card__desc">Siga los pasos sin leer un documento</span>
  </button>
</div>

{#if modo === "file"}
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

  {#if archivo}
    <p class="entry-file" data-testid="entry-file">
      <i class="fas fa-file-alt" aria-hidden="true"></i>
      {archivo.name}
      <span class="entry-file__size">{formatSize(archivo.size)}</span>
    </p>
  {/if}

  {#if estado}
    <p
      class="entry-status"
      class:entry-status--failed={estado === "failed"}
      data-testid="ingest-state"
      aria-live="polite"
    >
      {ETIQUETA_ESTADO[estado] ?? estado}
      {#if aviso}
        <span class="entry-status__code">{aviso}</span>
      {/if}
    </p>
  {/if}

  {#if ocupado}
    <Loader size="sm" />
  {/if}

  {#if estado === "failed"}
    <div class="entry-failed">
      <Button variant="secondary" on:click={() => dispatch("reintentar")} disabled={!archivo}>
        Reintentar
      </Button>
      <Button variant="primary" on:click={() => dispatch("formulario")}>Llenar el formulario</Button
      >
    </div>
  {/if}

  {#if estado === "indexed" && aviso}
    <div class="entry-failed">
      <Button
        variant="secondary"
        on:click={() => dispatch("extraer")}
        disabled={ocupado}
        loading={ocupado}
      >
        Volver a extraer
      </Button>
      <Button variant="primary" on:click={() => dispatch("continuar")}>
        Continuar el formulario
      </Button>
    </div>
  {/if}
{/if}

{#if error}
  <p class="radicar-step__error" role="alert">{error}</p>
{/if}

<style lang="scss">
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
</style>
