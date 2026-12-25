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
  SemaforoChip.svelte — el semáforo de un plazo, igual en todas las pantallas (ADR-057 §4).

  Siempre color, icono y texto: el color solo no informa (WCAG 1.4.1). Lo que dice sale
  de `$lib/utils/semaforo.js` y el estado, del servidor.

  Props:
    deadline  Deadline — `{ status, business_days_left }`. Sin él no pinta nada.
-->
<script>
  import { SEMAFORO, textoSemaforo } from "$lib/utils/semaforo.js";

  /** @type {import('$lib/types/api.js').Deadline|null|undefined} */
  export let deadline = null;

  $: estado = deadline ? SEMAFORO[deadline.status] : undefined;
</script>

{#if estado}
  <span class="semaforo semaforo--{estado.tono}" data-testid="semaforo">
    <i class="fas {estado.icono}" aria-hidden="true"></i>
    {textoSemaforo(deadline)}
  </span>
{/if}

<style lang="scss">
  .semaforo {
    display: inline-flex;
    align-items: center;
    gap: var(--op-space-1);
    padding: 2px var(--op-space-2);
    border: 1px solid transparent;
    border-radius: var(--op-radius-sm);
    font-size: var(--op-font-xs);
    font-weight: var(--op-weight-medium);
    line-height: 1.4;

    &--verde {
      background: var(--op-success-bg);
      border-color: var(--db-ok-line);
      color: var(--op-success-fg);
    }
    &--amarillo {
      background: var(--op-warning-bg);
      border-color: var(--db-warn-line);
      color: var(--op-warning-fg);
    }
    &--naranja {
      background: var(--db-orange-soft);
      border-color: var(--db-orange-line);
      color: var(--db-orange);
    }
    &--rojo {
      background: var(--op-error);
      color: var(--db-ink-inverse);
    }
    &--neutro {
      background: var(--op-bg);
      border-color: var(--op-border);
      color: var(--op-text-secondary);
    }
  }
</style>
