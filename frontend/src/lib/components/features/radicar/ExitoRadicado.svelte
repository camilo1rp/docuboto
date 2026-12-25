<!--
  Docuboto — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
  Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
  Contacto: aurigadl@gmail.com

  Software libre: este archivo se distribuye bajo la Licencia Pública General
  Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
  conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
  SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.
-->

<!-- Resultado: el radicado quedó creado (CR-001 UI-20). -->
<script>
  import { createEventDispatcher } from "svelte";
  import { goto } from "$app/navigation";
  import { formatearFechaHora } from "$lib/utils/fecha.js";
  import { RADICADO_TIPO_LABEL, etiquetaEstadoRadicado } from "$lib/utils/radicado.js";
  import Button from "$lib/components/ui/Button.svelte";
  import SemaforoChip from "$lib/components/ui/SemaforoChip.svelte";

  /** @type {import('$lib/types/api.js').DocumentResponse} */
  export let documento;

  const dispatch = createEventDispatcher();
</script>

<section class="radicar-success" aria-labelledby="success-title">
  <div class="radicar-success__icon" aria-hidden="true">
    <i class="fas fa-check-circle"></i>
  </div>
  <h1 id="success-title" class="radicar-success__title">Radicado exitosamente</h1>
  <p class="radicar-success__tracking">{documento.tracking_number}</p>
  <p class="radicar-success__subject">{documento.subject}</p>
  <dl class="radicar-success__meta">
    <div>
      <dt>Tipo</dt>
      <dd>{RADICADO_TIPO_LABEL[documento.doc_type] ?? documento.doc_type}</dd>
    </div>
    <div>
      <dt>Estado</dt>
      <!-- Mostraba el valor crudo del backend («registered», en inglés)
           justo al lado de un «Entrada» sí traducido. -->
      <dd>{etiquetaEstadoRadicado(documento.status)}</dd>
    </div>
    <div>
      <dt>Registrado</dt>
      <dd>{formatearFechaHora(documento.registered_at)}</dd>
    </div>
    {#if documento.due_date}
      <div>
        <dt>Vence</dt>
        <dd>{documento.due_date} <SemaforoChip deadline={documento.deadline} /></dd>
      </div>
    {/if}
  </dl>
  <div class="radicar-success__actions">
    <Button variant="primary" on:click={() => goto("/bandeja")}>
      <i class="fas fa-list" aria-hidden="true"></i>
      Ir a la bandeja
    </Button>
    <Button variant="secondary" on:click={() => dispatch("otro")}>
      <i class="fas fa-plus" aria-hidden="true"></i>
      Radicar otro
    </Button>
  </div>
</section>

<style lang="scss">
  .radicar-success {
    text-align: center;
    padding: var(--op-space-8) var(--op-space-5);

    &__icon {
      font-size: 3rem;
      color: var(--op-success);
      margin-bottom: var(--op-space-4);
    }

    &__title {
      font-weight: var(--op-weight-bold);
      color: var(--op-text);
      margin-bottom: var(--op-space-2);
    }

    &__tracking {
      font-size: 1.5rem;
      font-weight: var(--op-weight-bold);
      color: var(--op-primary);
      font-family: var(--op-font-family-mono);
      letter-spacing: 0.05em;
      margin-bottom: var(--op-space-1);
      padding: var(--op-space-2) var(--op-space-4);
      background: var(--op-primary-light);
      border-radius: var(--op-radius-lg);
      display: inline-block;
    }

    &__subject {
      color: var(--op-text-secondary);
      margin-bottom: var(--op-space-5);
    }

    &__meta {
      display: grid;
      grid-template-columns: repeat(auto-fit, minmax(140px, 1fr));
      gap: var(--op-space-3);
      max-width: 560px;
      margin: 0 auto var(--op-space-6);
      text-align: left;
      font-size: var(--op-font-sm);

      dt {
        font-weight: var(--op-weight-medium);
        color: var(--op-text-secondary);
      }
      dd {
        color: var(--op-text);
      }
    }

    &__actions {
      display: flex;
      justify-content: center;
      gap: var(--op-space-3);
      flex-wrap: wrap;
    }
  }
</style>
