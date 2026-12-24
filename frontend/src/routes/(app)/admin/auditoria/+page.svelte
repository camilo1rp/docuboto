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
  /admin/auditoria — Consulta del registro de auditoría inmutable y
  verificación de la cadena de hash (E08, ADR-008).

  Esta pantalla la usa un auditor externo: la integridad de la cadena tiene
  que ser inequívoca. Tres estados, NUNCA dos:
    - "checking"  → verificación en curso (spinner, ningún veredicto todavía)
    - "ok"        → la cadena se recalculó y es íntegra (verde)
    - "broken"    → la cadena se recalculó y está COMPROMETIDA — la fila
                     rota se señala (rojo, hallazgo grave, texto explícito)
    - "error"     → la verificación NO PUDO EJECUTARSE (red/5xx). Se muestra
                     como fallo de la comprobación, nunca como "íntegra" —
                     mentir aquí ("todo correcto" cuando en realidad no se
                     pudo comprobar nada) es exactamente el error que esta
                     pantalla tiene prohibido cometer.

  RBAC: `GET /audit` y `GET /audit/verify` exigen USUA_PERM_ADMIN a nivel de
  router (auth-service); espejo aquí, el backend siempre re-valida.

  HALLAZGO DE DOMINIO (ver +page.server.js): el listado NO filtra por
  clearance del llamante sobre `object_ref` — se muestra tal cual llega del
  backend, sin inventar un filtro de cliente que daría una falsa sensación
  de seguridad.

  Paginación: `GET /audit` SÍ pagina con `X-Total-Count` real — los filtros y
  el cambio de página se resuelven contra el servidor (`GET /api/v1/audit`),
  no localmente sobre la página visible.
-->
<script>
  import { onMount } from "svelte";
  import { setBreadcrumbs } from "$lib/stores/ui.js";
  import { formatearFechaHora } from "$lib/utils/fecha.js";
  import { permissions } from "$lib/stores/auth.js";
  import { notifyError } from "$lib/stores/notifications.js";

  import DataTable from "$lib/components/ui/DataTable.svelte";
  import Drawer from "$lib/components/ui/Drawer.svelte";
  import Button from "$lib/components/ui/Button.svelte";
  import FormField from "$lib/components/ui/FormField.svelte";
  import EmptyState from "$lib/components/ui/EmptyState.svelte";
  import Loader from "$lib/components/ui/Loader.svelte";
  import { mensajeError } from "$lib/utils/apiError.js";

  /** @type {import('./$types').PageData} */
  export let data;

  $: isAdmin = $permissions.includes("USUA_PERM_ADMIN");

  // --- Verificación de la cadena de hash ------------------------------------
  /** @type {'checking'|'ok'|'broken'|'error'} */
  let verifyState = data.verifyError ? "error" : data.verifyResult?.ok ? "ok" : "broken";
  let verifyDetail = data.verifyError ?? "";
  let brokenId = data.verifyResult?.broken_id ?? null;
  // El recuento, no solo el veredicto: `audit_log` es append-only por ley, así
  // que una rotura no se repara nunca y la pantalla la enseñaría para siempre.
  // Lo que decide qué hacer es cuántas hay y cuántos asientos SÍ verifican.
  let verifyStats = statsDe(data.verifyResult);
  let lastVerifiedAt = data.verifyError ? null : new Date();

  /** @param {any} body */
  function statsDe(body) {
    if (!body) return null;
    return {
      total: body.total ?? 0,
      verificados: body.verificados ?? 0,
      totalRoturas: body.total_roturas ?? 0,
      roturas: body.roturas ?? [],
      omitidas: body.roturas_omitidas ?? 0,
    };
  }

  async function reverify() {
    verifyState = "checking";
    verifyDetail = "";
    try {
      const res = await fetch("/api/v1/audit/verify");
      const body = await res.json().catch(() => null);
      if (res.ok && body) {
        verifyState = body.ok ? "ok" : "broken";
        brokenId = body.broken_id ?? null;
        verifyStats = statsDe(body);
        lastVerifiedAt = new Date();
      } else {
        verifyState = "error";
        verifyDetail = mensajeError(body, "No se pudo verificar la cadena de auditoría.");
      }
    } catch {
      verifyState = "error";
      verifyDetail = "No se pudo conectar al servidor para verificar la cadena.";
    }
  }

  // --- Listado filtrado y paginado (servidor) -------------------------------
  let entries = data.entries ?? [];
  let totalCount = data.totalCount ?? 0;
  const pageSize = data.pageSize ?? 20;
  let page = 1;
  let listLoading = false;
  let listError = data.loadError ?? "";

  let fAction = "";
  let fObjectType = "";
  let fObjectRef = "";
  let fActor = "";

  async function fetchEntries(targetPage = page) {
    listLoading = true;
    listError = "";
    const params = new URLSearchParams();
    if (fAction.trim()) params.set("action", fAction.trim());
    if (fObjectType.trim()) params.set("object_type", fObjectType.trim());
    if (fObjectRef.trim()) params.set("object_ref", fObjectRef.trim());
    if (fActor.trim()) params.set("actor", fActor.trim());
    params.set("page", String(targetPage));
    params.set("size", String(pageSize));

    try {
      const res = await fetch(`/api/v1/audit?${params}`);
      const body = await res.json().catch(() => []);
      if (res.ok) {
        entries = Array.isArray(body) ? body : [];
        totalCount = Number(res.headers.get("X-Total-Count") ?? entries.length);
        page = targetPage;
      } else {
        listError = mensajeError(body, "No se pudo cargar el registro de auditoría.");
        notifyError(listError);
      }
    } catch {
      listError = "No se pudo conectar al servidor de auditoría.";
      notifyError(listError);
    } finally {
      listLoading = false;
    }
  }

  function applyFilters() {
    fetchEntries(1);
  }

  function clearFilters() {
    fAction = "";
    fObjectType = "";
    fObjectRef = "";
    fActor = "";
    fetchEntries(1);
  }

  function handlePageChange(event) {
    fetchEntries(event.detail.page);
  }

  // --- Detalle de una entrada (payload/hash completos) ----------------------
  let detailDrawerOpen = false;
  let detailEntry = null;

  function openDetail(entry) {
    detailEntry = entry;
    detailDrawerOpen = true;
  }

  const columns = [
    { key: "ts", label: "Fecha" },
    { key: "service", label: "Servicio" },
    { key: "action", label: "Acción" },
    { key: "object_type", label: "Tipo de objeto" },
    { key: "object_ref", label: "Referencia" },
    { key: "actor", label: "Actor" },
  ];

  $: tableRows = entries.map((e) => ({ ...e, ts: formatearFechaHora(e.ts) }));

  onMount(() => {
    setBreadcrumbs([{ label: "Administración", href: "/admin" }, { label: "Auditoría" }]);
  });
