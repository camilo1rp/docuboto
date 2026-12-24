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
  Vista Lista de la Bandeja: filtros, tabla de radicados y paginación (CR-001 UI-41).

  Solo pinta y avisa: los datos, la URL y la página actual los lleva la página.
-->
<script>
  import { createEventDispatcher } from "svelte";
  import { admiteAnulacion } from "$lib/utils/anulacion.js";
  import { formatearFecha } from "$lib/utils/fecha.js";
  import {
    RADICADO_TIPO_LABEL,
    RADICADO_ESTADO_LABEL,
    RADICADO_ESTADO_CHIP,
  } from "$lib/utils/radicado.js";
  import { ubicacionActual, ubicacionTexto } from "$lib/utils/ubicacionRadicado.js";
  import Button from "$lib/components/ui/Button.svelte";
  import EmptyState from "$lib/components/ui/EmptyState.svelte";
  import FormField from "$lib/components/ui/FormField.svelte";
  import Loader from "$lib/components/ui/Loader.svelte";
  import StatusChip from "$lib/components/ui/StatusChip.svelte";

  /** @type {import('$lib/types/api.js').DocumentResponse[]} */
  export let documents = [];
  export let loading = false;
  /** Error de la carga inicial (SSR). @type {string|null|undefined} */
  export let loadError = "";
  export let filterDocType = "";
  export let filterStatus = "";
  export let currentPage = 1;
  export let totalPages = 1;
  /** Radicado abierto en el detalle. @type {string|null} */
  export let seleccionado = null;
  export let canAnular = false;
  export let ocupado = false;

  const dispatch = createEventDispatcher();
</script>

<!-- -----------------------------------------------------------------------
Filtros
  ----------------------------------------------------------------------- -->
