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
  Instrumentos archivísticos publicados (ADR-055). Sin sesión.

  Solo aparece lo que rige: la app no sirve borradores, versiones sin convalidar
  ni derogadas, ni un PINAR en borrador o cerrado. Aquí solo se dibuja.
-->
<script>
  import EmptyState from "$lib/components/ui/EmptyState.svelte";
  import { formatearFecha } from "$lib/utils/fecha.js";
  import { downloadPath, seriesPagePath } from "$lib/utils/publicInstruments.js";

  /** @type {import('./$types').PageData} */
  export let data;

  $: instrumentos = data.indice?.instruments ?? [];
  $: entidad = data.indice?.entity ?? null;
  $: ccd = instrumentos.find((i) => i.kind === "ccd");
  $: trd = instrumentos.filter((i) => i.kind === "trd");
  $: tvd = instrumentos.filter((i) => i.kind === "tvd");
  $: pinar = instrumentos.find((i) => i.kind === "pinar");
  $: tca = instrumentos.find((i) => i.kind === "tca");

  const TABLAS = [
    { kind: "trd", titulo: "Tablas de retención documental (TRD)", etiqueta: "Series de la TRD" },
    {
      kind: "tvd",
      titulo: "Tablas de valoración documental (TVD)",
      etiqueta: "Agrupaciones de la TVD",
    },
  ];
</script>

<svelte:head>
  <title>Instrumentos archivísticos</title>
</svelte:head>

<main class="instr">
  <h1>Instrumentos archivísticos</h1>
  <p class="instr__intro">
    En cumplimiento de los artículos 9 y 13 de la Ley 1712 de 2014 y del artículo 2.8.2.5.8 del
    Decreto 1080 de 2015, esta entidad publica su cuadro de clasificación documental, sus tablas de
    retención y de valoración documental, su tabla de control de acceso y su Plan Institucional de
    Archivos (PINAR). Solo se publica la versión vigente de cada instrumento.
  </p>

  {#if !data.disponible}
    <EmptyState
      icon="fas fa-circle-info"
      title="Instrumentos no disponibles"
      description="Esta entidad no tiene portal público disponible."
    />
  {:else if data.loadError}
    <p class="instr__error" role="alert">{data.loadError}</p>
  {:else if instrumentos.length === 0}
    <EmptyState
      icon="fas fa-folder-open"
      title="No hay instrumentos publicados"
      description="La entidad no tiene, por ahora, instrumentos archivísticos vigentes para publicar."
    />
  {:else}
    {#if entidad?.name}
      <p class="instr__entidad">
        <strong>Entidad:</strong>
        {entidad.acronym ? `${entidad.name} (${entidad.acronym})` : entidad.name}
      </p>
    {/if}

    {#if ccd}
      <section class="instr__bloque" aria-labelledby="instr-ccd">
        <h2 id="instr-ccd">Cuadro de clasificación documental</h2>
        <p>
          Las secciones, subsecciones, series y subseries con que la entidad organiza sus archivos.
        </p>
        <ul class="instr__acciones">
          <li><a href="/instrumentos/ccd">Ver el cuadro de clasificación</a></li>
          <li>
            <a class="instr__descarga" href={downloadPath(data.tenantPortal, "/ccd.csv")} download>
              <i class="fas fa-file-csv" aria-hidden="true"></i>
              Descargar en CSV
            </a>
          </li>
          <li>
            <a class="instr__descarga" href={downloadPath(data.tenantPortal, "/ccd.xml")} download>
              <i class="fas fa-file-code" aria-hidden="true"></i>
              Descargar en XML
            </a>
          </li>
        </ul>
      </section>
    {/if}

    {#each TABLAS as tabla (tabla.kind)}
      {@const filas = tabla.kind === "trd" ? trd : tvd}
      {#if filas.length > 0}
        <section class="instr__bloque" aria-labelledby={`instr-${tabla.kind}`}>
          <h2 id={`instr-${tabla.kind}`}>{tabla.titulo}</h2>
          <!-- svelte-ignore a11y-no-noninteractive-tabindex -->
          <div
            class="instr__tabla op-table-scroll"
            tabindex="0"
            role="region"
            aria-label={tabla.etiqueta}
          >
            <table>
              <caption class="sr-only">{tabla.etiqueta}</caption>
              <thead>
                <tr>
                  <th scope="col">Código</th>
                  <th scope="col">Nombre</th>
                  <th scope="col">Versión</th>
                  <th scope="col">Acto administrativo</th>
                  <th scope="col">Convalidada</th>
                </tr>
              </thead>
              <tbody>
                {#each filas as f (f.code)}
                  <tr>
                    <th scope="row"><a href={seriesPagePath(tabla.kind, f.code)}>{f.code}</a></th>
                    <td>{f.name}</td>
                    <td>{f.version ?? "—"}</td>
                    <td>{f.administrative_act ?? "—"}</td>
                    <td>{formatearFecha(f.adopted_on)}</td>
                  </tr>
                {/each}
              </tbody>
            </table>
          </div>
        </section>
      {/if}
    {/each}

    <section class="instr__bloque" aria-labelledby="instr-tca">
      <h2 id="instr-tca">Tabla de control de acceso (TCA)</h2>
      {#if tca}
        <p>
          <a href="/instrumentos/tca">Ver la tabla de control de acceso</a>
          <span class="instr__nota">
            Qué series son de información pública, clasificada o reservada, y con qué fundamento.
          </span>
        </p>
      {:else}
        <p class="instr__nota">
          La entidad no tiene, por ahora, una tabla de control de acceso vigente para publicar.
        </p>
      {/if}
    </section>

    <section class="instr__bloque" aria-labelledby="instr-pinar">
      <h2 id="instr-pinar">Plan Institucional de Archivos (PINAR)</h2>
      {#if pinar}
        <p>
          <a href="/instrumentos/pinar">Ver el PINAR vigente</a>
          <span class="instr__nota">
            (versión {pinar.version}{#if pinar.adopted_on}, aprobado el {formatearFecha(
                pinar.adopted_on,
              )}{/if})
          </span>
        </p>
      {:else}
        <p class="instr__nota">La entidad no tiene, por ahora, un PINAR aprobado para publicar.</p>
      {/if}
    </section>
  {/if}
</main>

<style lang="scss">
  .instr {
    max-width: var(--op-content-max);
    margin: 0 auto;
    padding: var(--op-space-6) var(--op-space-4);
  }

  .instr__intro,
  .instr__entidad {
    margin-bottom: var(--op-space-4);
  }

  .instr__error {
    color: var(--op-error);
  }

  .instr__bloque {
    margin-bottom: var(--op-space-6);

    h2 {
      margin-bottom: var(--op-space-2);
    }
  }

  .instr__acciones {
    list-style: none;
    padding: 0;
    display: flex;
    flex-wrap: wrap;
    gap: var(--op-space-4);
  }

  .instr__descarga,
  a {
    color: var(--op-primary-dark);
    text-decoration: underline;
  }

  .instr__nota {
    color: var(--op-text-secondary);
  }

  .instr__tabla {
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
