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
  import { createEventDispatcher, onMount } from "svelte";
  import { userId } from "$lib/stores/auth.js";
  import { admiteAnulacion } from "$lib/utils/anulacion.js";
  import { formatearFecha } from "$lib/utils/fecha.js";
  import {
    RADICADO_TIPO_LABEL,
    RADICADO_ESTADO_LABEL,
    RADICADO_ESTADO_CHIP,
  } from "$lib/utils/radicado.js";
  import {
    contarPorVence,
    FILTROS_VENCE,
    hoyEnColombia,
    limiteDeProntoGuardado,
  } from "$lib/utils/listaBandeja.js";
  import { plazoVigente, SEMAFORO } from "$lib/utils/semaforo.js";
  import { ubicacionActual, ubicacionTexto } from "$lib/utils/ubicacionRadicado.js";
  import Button from "$lib/components/ui/Button.svelte";
  import EmptyState from "$lib/components/ui/EmptyState.svelte";
  import FormField from "$lib/components/ui/FormField.svelte";
  import Loader from "$lib/components/ui/Loader.svelte";
  import SemaforoChip from "$lib/components/ui/SemaforoChip.svelte";
  import StatusChip from "$lib/components/ui/StatusChip.svelte";

  /** @type {import('$lib/types/api.js').DocumentResponse[]} */
  export let documents = [];
  export let loading = false;
  /** Error de la carga inicial (SSR). @type {string|null|undefined} */
  export let loadError = "";
  export let filterDocType = "";
  export let filterStatus = "";
  /** Filtro rápido puesto. @type {import('$lib/utils/listaBandeja.js').FiltroVence} */
  export let filterVence = "";
  export let currentPage = 1;
  export let totalPages = 1;
  /** Radicados de la consulta actual. @type {number|null} */
  export let total = null;
  /** Radicado abierto en el detalle. @type {string|null} */
  export let seleccionado = null;
  export let canAnular = false;
  export let ocupado = false;

  const dispatch = createEventDispatcher();

  /** Radicados por filtro rápido. Un filtro sin número es que no se pudo contar. */
  /** @type {Record<string, number>} */
  let conteos = {};
  const pedir = (/** @type {string} */ ruta) => fetch(`/api/v1${ruta}`);

  /**
   * Los números cuestan una consulta cada uno y la cuota es por persona: se piden al
   * entrar y cuando cambian el tipo o los radicados, no en cada filtro rápido.
   * @param {{ docType?: string, todos?: number|null }} [f] `todos`: si ya se conoce
   */
  export async function contar({ docType = filterDocType, todos = null } = {}) {
    try {
      const hoy = hoyEnColombia();
      const limitePronto = await limiteDeProntoGuardado(pedir, hoy, $userId);
      conteos = await contarPorVence(pedir, { docType, hoy, limitePronto, todos });
    } catch {
      conteos = {};
    }
  }
  onMount(() => {
    // Sin estado ni vencimiento elegidos, el total de la lista ya es el de «Todos».
    contar({ todos: filterStatus || filterVence || loadError ? null : total });
  });

  const colorBarra = (/** @type {import('$lib/types/api.js').DocumentResponse} */ doc) =>
    SEMAFORO[plazoVigente(doc)?.status ?? "none"]?.barra ?? SEMAFORO.none.barra;
</script>

