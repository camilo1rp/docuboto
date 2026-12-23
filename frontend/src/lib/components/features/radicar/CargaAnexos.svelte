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
  Carga de anexos de Radicar (CR-001 UI-20): zona para soltar o elegir archivos,
  lista reordenable y subida al almacén de la app.
-->
<script>
  import { dndzone } from "svelte-dnd-action";
  import { mensajeError } from "$lib/utils/apiError.js";
  import { formatSize, nuevoAnexo } from "$lib/stores/radicarForm.js";
  import Button from "$lib/components/ui/Button.svelte";
  import Loader from "$lib/components/ui/Loader.svelte";

  /** @type {import('$lib/stores/radicarForm.js').AnexoItem[]} */
  export let anexos = [];
  /** Aviso de la validación del paso. */
  export let error = "";
  /** Sube cada archivo al añadirlo, sin pedir «Subir archivos». */
  export let autosubir = false;

  let uploadingAll = false;
  let dragOver = false;

  /** @param {File[]} files */
  function addFiles(files) {
    for (const file of files) anexos = [...anexos, nuevoAnexo(file)];
    if (autosubir) void uploadPendingAnexos();
  }

  /** @param {DragEvent} e */
  function handleFileDrop(e) {
    e.preventDefault();
    dragOver = false;
    const dt = e.dataTransfer;
    if (dt?.files) addFiles(Array.from(dt.files));
  }

  /** @param {Event} e */
  function handleFileInput(e) {
    const input = /** @type {HTMLInputElement} */ (e.currentTarget);
    if (input.files) addFiles(Array.from(input.files));
    input.value = "";
  }

  /** @param {string} id */
  function removeAnexo(id) {
    anexos = anexos.filter((a) => a.id !== id);
  }

  // Subida de todos los anexos pendientes al almacén de la app.
  async function uploadPendingAnexos() {
    const pending = anexos.filter((a) => !a.uploaded && !a.uploading);
    if (!pending.length) return;

    uploadingAll = true;
    await Promise.allSettled(
      pending.map(async (item) => {
        anexos = anexos.map((a) => (a.id === item.id ? { ...a, uploading: true, error: "" } : a));
        try {
          const form = new FormData();
          form.append("file", item.file);
          const res = await fetch("/api/v1/storage/upload", { method: "POST", body: form });
          const fileResponse = await res.json();
          if (!res.ok) throw fileResponse;
          anexos = anexos.map((a) =>
            a.id === item.id
              ? { ...a, uploading: false, uploaded: true, fileId: fileResponse.id, error: "" }
              : a,
          );
        } catch (err) {
          const detail = mensajeError(err, "Error al subir el archivo");
          anexos = anexos.map((a) =>
            a.id === item.id ? { ...a, uploading: false, error: detail } : a,
          );
        }
      }),
    );
    uploadingAll = anexos.some((a) => a.uploading);
  }

  // Reorder via dnd
  function handleDndConsider(e) {
    anexos = e.detail.items;
  }
  function handleDndFinalize(e) {
    anexos = e.detail.items;
  }
</script>

<!-- Zona de drop -->
<div
  class="drop-zone"
  class:drop-zone--over={dragOver}
  role="region"
  aria-label="Zona de carga de archivos"
  on:dragover|preventDefault={() => (dragOver = true)}
  on:dragleave={() => (dragOver = false)}
  on:drop={handleFileDrop}
>
  <i class="fas fa-cloud-upload-alt drop-zone__icon" aria-hidden="true"></i>
  <p class="drop-zone__text">Arrastre archivos aquí o</p>
  <label class="drop-zone__label">
    <span class="button is-small">Seleccionar archivos</span>
    <input
      type="file"
      multiple
      class="sr-only"
      aria-label="Seleccionar archivos para adjuntar"
      on:change={handleFileInput}
    />
  </label>
</div>

