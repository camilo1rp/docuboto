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
  Una serie de la TRD (o agrupación de la TVD) convalidada, en su versión vigente
  (ADR-055): su procedencia, su retención, sus productoras, sus tipos documentales
  y sus subseries. Sin sesión.
-->
<script>
  import { formatearFecha } from "$lib/utils/fecha.js";
  import { dispositionLabel, yearsText } from "$lib/utils/publicInstruments.js";

  /** @type {import('./$types').PageData} */
  export let data;

  $: s = data.serie;
  $: esTvd = s.instrument_type === "TVD";
  $: unidad = esTvd ? "agrupación" : "serie";
  $: tituloInstrumento = esTvd ? "Tabla de valoración documental" : "Tabla de retención documental";
</script>

<svelte:head>
  <title>{s.code} {s.name}</title>
</svelte:head>

<main class="serie">
  <p><a href="/instrumentos">← Todos los instrumentos publicados</a></p>
  <p class="serie__instrumento">{tituloInstrumento} ({s.instrument_type})</p>
  <h1>{s.code} — {s.name}</h1>
  {#if s.description}
    <p class="serie__descripcion">{s.description}</p>
  {/if}

  <dl class="serie__ficha">
    <dt>Versión</dt>
    <dd>{s.version}</dd>
    <dt>Acto administrativo</dt>
    <dd>{s.administrative_act ?? "—"}</dd>
    <dt>Convalidada</dt>
    <dd>{formatearFecha(s.convalidated_on)}</dd>
    <dt>Instancia que convalidó</dt>
    <dd>{s.convalidating_body ?? "—"}</dd>
    <dt>Vigente desde</dt>
    <dd>{formatearFecha(s.valid_from)}</dd>
    {#if s.published_on}
      <dt>Publicada</dt>
      <dd>{formatearFecha(s.published_on)}</dd>
    {/if}
    <dt>Archivo de gestión</dt>
    <dd>{yearsText(s.management_years)}</dd>
    <dt>Archivo central</dt>
    <dd>{yearsText(s.central_years)}</dd>
    <dt>Disposición final</dt>
    <dd>{dispositionLabel(s.disposition)}</dd>
    {#if esTvd}
      <dt>Fondo</dt>
      <dd>{s.fonds_name ?? "—"}</dd>
      <dt>Fechas extremas</dt>
      <dd>{formatearFecha(s.earliest_date)} a {formatearFecha(s.latest_date)}</dd>
    {/if}
    {#if s.producers?.length}
      <dt>Dependencia productora</dt>
      <dd>{s.producers.map((p) => `${p.code} ${p.name}`).join("; ")}</dd>
    {/if}
  </dl>

  {#if s.document_types?.length}
    <h2>Tipos documentales</h2>
    <ul>
      {#each s.document_types as t (t.code)}
        <li><code>{t.code}</code> {t.name}</li>
      {/each}
    </ul>
  {/if}

  <h2>Subseries</h2>
  {#if s.subseries?.length}
    <!-- svelte-ignore a11y-no-noninteractive-tabindex -->
    <div
      class="serie__tabla op-table-scroll"
      tabindex="0"
      role="region"
      aria-label={`Subseries de la ${unidad} ${s.code}`}
    >
      <table>
        <caption class="sr-only">Subseries de la {unidad} {s.code}</caption>
        <thead>
          <tr>
            <th scope="col">Código</th>
            <th scope="col">Nombre</th>
            <th scope="col">Archivo de gestión</th>
            <th scope="col">Archivo central</th>
            <th scope="col">Disposición final</th>
            <th scope="col">Tipos documentales</th>
          </tr>
        </thead>
        <tbody>
          {#each s.subseries as sub (sub.code)}
            <tr>
              <th scope="row"><code>{sub.code}</code></th>
              <td>
                {sub.name}{#if sub.description}<br /><span class="serie__nota"
                    >{sub.description}</span
                  >{/if}
              </td>
              <td>{yearsText(sub.management_years)}</td>
              <td>{yearsText(sub.central_years)}</td>
              <td>{dispositionLabel(sub.disposition)}</td>
              <td
                >{sub.document_types?.length
                  ? sub.document_types.map((t) => t.name).join("; ")
                  : "—"}</td
              >
            </tr>
          {/each}
        </tbody>
      </table>
    </div>
  {:else}
    <p class="serie__nota">Esta {unidad} no tiene subseries vigentes.</p>
  {/if}
</main>

<style lang="scss">
  .serie {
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

  .serie__instrumento,
  .serie__nota {
    color: var(--op-text-secondary);
  }

  .serie__descripcion {
    margin-bottom: var(--op-space-4);
  }

  .serie__ficha {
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

  .serie__tabla {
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
