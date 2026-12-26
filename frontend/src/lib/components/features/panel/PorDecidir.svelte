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
  PorDecidir.svelte — primer bloque del panel de quien firma (CR-001 UI-49): sus turnos de
  firma y visto bueno, y lo vencido de su dependencia. Cada fila lleva a donde se resuelve.

  Un grupo vacío no se pinta, y si no hay ninguno tampoco el bloque: el titular del panel
  ya dice que no hay nada pendiente.

  Props:
    datos  lo que devuelve `cargarPorDecidir`, o `null` si la persona no firma
-->
<script>
  import { formatearFecha } from "$lib/utils/fecha.js";
  import Aviso from "$lib/components/ui/Aviso.svelte";
  import Card from "$lib/components/ui/Card.svelte";
  import SemaforoChip from "$lib/components/ui/SemaforoChip.svelte";
  import StatusChip from "$lib/components/ui/StatusChip.svelte";

  /** @type {Awaited<ReturnType<typeof import("$lib/server/porDecidir.server.js").cargarPorDecidir>>} */
  export let datos = null;

  $: firmas = datos?.firmas;
  $: vencidos = datos?.vencidos;
  $: total = (firmas?.total ?? 0) + (vencidos?.total ?? 0);
  $: hayAlgo = total > 0 || !!firmas?.error || !!vencidos?.error;

  const fecha = (/** @type {string} */ v) => formatearFecha(v, { estilo: "medio" });
</script>

{#if datos && hayAlgo}
  <section class="por-decidir" aria-labelledby="por-decidir-titulo">
    <Card>
      <svelte:fragment slot="header">
        <h2 id="por-decidir-titulo" class="por-decidir__titulo">
          <i class="fas fa-clipboard-check" aria-hidden="true"></i>
          Por decidir
        </h2>
        {#if total > 0}
          <span class="por-decidir__cuenta">{total.toLocaleString("es-CO")}</span>
        {/if}
      </svelte:fragment>

      <div class="por-decidir__grupos">
        {#if firmas?.error || firmas?.total}
          <div>
            <h3 class="por-decidir__grupo">Firmas y vistos buenos</h3>
            {#if firmas.error}
              <Aviso tipo="advertencia">No se pudieron cargar sus firmas. {firmas.error}</Aviso>
            {:else}
              <ul class="por-decidir__lista">
                {#each firmas.items as f (f.solicitud_id)}
                  <li>
                    <a href="/firmas?solicitud={encodeURIComponent(f.solicitud_id)}">
                      <span class="por-decidir__asunto">{f.titulo ?? "Documento sin título"}</span>
                      <span class="por-decidir__datos">
                        <StatusChip
                          status={f.rol === "visto_bueno" ? "neutral" : "info"}
                          label={f.rol === "visto_bueno" ? "Visto bueno" : "Firma"}
                        />
                        Desde el {fecha(f.created_at)}
                      </span>
                    </a>
                  </li>
                {/each}
              </ul>
              {#if firmas.total > firmas.items.length}
                <a class="por-decidir__todo" href="/firmas"
                  >Ver las {firmas.total.toLocaleString("es-CO")} firmas</a
                >
              {/if}
            {/if}
          </div>
        {/if}

        {#if vencidos?.error || vencidos?.total}
          <div>
            <h3 class="por-decidir__grupo">Vencidos en {datos.dependencia?.nombre}</h3>
            {#if vencidos.error}
              <Aviso tipo="advertencia">No se pudieron cargar los vencidos. {vencidos.error}</Aviso>
            {:else}
              <ul class="por-decidir__lista">
                {#each vencidos.items as r (r.id)}
                  <li>
                    <a href="/bandeja?radicado={encodeURIComponent(r.id)}">
                      <span class="por-decidir__numero">{r.tracking_number}</span>
                      <span class="por-decidir__asunto">{r.subject}</span>
                      <span class="por-decidir__datos">
                        <SemaforoChip deadline={r.deadline} />
                        Venció el {fecha(r.due_date)}
                      </span>
                    </a>
                  </li>
                {/each}
              </ul>
              {#if vencidos.total > vencidos.items.length}
                <p class="por-decidir__resto">
                  Se muestran los {vencidos.items.length} más antiguos de {vencidos.total.toLocaleString(
                    "es-CO",
                  )}.
                </p>
              {/if}
            {/if}
          </div>
        {/if}
      </div>
    </Card>
  </section>
{/if}

<style lang="scss">
  .por-decidir {
    &__titulo {
      display: flex;
      align-items: center;
      gap: var(--op-space-2);
      flex: 1;
      margin: 0;
      font-size: var(--op-font-md);
      font-weight: var(--op-weight-bold);
      color: var(--op-text);

      i {
        color: var(--op-primary);
        font-size: 0.9em;
      }
    }

    &__cuenta {
      padding: 2px var(--op-space-2);
      border-radius: var(--op-radius-full, 999px);
      background: var(--op-primary-light);
      color: var(--op-primary-dark);
      font-size: var(--op-font-xs);
      font-weight: var(--op-weight-bold);
    }

    &__grupos {
      display: grid;
      grid-template-columns: repeat(auto-fit, minmax(min(320px, 100%), 1fr));
      gap: var(--op-space-5);
    }

    &__grupo {
      margin: 0 0 var(--op-space-2);
      font-size: var(--op-font-sm);
      font-weight: var(--op-weight-bold);
      color: var(--op-text-secondary);
    }

    &__lista {
      display: flex;
      flex-direction: column;
      gap: var(--op-space-2);
      margin: 0;
      padding: 0;
      list-style: none;

      a {
        display: flex;
        flex-direction: column;
        gap: 2px;
        padding: var(--op-space-2) var(--op-space-3);
        border: 1px solid var(--op-border);
        border-radius: var(--op-radius-sm);
        color: inherit;
        text-decoration: none;

        &:hover {
          background: var(--op-bg);
        }
        &:focus-visible {
          outline: 2px solid var(--op-primary);
          outline-offset: 2px;
        }
      }
    }

    &__numero {
      font-family: var(--op-font-family-mono);
      font-size: var(--op-font-xs);
      color: var(--op-text-secondary);
    }

    &__asunto {
      overflow: hidden;
      font-size: var(--op-font-sm);
      color: var(--op-text);
      text-overflow: ellipsis;
      white-space: nowrap;
    }

    &__datos {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      gap: var(--op-space-1) var(--op-space-2);
      font-size: var(--op-font-xs);
      color: var(--op-text-secondary);
    }

    &__resto,
    &__todo {
      display: inline-block;
      margin: var(--op-space-2) 0 0;
      font-size: var(--op-font-xs);
      color: var(--op-text-secondary);
    }
    &__todo {
      color: var(--op-primary-dark);
      text-decoration: underline;
    }
  }
</style>
