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
  El Plan Institucional de Archivos (PINAR) vigente (Decreto 1080 de 2015,
  art. 2.8.2.5.8; ADR-055). La app ya recorta lo que no se publica: ni quién lo
  aprobó, ni el responsable, el recurso o el seguimiento de cada proyecto.
-->
<script>
  import { formatearFecha } from "$lib/utils/fecha.js";
  import {
    PINAR_REF_LABELS,
    PINAR_STATUS_LABELS,
    PROJECT_STATUS_LABELS,
  } from "$lib/utils/publicInstruments.js";

  /** @type {import('./$types').PageData} */
  export let data;

  $: p = data.pinar;
  $: objetivos = [...(p.objectives ?? [])].sort((a, b) => a.order - b.order);
</script>

<svelte:head>
  <title>Plan Institucional de Archivos (PINAR)</title>
</svelte:head>

<main class="pinar">
  <p><a href="/instrumentos">← Todos los instrumentos publicados</a></p>
  <h1>Plan Institucional de Archivos (PINAR)</h1>

  <dl class="pinar__ficha">
    <dt>Estado</dt>
    <dd>{PINAR_STATUS_LABELS[p.status] ?? p.status}</dd>
    <dt>Versión</dt>
    <dd>{p.version}</dd>
    <dt>Vigencia</dt>
    <dd>{formatearFecha(p.valid_from)} a {formatearFecha(p.valid_to)}</dd>
    <dt>Acto administrativo</dt>
    <dd>{p.administrative_act ?? "—"}</dd>
    <dt>Aprobado</dt>
    <dd>{formatearFecha(p.approved_at)}</dd>
  </dl>

  {#if p.vision}
    <h2>Visión estratégica</h2>
    <p class="pinar__vision">{p.vision}</p>
  {/if}

  <h2>Objetivos</h2>
  {#if objetivos.length}
    <ol class="pinar__objetivos">
      {#each objetivos as o, i (i)}
        <li>{o.description}</li>
      {/each}
    </ol>
  {:else}
    <p class="pinar__nota">El plan no declara objetivos.</p>
  {/if}

  <h2>Planes y proyectos</h2>
  {#if p.projects?.length}
    <!-- svelte-ignore a11y-no-noninteractive-tabindex -->
    <div
      class="pinar__tabla op-table-scroll"
      tabindex="0"
      role="region"
      aria-label="Planes y proyectos del PINAR"
    >
      <table>
        <caption class="sr-only">Planes y proyectos del PINAR</caption>
        <thead>
          <tr>
            <th scope="col">Proyecto</th>
            <th scope="col">Objetivo</th>
            <th scope="col">Meta</th>
            <th scope="col">Indicador</th>
            <th scope="col">Inicio</th>
            <th scope="col">Fin</th>
            <th scope="col">Estado</th>
            <th scope="col">Avance</th>
          </tr>
        </thead>
        <tbody>
          {#each p.projects as pr, i (i)}
            <tr>
              <th scope="row">{pr.name}</th>
              <td>{pr.objective ?? "—"}</td>
              <td>{pr.goal ?? "—"}</td>
              <td>{pr.indicator ?? "—"}</td>
              <td>{formatearFecha(pr.start_date)}</td>
              <td>{formatearFecha(pr.end_date)}</td>
              <td>{PROJECT_STATUS_LABELS[pr.status] ?? pr.status}</td>
              <td>{pr.progress_pct} %</td>
            </tr>
          {/each}
        </tbody>
      </table>
    </div>
  {:else}
    <p class="pinar__nota">El plan no declara proyectos.</p>
  {/if}

  {#if p.instruments?.length}
    <h2>Instrumentos relacionados</h2>
    <ul>
      {#each p.instruments as ref, i (i)}
        <li>
          <strong>{PINAR_REF_LABELS[ref.kind] ?? ref.kind}:</strong>
          {ref.ref}{#if ref.description}. {ref.description}{/if}
        </li>
      {/each}
    </ul>
  {/if}
</main>

<style lang="scss">
  .pinar {
    max-width: var(--op-content-max);
    margin: 0 auto;
    padding: var(--op-space-6) var(--op-space-4);

    a {
      color: var(--op-primary-dark);
      text-decoration: underline;
    }

    h2 {
      margin-top: var(--op-space-6);
      margin-bottom: var(--op-space-2);
    }
  }

  .pinar__ficha {
    display: grid;
    grid-template-columns: max-content 1fr;
    gap: var(--op-space-2) var(--op-space-4);

    dt {
      font-weight: 600;
    }

    dd {
      margin: 0;
    }
  }

  .pinar__objetivos {
    padding-left: var(--op-space-6);
  }

  .pinar__vision {
    white-space: pre-line;
  }

  .pinar__nota {
    color: var(--op-text-secondary);
  }

  .pinar__tabla {
    border: 1px solid var(--op-border);
    border-radius: var(--op-radius);
    background: var(--op-surface);

    table {
      width: 100%;
      border-collapse: collapse;
    }

    th,
    td {
      padding: var(--op-space-2) var(--op-space-3);
      text-align: left;
      vertical-align: top;
      border-bottom: 1px solid var(--op-border);
    }

    thead th {
      background: var(--op-bg);
      color: var(--op-text-secondary);
      font-size: var(--op-font-sm);
      white-space: nowrap;
    }
  }
</style>