</script>

<svelte:head>
  <title>Auditoría — Docuboto</title>
</svelte:head>

<div class="auditoria-page">
  <header class="auditoria-page__header">
    <h1 class="auditoria-page__title">Auditoría</h1>
    <p class="auditoria-page__subtitle">
      Registro de las acciones hechas en la entidad. No se puede modificar: cada asiento depende del
      anterior.
    </p>
  </header>

  {#if !isAdmin}
    <EmptyState
      icon="fas fa-lock"
      title="Sin permiso de administración"
      description="Su usuario no tiene el permiso de administración necesario para consultar la auditoría."
    />
  {:else}
    <!-- Panel de integridad: el hallazgo más grave que puede reportar esta
         pantalla es que la cadena esté rota — se comunica sin ambigüedad,
         separado de cualquier otro estado de carga/error de la tabla. -->
    <section
      class="integrity-panel integrity-panel--{verifyState}"
      aria-live="polite"
      aria-atomic="true"
    >
      <div class="integrity-panel__icon" aria-hidden="true">
        {#if verifyState === "checking"}
          <Loader size="sm" />
        {:else if verifyState === "ok"}
          <i class="fas fa-shield-halved"></i>
        {:else if verifyState === "broken"}
          <i class="fas fa-triangle-exclamation"></i>
        {:else}
          <i class="fas fa-circle-question"></i>
        {/if}
      </div>
      <div class="integrity-panel__body">
        {#if verifyState === "checking"}
          <p class="integrity-panel__title">Verificando la cadena de hash…</p>
          <p class="integrity-panel__desc">
            Recalculando sobre el registro completo de la entidad.
          </p>
        {:else if verifyState === "ok"}
          <p class="integrity-panel__title">Cadena de auditoría íntegra</p>
          <p class="integrity-panel__desc">
            La cadena de hash se recalculó y coincide extremo a extremo con lo almacenado{#if verifyStats?.total}
              — <strong>{verifyStats.total.toLocaleString("es-CO")}</strong> asientos verificados{/if}.
            {#if lastVerifiedAt}Última verificación: {lastVerifiedAt.toLocaleString("es-CO")}.{/if}
          </p>
        {:else if verifyState === "broken"}
          <p class="integrity-panel__title">
            CADENA DE AUDITORÍA COMPROMETIDA — posible manipulación del registro legal
          </p>
          <p class="integrity-panel__desc">
            El recálculo NO coincide en
            <strong>{(verifyStats?.totalRoturas ?? 1).toLocaleString("es-CO")}</strong>
            {(verifyStats?.totalRoturas ?? 1) === 1 ? "asiento" : "asientos"}{brokenId !== null
              ? `, el primero con id ${brokenId}`
              : ""}. Esto indica que uno o más registros de auditoría fueron alterados o eliminados
            fuera del único punto de escritura permitido. Trátese como un incidente e investigue
            cada uno.
          </p>
          {#if verifyStats}
            <!--
              Lo que la entidad SÍ puede demostrar. El registro es append-only por
              ley: una rotura no se puede reparar, así que este aviso no se apaga
              nunca. Presentar solo el veredicto convertía la verificación en una
              alarma permanente que se aprende a ignorar —y entonces una rotura
              NUEVA se lee igual que la vieja— y además decía menos de lo que hay:
              los asientos verificados siguen siendo prueba.
            -->
            <p class="integrity-panel__desc">
              Del total de <strong>{verifyStats.total.toLocaleString("es-CO")}</strong> asientos,
              <strong>{verifyStats.verificados.toLocaleString("es-CO")}</strong> recalculan correctamente.
              Un asiento roto NO invalida a los demás: cada uno se comprueba contra su predecesor tal
              y como está escrito.
            </p>
            {#if verifyStats.roturas.length > 0}
              <p class="integrity-panel__desc">
                Asientos con discrepancia:
                {#each verifyStats.roturas as r, i}<code>{r.id}</code>&nbsp;<span
                    class="integrity-panel__motivo">({r.motivo})</span
                  >{i < verifyStats.roturas.length - 1
                    ? ", "
                    : ""}{/each}{#if verifyStats.omitidas > 0}
                  y {verifyStats.omitidas.toLocaleString("es-CO")} más sin enumerar{/if}.
              </p>
            {/if}
          {/if}
        {:else}
          <p class="integrity-panel__title">No se pudo verificar la cadena</p>
          <p class="integrity-panel__desc">
            La comprobación no se ejecutó ({verifyDetail || "fallo de conexión"}) — esto NO
            significa que la cadena esté íntegra, significa que todavía no se sabe. Reintente la
            verificación antes de dar por buena la integridad del registro.
          </p>
        {/if}
      </div>
      <div class="integrity-panel__action">
        <Button
          variant="secondary"
          size="sm"
          icon="fas fa-rotate"
          disabled={verifyState === "checking"}
          on:click={reverify}
        >
          Reverificar cadena
        </Button>
      </div>
    </section>

    <!-- Filtros del listado (contra el servidor, no locales) -->
    <form class="auditoria-filters" on:submit|preventDefault={applyFilters}>
      <FormField
        id="audit-action"
        label="Acción"
        bind:value={fAction}
        placeholder="p. ej. radicado.creado"
      />
      <FormField
        id="audit-object-type"
        label="Tipo de objeto"
        bind:value={fObjectType}
        placeholder="p. ej. radicado"
      />
      <FormField
        id="audit-object-ref"
        label="Referencia"
        bind:value={fObjectRef}
        placeholder="ID del objeto"
      />
      <FormField id="audit-actor" label="Actor" bind:value={fActor} placeholder="ID de usuario" />
      <div class="auditoria-filters__actions">
        <Button type="submit" icon="fas fa-filter" loading={listLoading}>Filtrar</Button>
        <Button type="button" variant="ghost" on:click={clearFilters}>Limpiar</Button>
      </div>
    </form>

    {#if listError}
      <div class="auditoria-page__error" role="alert">
        <i class="fas fa-exclamation-triangle" aria-hidden="true"></i>
        {listError}
      </div>
    {/if}

    {#if entries.length === 0 && !listLoading && !listError}
      <EmptyState
        icon="fas fa-clipboard-list"
        title="Sin entradas de auditoría"
        description="No hay registros que coincidan con los filtros seleccionados."
      />
    {:else}
      <DataTable
        {columns}
        rows={tableRows}
        {totalCount}
        {page}
        {pageSize}
        loading={listLoading}
        caption="Registro de auditoría"
        on:pageChange={handlePageChange}
      >
        <svelte:fragment slot="row" let:row>
          <td>{row.ts}</td>
          <td>{row.service}</td>
          <td>{row.action}</td>
          <td>{row.object_type}</td>
          <td>{row.object_ref ?? "—"}</td>
          <td>{row.actor ?? "—"}</td>
          <td>
            <Button variant="ghost" size="sm" icon="fas fa-eye" on:click={() => openDetail(row)}>
              Detalle
            </Button>
          </td>
        </svelte:fragment>
      </DataTable>
    {/if}
  {/if}
</div>

<Drawer
  open={detailDrawerOpen}
  title={detailEntry ? `Entrada #${detailEntry.id}` : "Detalle"}
  on:close={() => (detailDrawerOpen = false)}
>
  {#if detailEntry}
    <dl class="detail-list">
      <dt>Fecha</dt>
      <dd>{formatearFechaHora(detailEntry.ts)}</dd>
      <dt>Servicio</dt>
      <dd>{detailEntry.service}</dd>
      <dt>Canal</dt>
      <dd>{detailEntry.canal}</dd>
      <dt>Acción</dt>
      <dd>{detailEntry.action}</dd>
      <dt>Tipo de objeto</dt>
      <dd>{detailEntry.object_type}</dd>
      <dt>Referencia</dt>
      <dd>{detailEntry.object_ref ?? "—"}</dd>
      <dt>Actor</dt>
      <dd>{detailEntry.actor ?? "—"}</dd>
      <dt>Hash</dt>
      <dd class="detail-list__mono">{detailEntry.hash}</dd>
      <dt>Payload</dt>
      <dd>
        <pre class="detail-list__payload">{JSON.stringify(detailEntry.payload, null, 2)}</pre>
      </dd>
    </dl>
  {/if}
</Drawer>

<style lang="scss">
  .auditoria-page {
    display: flex;
    flex-direction: column;
    gap: var(--op-space-4);

    &__header {
      display: flex;
      flex-direction: column;
      gap: var(--op-space-1);
    }

    &__title {
      font-weight: var(--op-weight-bold);
      color: var(--op-text);
      margin: 0;
    }

    &__subtitle {
      color: var(--op-text-secondary);
      margin: 0;

      code {
        background: var(--op-bg);
        padding: 0 4px;
        border-radius: var(--op-radius-sm);
      }
    }

    &__error {
      display: flex;
      align-items: center;
      gap: var(--op-space-2);
      padding: var(--op-space-3);
      border-radius: var(--op-radius);
      background: var(--op-error-bg);
      color: var(--op-error-fg);
    }
  }

  .integrity-panel {
    display: flex;
    align-items: flex-start;
    gap: var(--op-space-3);
    padding: var(--op-space-4);
    border-radius: var(--op-radius);
    border: 1px solid var(--op-border);

    &__icon {
      font-size: 1.5rem;
      flex-shrink: 0;
      margin-top: 2px;
    }

    &__body {
      flex: 1;
      min-width: 0;
    }

    &__title {
      font-weight: var(--op-weight-bold);
      margin: 0 0 var(--op-space-1);
    }

    &__desc {
      margin: 0;
      color: var(--op-text-secondary);

      + .integrity-panel__desc {
        margin-top: var(--op-space-2);
      }
    }

    &__motivo {
      color: var(--op-text-secondary);
      font-size: var(--op-font-sm);
    }

    &__action {
      flex-shrink: 0;
    }

    &--checking {
      background: var(--op-bg);
      border-color: var(--op-border);

      .integrity-panel__icon {
        color: var(--op-text-secondary);
      }
    }

    &--ok {
      background: var(--op-success-bg);
      border-color: var(--op-success);

      .integrity-panel__icon {
        color: var(--op-success);
      }
      .integrity-panel__title {
        color: var(--op-success-fg);
      }
    }

    &--broken {
      background: var(--op-error-bg);
      border-color: var(--op-error);

      .integrity-panel__icon {
        color: var(--op-error);
      }
      .integrity-panel__title {
        color: var(--op-error-fg);
      }
    }

    &--error {
      background: var(--op-warning-bg);
      border-color: var(--op-warning);

      .integrity-panel__icon {
        color: var(--op-warning);
      }
      .integrity-panel__title {
        color: var(--op-warning-fg);
      }
    }
  }

  .auditoria-filters {
    display: flex;
    flex-wrap: wrap;
    align-items: flex-end;
    gap: var(--op-space-3);
    padding: var(--op-space-4);
    border: 1px solid var(--op-border);
    border-radius: var(--op-radius);
    background: var(--op-surface);

    &__actions {
      display: flex;
      gap: var(--op-space-2);
      padding-bottom: 2px;
    }
  }

  .detail-list {
    display: grid;
    grid-template-columns: auto 1fr;
    gap: var(--op-space-2) var(--op-space-3);
    margin: 0;

    dt {
      color: var(--op-text-secondary);
      font-size: var(--op-font-sm);
    }

    dd {
      margin: 0;
      color: var(--op-text);
      word-break: break-word;
    }

    &__mono {
      font-family: var(--op-font-family-mono);
      font-size: var(--op-font-xs);
    }

    &__payload {
      background: var(--op-bg);
      border: 1px solid var(--op-border);
      border-radius: var(--op-radius-sm);
      padding: var(--op-space-2);
      font-size: var(--op-font-xs);
      overflow-x: auto;
      // `position: relative` NO es cosmético: sin bloque contenedor propio, un
      // `position: absolute` de dentro (el `sr-only` de las cabeceras) se resuelve
      // contra el DOCUMENTO y este `overflow` no lo alcanza — desplazaba la página
      // entera hacia una franja vacía. Ver el hallazgo de los 390 px.
      position: relative;
      white-space: pre-wrap;
      word-break: break-word;
    }
  }
</style>
