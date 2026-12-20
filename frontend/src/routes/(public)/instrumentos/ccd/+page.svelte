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
  El cuadro de clasificación documental publicado (Ley 1712 de 2014, art. 13).

  Es el mismo cuadro que ve quien administra la TRD, según lo convalidado y sin
  borradores; la app le quita los avisos internos. Se aplana con `aplanarCuadro`,
  el mismo de la pestaña «Cuadro» de /admin/trd.
-->
<script>
  import { aplanarCuadro } from "$lib/utils/cuadro.js";
  import { dispositionLabel, downloadPath, yearsText } from "$lib/utils/publicInstruments.js";

  /** @type {import('./$types').PageData} */
  export let data;

  $: cuadro = data.cuadro;
  $: filas = aplanarCuadro(cuadro?.secciones ?? []);
  $: sinUbicar = cuadro?.sin_seccion ?? [];

  /** @type {Record<string, string>} */
  const NIVEL = {
    seccion: "Sección",
    subseccion: "Subsección",
    serie: "Serie",
    subserie: "Subserie",
  };

  /** @param {import('$lib/utils/cuadro.js').FilaCuadro} f */
  const esDependencia = (f) => f.kind === "seccion" || f.kind === "subseccion";
</script>

<svelte:head>
  <title>Cuadro de clasificación documental</title>
</svelte:head>

<main class="ccd">
  <p><a href="/instrumentos">← Todos los instrumentos publicados</a></p>
  <h1>Cuadro de clasificación documental</h1>
  <p class="ccd__intro">
    La estructura con que la entidad organiza sus archivos: cada dependencia (sección o subsección)
    con las series y subseries documentales que produce, según la tabla de retención documental
    convalidada.
  </p>

  <p class="ccd__fondo">
    <strong>Fondo:</strong>
    {cuadro.fondo?.nombre ?? "Sin nombre configurado"}{cuadro.fondo?.sigla
      ? ` (${cuadro.fondo.sigla})`
      : ""}
  </p>

  <ul class="ccd__acciones">
    <li>
      <a href={downloadPath(data.tenantPortal, "/ccd.csv")} download>
        <i class="fas fa-file-csv" aria-hidden="true"></i>
        Descargar en CSV
      </a>
    </li>
    <li>
      <a href={downloadPath(data.tenantPortal, "/ccd.xml")} download>
        <i class="fas fa-file-code" aria-hidden="true"></i>
        Descargar en XML
      </a>
    </li>
  </ul>

  <!-- svelte-ignore a11y-no-noninteractive-tabindex -->
  <div
    class="ccd__tabla op-table-scroll"
    tabindex="0"
    role="region"
    aria-label="Cuadro de clasificación documental"
  >
    <table>
      <caption class="sr-only">Cuadro de clasificación documental</caption>
      <thead>
        <tr>
          <th scope="col">Nivel</th>
          <th scope="col">Código</th>
          <th scope="col">Nombre</th>
          <th scope="col">Archivo de gestión</th>
          <th scope="col">Archivo central</th>
          <th scope="col">Disposición final</th>
        </tr>
      </thead>
      <tbody>
        {#each filas as f (f.key)}
          <tr class="ccd__fila ccd__fila--{f.kind}">
            <td>{NIVEL[f.kind]}</td>
            <td><code>{esDependencia(f) ? f.dato.codigo : f.dato.code}</code></td>
            <td><span class="ccd__sangria" style="--depth: {f.depth}">{f.etiqueta}</span></td>
            <td>{esDependencia(f) ? "" : yearsText(f.dato.archivo_gestion_years)}</td>
            <td>{esDependencia(f) ? "" : yearsText(f.dato.archivo_central_years)}</td>
            <td>{esDependencia(f) ? "" : dispositionLabel(f.dato.disposition)}</td>
          </tr>
        {/each}
      </tbody>
    </table>
  </div>

  {#if sinUbicar.length > 0}
    <h2 class="ccd__subtitulo">Series sin ubicar en el organigrama</h2>
    <p class="ccd__nota">
      Series vigentes cuya dependencia productora no figura hoy en el organigrama de la entidad.
    </p>
    <ul>
      {#each sinUbicar as s (s.code)}
        <li><code>{s.code}</code> {s.name}</li>
      {/each}
    </ul>
  {/if}
</main>

<style lang="scss">
  .ccd {
    max-width: var(--op-content-max);
    margin: 0 auto;
    padding: var(--op-space-6) var(--op-space-4);

    a {
      color: var(--op-primary-dark);
      text-decoration: underline;
    }
  }

  .ccd__intro,
  .ccd__fondo {
    margin-bottom: var(--op-space-3);
  }

  .ccd__acciones {
    list-style: none;
    padding: 0;
    display: flex;
    flex-wrap: wrap;
    gap: var(--op-space-4);
    margin-bottom: var(--op-space-3);
  }

  .ccd__tabla {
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

  .ccd__fila--seccion td,
  .ccd__fila--subseccion td {
    font-weight: 600;
  }

  .ccd__sangria {
    padding-left: calc(var(--depth) * var(--op-space-4));
  }

  .ccd__subtitulo {
    margin-top: var(--op-space-6);
  }

  .ccd__nota {
    color: var(--op-text-secondary);
  }
</style>