{#if error}
  <p class="radicar-step__error" role="alert">{error}</p>
{/if}

<!-- Lista de archivos con drag-and-drop para reordenar -->
{#if anexos.length > 0}
  <div
    class="anexos-list"
    use:dndzone={{ items: anexos, flipDurationMs: 200 }}
    on:consider={handleDndConsider}
    on:finalize={handleDndFinalize}
    role="list"
    aria-label="Lista de archivos adjuntos"
  >
    {#each anexos as item (item.id)}
      <div class="anexo-item" role="listitem">
        <i class="fas fa-grip-vertical anexo-item__grip" aria-hidden="true"></i>
        <div class="anexo-item__info">
          <span class="anexo-item__name" title={item.name}>{item.name}</span>
          <span class="anexo-item__size">{formatSize(item.size)}</span>
          {#if item.mime}
            <span class="anexo-item__mime">{item.mime}</span>
          {/if}
        </div>
        <div class="anexo-item__status" aria-live="polite" aria-atomic="true">
          {#if item.uploading}
            <Loader size="sm" />
            <span class="sr-only">Subiendo...</span>
          {:else if item.uploaded}
            <i class="fas fa-check-circle anexo-item__ok" aria-label="Subido correctamente"></i>
          {:else if item.error}
            <span class="anexo-item__error" role="alert" title={item.error}>
              <i class="fas fa-exclamation-circle" aria-hidden="true"></i>
              Error
            </span>
          {:else}
            <span class="anexo-item__pending">Pendiente</span>
          {/if}
        </div>
        <button
          type="button"
          class="anexo-item__remove"
          aria-label="Eliminar {item.name}"
          on:click={() => removeAnexo(item.id)}
        >
          <i class="fas fa-times" aria-hidden="true"></i>
        </button>
      </div>
    {/each}
  </div>

  {#if !autosubir || anexos.some((a) => a.error)}
    <div class="anexos-actions">
      <Button
        variant="secondary"
        disabled={uploadingAll || anexos.every((a) => a.uploaded)}
        on:click={uploadPendingAnexos}
      >
        {#if uploadingAll}
          <Loader size="sm" />
          Subiendo...
        {:else}
          <i class="fas fa-upload" aria-hidden="true"></i>
          {autosubir ? "Volver a subir" : "Subir archivos"}
        {/if}
      </Button>
      <span class="anexos-actions__count">
        {anexos.filter((a) => a.uploaded).length} / {anexos.length} subidos
      </span>
    </div>
  {/if}
{:else if !autosubir}
  <p class="radicar-step__empty">No hay archivos adjuntos. Puede continuar sin anexos.</p>
{/if}

<style lang="scss">
  .anexos-list {
    display: flex;
    flex-direction: column;
    gap: var(--op-space-2);
    margin-bottom: var(--op-space-4);
  }

  .anexo-item {
    display: flex;
    align-items: center;
    gap: var(--op-space-3);
    padding: var(--op-space-3);
    background: var(--op-surface);
    border: 1px solid var(--op-border);
    border-radius: var(--op-radius);
    cursor: grab;

    &:active {
      cursor: grabbing;
    }

    &__grip {
      color: var(--op-border);
      font-size: var(--op-font-sm);
      flex-shrink: 0;
    }

    &__info {
      flex: 1;
      min-width: 0;
      display: flex;
      flex-wrap: wrap;
      gap: var(--op-space-1);
      align-items: center;
    }

    &__name {
      font-size: var(--op-font-sm);
      color: var(--op-text);
      font-weight: var(--op-weight-medium);
      white-space: nowrap;
      overflow: hidden;
      text-overflow: ellipsis;
      max-width: 240px;
    }

    &__size,
    &__mime {
      font-size: var(--op-font-xs);
      color: var(--op-text-secondary);
    }

    &__status {
      display: flex;
      align-items: center;
      gap: var(--op-space-1);
      font-size: var(--op-font-xs);
    }

    &__ok {
      color: var(--op-success);
      font-size: 1rem;
    }

    &__error {
      color: var(--op-error);
    }

    &__pending {
      color: var(--op-text-secondary);
    }

    &__remove {
      background: none;
      border: none;
      cursor: pointer;
      color: var(--op-text-secondary);
      padding: var(--op-space-1);
      border-radius: var(--op-radius);
      flex-shrink: 0;
      transition: color var(--op-transition);

      &:hover {
        color: var(--op-error);
      }
      &:focus-visible {
        outline: 2px solid var(--op-primary);
        outline-offset: 2px;
      }
    }
  }

  .anexos-actions {
    display: flex;
    align-items: center;
    gap: var(--op-space-3);

    &__count {
      font-size: var(--op-font-xs);
      color: var(--op-text-secondary);
    }
  }
</style>
