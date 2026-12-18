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
  La tabla de control de acceso (TCA) vigente (ADR-055 §2): la categoría de acceso que
  la entidad declara para cada serie que rige, con la causal de la Ley 1712 de 2014 y la
  norma que la sustenta. Es la política declarada de la serie: cada documento puede
  tener su propia clasificación.
-->
<script>
  import { ACCESS_CATEGORY_LABELS, termText } from "$lib/utils/publicInstruments.js";

  /** @type {import('./$types').PageData} */
  export let data;

  $: entradas = data.tca.entries ?? [];
</script>

<svelte:head>
  <title>Tabla de control de acceso (TCA)</title>
</svelte:head>

<main class="tca">
  <p><a href="/instrumentos">← Todos los instrumentos publicados</a></p>
  <h1>Tabla de control de acceso (TCA)</h1>
  <p class="tca__intro">
    Para cada serie documental vigente, la categoría de acceso que la entidad declara: información
    pública, clasificada (artículo 18 de la Ley 1712 de 2014) o reservada (artículo 19, con un plazo
    de hasta 15 años). Un documento concreto puede tener su propia clasificación.
  </p>

  <!-- svelte-ignore a11y-no-noninteractive-tabindex -->
  <div
    class="tca__tabla op-table-scroll"
    tabindex="0"
    role="region"
    aria-label="Tabla de control de acceso"
  >
    <table>
      <caption class="sr-only">Tabla de control de acceso</caption>
      <thead>
        <tr>
          <th scope="col">Código</th>
          <th scope="col">Serie o subserie</th>
          <th scope="col">Categoría</th>
          <th scope="col">Causal</th>
          <th scope="col">Fundamento legal</th>
          <th scope="col">Plazo de reserva</th>
        </tr>
      </thead>
      <tbody>
        {#each entradas as e (`${e.instrument_type}-${e.code}`)}
          <tr>
            <th scope="row"><code>{e.code}</code></th>
            <td>
              {e.name}{#if e.parent_code}<br /><span class="tca__nota"
                  >Subserie de {e.parent_code}</span
                >{/if}
            </td>
            <td>{ACCESS_CATEGORY_LABELS[e.access_category] ?? e.access_category}</td>
            <td>
              {#if e.cause}{e.cause.article}, literal {e.cause.literal}: {e.cause
                  .description}{:else}—{/if}
            </td>
            <td>{e.legal_norm ?? "—"}</td>
            <td>{termText(e.reserve_term_months)}</td>
          </tr>
        {/each}
      </tbody>
    </table>
  </div>
</main>

<style lang="scss">
  .tca {
    max-width: var(--op-content-max);
    margin: 0 auto;
    padding: var(--op-space-6) var(--op-space-4);

    a {
      color: var(--op-primary-dark);
      text-decoration: underline;
    }
  }

  .tca__intro {
    margin-bottom: var(--op-space-4);
  }

  .tca__nota {
    color: var(--op-text-secondary);
  }

  .tca__tabla {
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