<section class="bandeja__filters" aria-label="Filtros de la bandeja">
  <div class="filtros-vence" role="group" aria-label="Por vencimiento">
    {#each FILTROS_VENCE as { valor, etiqueta } (valor)}
      <button
        type="button"
        class="filtros-vence__boton"
        class:filtros-vence__boton--puesto={filterVence === valor}
        aria-pressed={filterVence === valor}
        disabled={loading}
        on:click={() => dispatch("vence", valor)}
      >
        {etiqueta}
        {#if conteos[valor] !== undefined}
          <span class="filtros-vence__n">{conteos[valor].toLocaleString("es-CO")}</span>
        {/if}
      </button>
    {/each}
  </div>
  <form
    class="filters-form"
    on:submit|preventDefault={() => {
      dispatch("filtrar");
      contar();
    }}
    role="search"
    aria-label="Filtrar radicados"
  >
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
        { value: "", label: "Abiertos" },
        { value: "registered", label: "Radicado" },
        { value: "distributed", label: "Distribuido" },
        { value: "in_progress", label: "En trámite" },
        { value: "closed", label: "Cerrado" },
        { value: "anulado", label: "Anulado" },
        { value: "todos", label: "Todos los estados" },
      ]}
    />
    <Button type="submit" variant="secondary" size="sm">Filtrar</Button>
    {#if filterDocType || filterStatus || filterVence}
      <Button
        type="button"
        variant="ghost"
        size="sm"
        on:click={() => {
          dispatch("limpiar");
          contar({ docType: "" });
        }}>Limpiar</Button
      >
    {/if}
  </form>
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
        description={filterVence
          ? "No hay radicados abiertos con ese vencimiento."
          : "No hay radicados que coincidan con los filtros aplicados."}
      >
        {#if filterDocType || filterStatus || filterVence}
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
              <th scope="col" class="bandeja-table__th">Asunto</th>
              <th scope="col" class="bandeja-table__th bandeja-table__th--dep">Ubicación actual</th>
              <th scope="col" class="bandeja-table__th">Vence</th>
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
                style="--barra: {colorBarra(doc)}"
              >
                <td class="bandeja-table__td bandeja-table__td--tracking">
                  <span class="tracking-number">{doc.tracking_number}</span>
                  <span class="fila-secundaria">
                    {RADICADO_TIPO_LABEL[doc.doc_type] ?? doc.doc_type} ·
                    <time datetime={doc.registered_at}>{formatearFecha(doc.registered_at)}</time>
                  </span>
                </td>
                <td class="bandeja-table__td bandeja-table__td--subject">
                  <span class="subject-text" title={doc.subject}>{doc.subject}</span>
                  <span class="fila-secundaria">
                    <StatusChip
                      status={RADICADO_ESTADO_CHIP[doc.status] ?? "neutral"}
                      label={RADICADO_ESTADO_LABEL[doc.status] ?? doc.status}
                      dot={true}
                    />
                    <!-- A <=768px la columna «Ubicación actual» se oculta: sube aquí. -->
                    {#if ubicacionActual(doc)}
                      <span class="subject-ubicacion" data-testid="fila-ubicacion-movil"
                        >En {ubicacionActual(doc)}</span
                      >
                    {/if}
                  </span>
                </td>
                <td class="bandeja-table__td bandeja-table__td--dep">
                  <span class="dos-lineas" title={ubicacionTexto(doc)}>{ubicacionTexto(doc)}</span>
                </td>
                <td class="bandeja-table__td bandeja-table__td--vence">
                  {#if doc.due_date}
                    <SemaforoChip deadline={plazoVigente(doc)} />
                    <span class="fila-secundaria">
                      <time datetime={doc.due_date}
                        >{formatearFecha(doc.due_date, { estilo: "medio" })}</time
                      >
                    </span>
                  {:else}
                    <span class="fila-secundaria">Sin plazo</span>
                  {/if}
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
                      title="Solicitar anulación"
                      aria-label="Solicitar anulación del radicado {doc.tracking_number}"
                      disabled={ocupado}
                      on:click={() => dispatch("anular", doc)}
                    >
                      <i class="fas fa-ban" aria-hidden="true"></i>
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
  <p class="filters-note">
    Para buscar por fecha, dependencia o texto use la
    <a href="/busqueda" class="filters-note__link">Búsqueda</a>.
  </p>
{/if}

<style lang="scss">
  .bandeja__filters {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    justify-content: space-between;
    gap: var(--op-space-2) var(--op-space-4);
  }

  .filtros-vence {
    display: flex;
    flex-wrap: wrap;
    gap: var(--op-space-1);

    &__boton {
      display: inline-flex;
      align-items: center;
      gap: var(--op-space-1);
      min-height: 32px;
      padding: 0 var(--op-space-3);
      border: 1px solid var(--op-border);
      border-radius: var(--op-radius-sm);
      background: var(--op-surface);
      color: var(--op-text-secondary);
      font: inherit;
      font-size: var(--op-font-xs);
      font-weight: var(--op-weight-medium);
      cursor: pointer;

      @media (pointer: coarse) {
        min-height: 44px;
      }
      &:hover {
        color: var(--op-text);
      }
      &:focus-visible {
        outline: 2px solid var(--op-primary);
        outline-offset: 2px;
      }
      &--puesto {
        border-color: var(--op-primary);
        background: var(--op-primary-light);
        color: var(--op-primary-dark);
      }
    }

    &__n {
      font-variant-numeric: tabular-nums;
      font-weight: var(--op-weight-bold);
    }
  }

  .filters-form {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: var(--op-space-2);

    // La etiqueta al lado del control: arriba se come una fila de radicados.
    :global(.op-field) {
      display: flex;
      flex-direction: row;
      align-items: center;
      gap: var(--op-space-1);
      margin: 0;
    }
    :global(.op-field__error) {
      display: none;
    }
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
      padding: var(--op-space-2) var(--op-space-3);
      text-align: left;
      font-size: var(--op-font-xs);
      font-weight: var(--op-weight-bold);
      color: var(--op-text-secondary);
      background: var(--op-bg);
      border-bottom: 1px solid var(--op-border);
      white-space: nowrap;

      &--actions {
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

    // Dos líneas en 56 px (UI-42): caben nueve radicados a 1366×768.
    &__td {
      height: 56px;
      padding: var(--op-space-1) var(--op-space-3);
      vertical-align: middle;
      color: var(--op-text);

      &--tracking {
        box-shadow: inset 6px 0 0 var(--barra);
        padding-left: var(--op-space-4);
        white-space: nowrap;
      }
      &--subject {
        width: 100%;
        max-width: 0;
      }
      &--dep {
        min-width: 130px;
        max-width: 160px;
      }
      &--vence,
      &--actions {
        white-space: nowrap;
      }
      &--actions {
        text-align: right;
      }
    }
  }

  .fila-secundaria {
    display: flex;
    align-items: center;
    gap: var(--op-space-1);
    margin-top: 2px;
    font-size: var(--op-font-xs);
    line-height: 1.3;
    color: var(--op-text-secondary);
  }

  .dos-lineas {
    display: -webkit-box;
    -webkit-box-orient: vertical;
    -webkit-line-clamp: 2;
    line-clamp: 2;
    overflow: hidden;
    line-height: 1.3;
  }

  // Número de radicado
  .tracking-number {
    font-family: var(--op-font-family-mono);
    font-size: var(--op-font-xs);
    font-weight: var(--op-weight-medium);
    color: var(--op-primary-dark);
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

    .bandeja-table__td--subject {
      min-width: 180px;
    }
  }
</style>