<section class="bandeja__filters" aria-label="Filtros de la bandeja">
  <form
    class="filters-form"
    on:submit|preventDefault={() => dispatch("filtrar")}
    role="search"
    aria-label="Filtrar radicados"
  >
    <div class="filters-form__fields">
      <FormField
        label="Tipo"
        type="select"
        id="filter-type"
        bind:value={filterDocType}
        options={[
          { value: "", label: "Todos los tipos" },
          { value: "E", label: "Entrada" },
          { value: "S", label: "Salida" },
          { value: "I", label: "Interno" },
        ]}
      />

      <FormField
        label="Estado"
        type="select"
        id="filter-status"
        bind:value={filterStatus}
        options={[
          { value: "", label: "Todos los estados" },
          { value: "registered", label: "Radicado" },
          { value: "distributed", label: "Distribuido" },
          { value: "in_progress", label: "En trámite" },
          { value: "closed", label: "Cerrado" },
        ]}
      />
    </div>

    <div class="filters-form__actions">
      <Button type="submit" variant="primary" size="sm">
        <i class="fas fa-filter" aria-hidden="true"></i>
        Filtrar
      </Button>
      {#if filterDocType || filterStatus}
        <Button type="button" variant="ghost" size="sm" on:click={() => dispatch("limpiar")}>
          <i class="fas fa-times" aria-hidden="true"></i>
          Limpiar
        </Button>
      {/if}
    </div>
  </form>

  <!-- Nota: filtros por fecha y dependencia disponibles en Búsqueda avanzada (T-11) -->
  <p class="filters-note">
    Para filtrar por fecha, dependencia o texto libre usa
    <a href="/busqueda" class="filters-note__link">Búsqueda avanzada</a>.
  </p>
</section>

<!-- -----------------------------------------------------------------------
Error de carga inicial
  ----------------------------------------------------------------------- -->
{#if loadError && documents.length === 0}
  <EmptyState
    icon="fas fa-exclamation-circle"
    title="Error al cargar la bandeja"
    description={loadError}
  >
    <Button variant="primary" on:click={() => dispatch("reintentar")}>Reintentar</Button>
  </EmptyState>
{:else}
  <!-- =====================================================================
  Tabla de radicados
===================================================================== -->
  <section class="bandeja__table-wrapper" aria-label="Lista de radicados">
    {#if loading}
      <div class="bandeja__loading" aria-live="polite">
        <Loader type="skeleton" lines={5} label="Cargando radicados…" />
      </div>
    {:else if documents.length === 0}
      <EmptyState
        icon="fas fa-inbox"
        title="Sin radicados"
        description="No hay radicados que coincidan con los filtros aplicados."
      >
        {#if filterDocType || filterStatus}
          <Button variant="ghost" on:click={() => dispatch("limpiar")}>Limpiar filtros</Button>
        {/if}
      </EmptyState>
    {:else}
      <!-- Técnica WCAG SCR29: región con overflow horizontal alcanzable con teclado (WCAG 2.1.1). -->
      <!-- svelte-ignore a11y-no-noninteractive-tabindex -->
      <div
        class="bandeja-table-scroll"
        tabindex="0"
        role="region"
        aria-label="Radicados — desplazable horizontalmente"
      >
        <table class="bandeja-table" aria-label="Radicados">
          <thead>
            <tr>
              <th scope="col" class="bandeja-table__th bandeja-table__th--tracking">Radicado</th>
              <th scope="col" class="bandeja-table__th">Tipo</th>
              <th scope="col" class="bandeja-table__th">Asunto</th>
              <th scope="col" class="bandeja-table__th bandeja-table__th--dep">Ubicación actual</th>
              <th scope="col" class="bandeja-table__th">Fecha</th>
              <th scope="col" class="bandeja-table__th">Estado</th>
              <th scope="col" class="bandeja-table__th bandeja-table__th--actions">
                <span class="sr-only">Acciones</span>
              </th>
            </tr>
          </thead>
          <tbody>
            {#each documents as doc (doc.id)}
              <tr
                class="bandeja-table__row"
                class:bandeja-table__row--selected={seleccionado === doc.id}
              >
                <td class="bandeja-table__td">
                  <span class="tracking-number">{doc.tracking_number}</span>
                </td>
                <td class="bandeja-table__td">
                  <span class="doc-type-badge doc-type-badge--{doc.doc_type.toLowerCase()}">
                    {RADICADO_TIPO_LABEL[doc.doc_type] ?? doc.doc_type}
                  </span>
                </td>
                <td class="bandeja-table__td bandeja-table__td--subject">
                  <span class="subject-text" title={doc.subject}>{doc.subject}</span>
                  <!-- A <=768px la columna «Ubicación actual» se oculta: sube aquí. -->
                  {#if ubicacionActual(doc)}
                    <span class="subject-ubicacion" data-testid="fila-ubicacion-movil"
                      >En {ubicacionActual(doc)}</span
                    >
                  {/if}
                </td>
                <td class="bandeja-table__td bandeja-table__td--dep">
                  {ubicacionTexto(doc)}
                </td>
                <td class="bandeja-table__td bandeja-table__td--date">
                  <time datetime={doc.registered_at}>{formatearFecha(doc.registered_at)}</time>
                </td>
                <td class="bandeja-table__td">
                  <StatusChip
                    status={RADICADO_ESTADO_CHIP[doc.status] ?? "neutral"}
                    label={RADICADO_ESTADO_LABEL[doc.status] ?? doc.status}
                    dot={true}
                  />
                </td>
                <td class="bandeja-table__td bandeja-table__td--actions">
                  <button
                    class="action-btn action-btn--detail"
                    type="button"
                    aria-label="Ver detalle de radicado {doc.tracking_number}"
                    on:click={() => dispatch("detalle", doc)}
                  >
                    <i class="fas fa-eye" aria-hidden="true"></i>
                    Detalle
                  </button>

                  <!-- T-08b: Anular inline; otras acciones en el drawer de detalle -->
                  {#if canAnular && admiteAnulacion(doc) && doc.status !== "closed" && doc.status !== "anulado"}
                    <button
                      class="action-btn action-btn--danger"
                      type="button"
                      aria-label="Solicitar anulación del radicado {doc.tracking_number}"
                      disabled={ocupado}
                      on:click={() => dispatch("anular", doc)}
                    >
                      <i class="fas fa-ban" aria-hidden="true"></i>
                      Anular
                    </button>
                  {/if}
                </td>
              </tr>
            {/each}
          </tbody>
        </table>
      </div>

      <!-- ==============================================================
      Paginación
    ============================================================== -->
      {#if totalPages > 1}
        <nav class="bandeja-pagination" aria-label="Paginación de radicados">
          <button
            class="pagination-btn"
            type="button"
            aria-label="Página anterior"
            disabled={currentPage <= 1 || loading}
            on:click={() => dispatch("pagina", currentPage - 1)}
          >
            <i class="fas fa-chevron-left" aria-hidden="true"></i>
          </button>

          <span class="pagination-info" aria-live="polite" aria-atomic="true">
            Página {currentPage} de {totalPages}
          </span>

          <button
            class="pagination-btn"
            type="button"
            aria-label="Página siguiente"
            disabled={currentPage >= totalPages || loading}
            on:click={() => dispatch("pagina", currentPage + 1)}
          >
            <i class="fas fa-chevron-right" aria-hidden="true"></i>
          </button>
        </nav>
      {/if}
    {/if}
  </section>
{/if}

<style lang="scss">
  .bandeja__filters {
    background: var(--op-surface);
    border: 1px solid var(--op-border);
    border-radius: var(--op-radius-lg);
    padding: var(--op-space-4) var(--op-space-5);
  }

  .filters-form {
    display: flex;
    align-items: flex-end;
    gap: var(--op-space-4);
    flex-wrap: wrap;
  }

  .filters-form__fields {
    display: flex;
    gap: var(--op-space-3);
    flex-wrap: wrap;
    flex: 1;
  }

  .filters-form__actions {
    display: flex;
    gap: var(--op-space-2);
    align-items: flex-end;
    padding-bottom: 0;
    // Alinear verticalmente con los controles de formulario
    margin-bottom: 2px;
  }

  .filters-note {
    font-size: var(--op-font-xs);
    color: var(--op-text-secondary);
    margin: var(--op-space-2) 0 0;
  }

  .filters-note__link {
    // `--op-primary` sobre blanco da 4.27:1 en texto de 12px (axe, AA exige 4.5):
    // para TEXTO la marca es `--op-primary-dark`.
    color: var(--op-primary-dark);
    text-decoration: underline;

    &:hover {
      color: var(--op-brand-700);
    }
    &:focus-visible {
      outline: 2px solid var(--op-primary);
      outline-offset: 2px;
      border-radius: var(--op-radius-sm);
    }
  }

  // ---------------------------------------------------------------------------
  // Carga
  // ---------------------------------------------------------------------------

  .bandeja__loading {
    padding: var(--op-space-6);
    background: var(--op-surface);
    border: 1px solid var(--op-border);
    border-radius: var(--op-radius-lg);
  }

  // ---------------------------------------------------------------------------
  // Tabla
  // ---------------------------------------------------------------------------

  .bandeja__table-wrapper {
    background: var(--op-surface);
    border: 1px solid var(--op-border);
    border-radius: var(--op-radius-lg);
    overflow: hidden;
  }

  // Contraste con el `overflow: hidden` del wrapper de arriba (que solo
  // recorta esquinas): en móvil las columnas Estado/Acciones quedaban
  // cortadas sin forma de alcanzarlas (WCAG 1.4.10). `tabindex="0"` permite
  // desplazar el contenedor con teclado (WCAG 2.1.1).
  .bandeja-table-scroll {
    overflow-x: auto;
    // `position: relative` NO es cosmético: sin bloque contenedor propio, un
    // `position: absolute` de dentro (el `sr-only` de las cabeceras) se resuelve
    // contra el DOCUMENTO y este `overflow` no lo alcanza — desplazaba la página
    // entera hacia una franja vacía. Ver el hallazgo de los 390 px.
    position: relative;
    -webkit-overflow-scrolling: touch;

    &:focus-visible {
      outline: 2px solid var(--op-primary);
      outline-offset: -2px;
    }
  }

  .bandeja-table {
    width: 100%;
    border-collapse: collapse;
    font-size: var(--op-font-sm);

    &__th {
      padding: var(--op-space-3) var(--op-space-4);
      text-align: left;
      font-size: var(--op-font-xs);
      font-weight: var(--op-weight-bold);
      color: var(--op-text-secondary);
      background: var(--op-bg);
      border-bottom: 1px solid var(--op-border);
      white-space: nowrap;

      &--tracking {
        width: 160px;
      }
      &--dep {
        width: 160px;
      }
      &--actions {
        width: 180px;
        text-align: right;
      }
    }

    &__row {
      transition: background var(--op-transition);

      &:hover {
        background: var(--op-bg);
      }
      &--selected {
        background: var(--op-primary-light);
      }

      &:not(:last-child) .bandeja-table__td {
        border-bottom: 1px solid var(--op-border);
      }
    }

    &__td {
      padding: var(--op-space-3) var(--op-space-4);
      vertical-align: middle;
      color: var(--op-text);

      &--subject {
        max-width: 280px;
      }
      &--dep {
        max-width: 160px;
      }
      &--date {
        white-space: nowrap;
        color: var(--op-text-secondary);
      }
      &--actions {
        text-align: right;
        white-space: nowrap;
      }
    }
  }

  // Número de radicado
  .tracking-number {
    font-family: var(--op-font-family-mono);
    font-size: var(--op-font-xs);
    font-weight: var(--op-weight-medium);
    color: var(--op-primary-dark);
    background: var(--op-primary-light);
    padding: 2px var(--op-space-2);
    border-radius: var(--op-radius-sm);
    white-space: nowrap;
  }

  // Badge de tipo de radicado
  .doc-type-badge {
    display: inline-block;
    font-size: var(--op-font-xs);
    font-weight: var(--op-weight-bold);
    padding: 2px var(--op-space-2);
    border-radius: var(--op-radius-sm);
    white-space: nowrap;

    &--e {
      background: var(--op-info-bg);
      color: var(--op-info-fg);
    }
    &--s {
      background: var(--op-warning-bg);
      color: var(--op-warning-fg);
    }
    &--i {
      background: var(--op-bg);
      color: var(--op-text-secondary);
      border: 1px solid var(--op-border);
    }
  }

  // Asunto truncado
  .subject-text {
    display: block;
    overflow: hidden;
    white-space: nowrap;
    text-overflow: ellipsis;
  }

  // Botones de acción inline
  .action-btn {
    display: inline-flex;
    align-items: center;
    gap: var(--op-space-1);
    font-size: var(--op-font-xs);
    font-weight: var(--op-weight-medium);
    padding: 3px var(--op-space-2);
    border-radius: var(--op-radius-sm);
    border: 1px solid transparent;
    cursor: pointer;
    transition:
      background var(--op-transition),
      color var(--op-transition);

    &:focus-visible {
      outline: 2px solid var(--op-primary);
      outline-offset: 2px;
    }

    &:disabled {
      opacity: 0.5;
      cursor: not-allowed;
    }

    &--detail {
      background: var(--op-bg);
      color: var(--op-text-secondary);
      border-color: var(--op-border);
      margin-right: var(--op-space-1);

      &:hover:not(:disabled) {
        background: var(--op-primary-light);
        color: var(--op-primary-dark);
        border-color: var(--op-primary-light);
      }
    }

    &--advance {
      background: var(--op-primary-light);
      color: var(--op-primary-dark);
      border-color: var(--op-primary-light);

      &:hover:not(:disabled) {
        background: var(--op-primary);
        color: var(--op-surface);
      }
    }

    &--danger {
      background: transparent;
      color: var(--op-error);
      border-color: var(--op-error);

      &:hover:not(:disabled) {
        background: var(--op-error);
        color: var(--op-surface);
      }
    }
  }

  // Línea secundaria bajo el asunto: solo cuando la columna se oculta (móvil).
  .subject-ubicacion {
    display: none;
    font-size: var(--op-font-xs);
    color: var(--op-text-secondary);
  }

  // ---------------------------------------------------------------------------
  // Paginación
  // ---------------------------------------------------------------------------

  .bandeja-pagination {
    display: flex;
    align-items: center;
    justify-content: center;
    gap: var(--op-space-4);
    padding: var(--op-space-3) var(--op-space-5);
    border-top: 1px solid var(--op-border);
  }

  .pagination-btn {
    display: flex;
    align-items: center;
    justify-content: center;
    width: 32px;
    height: 32px;
    border-radius: var(--op-radius-sm);
    border: 1px solid var(--op-border);
    background: var(--op-surface);
    color: var(--op-text-secondary);
    cursor: pointer;
    transition: background var(--op-transition);

    &:hover:not(:disabled) {
      background: var(--op-bg);
      color: var(--op-text);
    }
    &:focus-visible {
      outline: 2px solid var(--op-primary);
      outline-offset: 2px;
    }
    &:disabled {
      opacity: 0.4;
      cursor: not-allowed;
    }
  }

  .pagination-info {
    font-size: var(--op-font-sm);
    color: var(--op-text-secondary);
  }

  // ---------------------------------------------------------------------------
  // Responsive
  // ---------------------------------------------------------------------------

  @media (max-width: 768px) {
    .bandeja-table {
      // Ocultar columnas menos críticas en pantallas pequeñas
      &__th--dep,
      &__td--dep {
        display: none;
      }

      .subject-ubicacion {
        display: block;
      }
    }

    .filters-form {
      flex-direction: column;
      align-items: stretch;
    }

    .filters-form__actions {
      justify-content: flex-start;
    }
  }
</style>
