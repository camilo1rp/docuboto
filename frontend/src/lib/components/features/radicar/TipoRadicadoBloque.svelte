<!--
  Docuboto — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
  Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
  Contacto: aurigadl@gmail.com

  Software libre: este archivo se distribuye bajo la Licencia Pública General
  Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
  conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
  SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.
-->

<!-- Entrada, Salida o Interno (CR-001 UI-20). -->
<script>
  import { DOC_TYPE_OPTIONS } from "$lib/stores/radicarForm.js";

  /** @type {ReturnType<typeof import('$lib/stores/radicarForm.js').crearFormularioRadicar>} */
  export let form;
  export let error = "";
  /** @type {Set<string>} */
  export let marcados = new Set();
  /** @type {(clave: string) => void} */
  export let desmarcar = () => {};
</script>

<h2 id="step1-tipo-title" class="radicar-step__title">
  ¿Qué tipo de documento va a radicar?
  {#if marcados.has("direction")}
    <span class="chip chip--ai">IA</span>
  {/if}
</h2>

<div class="doc-type-grid" role="radiogroup" aria-label="Tipo de radicado" aria-required="true">
  {#each DOC_TYPE_OPTIONS as opt}
    <label class="doc-type-card" class:doc-type-card--selected={$form.docType === opt.value}>
      <input
        type="radio"
        name="doc_type"
        value={opt.value}
        bind:group={$form.docType}
        class="sr-only"
        aria-describedby="doc-type-desc-{opt.value}"
        on:change={() => desmarcar("direction")}
      />
      <i class="fas {opt.icon} doc-type-card__icon" aria-hidden="true"></i>
      <span class="doc-type-card__label">{opt.label}</span>
      <span id="doc-type-desc-{opt.value}" class="doc-type-card__desc">{opt.desc}</span>
      {#if $form.docType === opt.value}
        <i class="fas fa-check-circle doc-type-card__check" aria-hidden="true"></i>
      {/if}
    </label>
  {/each}
</div>

{#if error}
  <p class="radicar-step__error" role="alert">{error}</p>
{/if}

<style lang="scss">
  .chip {
    font-size: var(--op-font-xs);
    font-weight: var(--op-weight-medium);
    line-height: 1.4;
    padding: 0 var(--op-space-2);
    border-radius: var(--op-radius-full);
  }

  .chip--ai {
    background: var(--db-ai-soft);
    color: var(--db-ai-ink);
    border: 1px solid var(--db-ai);
  }

  .doc-type-grid {
    display: grid;
    grid-template-columns: repeat(3, 1fr);
    gap: var(--op-space-4);

    @media (max-width: 600px) {
      grid-template-columns: 1fr;
    }
  }

  .doc-type-card {
    position: relative;
    display: flex;
    flex-direction: column;
    align-items: center;
    gap: var(--op-space-2);
    padding: var(--op-space-5) var(--op-space-3);
    border: 2px solid var(--op-border);
    border-radius: var(--op-radius-lg);
    cursor: pointer;
    background: var(--op-surface);
    transition:
      border-color var(--op-transition),
      box-shadow var(--op-transition),
      background var(--op-transition);

    &:hover {
      border-color: var(--op-primary);
      background: var(--op-primary-light);
    }

    &--selected {
      border-color: var(--op-primary);
      background: var(--op-primary-light);
      box-shadow: 0 0 0 3px var(--op-focus-ring);
    }

    &__icon {
      font-size: 1.75rem;
      color: var(--op-primary);
    }

    &__label {
      font-size: var(--op-font-base);
      font-weight: var(--op-weight-bold);
      color: var(--op-text);
    }

    &__desc {
      font-size: var(--op-font-xs);
      color: var(--op-text-secondary);
      text-align: center;
      line-height: 1.4;
    }

    &__check {
      position: absolute;
      top: var(--op-space-2);
      right: var(--op-space-2);
      color: var(--op-primary);
      font-size: 1rem;
    }
  }
</style>
