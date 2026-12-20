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
  SellosExpediente.svelte — los sellos de UN expediente (ADR-050), en la pestaña
  Preservación: el del cierre, el acta y las firmas de su transferencia y sus
  renovaciones LTA. Solo lectura; los reintentos viven en /admin/preservacion.

  `estado` es {status: "loaded"|"empty"|"error", items, errorMsg}: un fallo se
  dice «no se pudo cargar», nunca «sin sellos».
-->
<script>
  import { formatearFechaHora } from "$lib/utils/fecha.js";
  import { EVENTO_LABELS, ESTADO_SELLO_LABELS, textoRetencion } from "$lib/utils/sellado.js";
  import EmptyState from "$lib/components/ui/EmptyState.svelte";
  import StatusChip from "$lib/components/ui/StatusChip.svelte";

  /** @type {{status: string, items: any[], errorMsg: string|null}} */
  export let estado;

  const ROLES = {
    index: "Índice electrónico",
    document: "Documento",
    acta: "Acta",
    signature: "Firma",
    envelope: "Sobre",
    tombstones: "Lápidas",
    manifest: "Manifiesto firmado",
  };

  const fmt = (iso) => (iso ? formatearFechaHora(iso) : "—");
</script>

{#if estado.status === "error"}
  <EmptyState
    icon="fas fa-exclamation-circle"
    title="No se pudieron cargar los sellos"
    description={estado.errorMsg}
  />
{:else if estado.items.length === 0}
  <EmptyState
    icon="fas fa-vault"
    title="Sin sellos"
    description="El expediente se sella al cerrarse: su índice firmado y sus documentos quedan bajo retención en la nube de la entidad."
  />
{:else}
  <ul class="sellos-exp">
    {#each estado.items as s (s.id)}
      <li class="sellos-exp__item">
        <div class="sellos-exp__cabecera">
          <strong>{EVENTO_LABELS[s.event] ?? s.event}</strong>
          <StatusChip
            status={s.status === "sealed" ? "success" : "warning"}
            label={ESTADO_SELLO_LABELS[s.status] ?? s.status}
            dot
          />
          {#if s.legal_hold}
            <StatusChip status="info" label="Retención legal" />
          {/if}
        </div>
        <dl class="sellos-exp__datos">
          <div>
            <dt>Retención</dt>
            <dd>{textoRetencion(s, fmt)}</dd>
          </div>
          <div>
            <dt>{s.status === "sealed" ? "Sellado" : "Pedido"}</dt>
            <dd>{fmt(s.status === "sealed" ? s.sealed_at : s.created_at)}</dd>
          </div>
          {#if s.manifest_sha256}
            <div>
              <dt>Huella del manifiesto</dt>
              <dd><code title={s.manifest_sha256}>{s.manifest_sha256.slice(0, 16)}…</code></dd>
            </div>
          {/if}
          {#if s.status === "pending" && s.last_error}
            <div class="sellos-exp__ancho">
              <dt>Último error</dt>
              <dd>{s.last_error}</dd>
            </div>
          {/if}
        </dl>
        {#if s.objects?.length}
          <details class="sellos-exp__objetos">
            <summary>{s.objects.length} {s.objects.length === 1 ? "objeto" : "objetos"}</summary>
            <ul>
              {#each s.objects as o (o.sha256 + o.name)}
                <li>
                  <span>{ROLES[o.role] ?? o.role}: {o.name}</span>
                  <span class="sellos-exp__sub">
                    {o.sealed_at ? `bajo retención desde ${fmt(o.sealed_at)}` : "pendiente"}
                  </span>
                </li>
              {/each}
            </ul>
          </details>
        {/if}
      </li>
    {/each}
  </ul>
{/if}

<style lang="scss">
  .sellos-exp {
    list-style: none;
    margin: 0;
    padding: 0;
    display: flex;
    flex-direction: column;
    gap: var(--op-space-3);

    &__item {
      padding: var(--op-space-3);
      border: 1px solid var(--op-border);
      border-radius: var(--op-radius);
    }
    &__cabecera {
      display: flex;
      align-items: center;
      flex-wrap: wrap;
      gap: var(--op-space-2);
    }
    &__datos {
      display: grid;
      grid-template-columns: repeat(auto-fit, minmax(180px, 1fr));
      gap: var(--op-space-2);
      margin-top: var(--op-space-2);

      dt {
        font-size: var(--op-font-xs);
        text-transform: uppercase;
        letter-spacing: 0.04em;
        color: var(--op-text-secondary);
      }
    }
    &__ancho {
      grid-column: 1 / -1;
    }
    &__objetos {
      margin-top: var(--op-space-2);
      font-size: var(--op-font-sm);

      summary {
        cursor: pointer;
        min-height: 44px;
        display: flex;
        align-items: center;
      }
      ul {
        list-style: none;
        padding: 0;
        display: flex;
        flex-direction: column;
        gap: var(--op-space-1);
      }
    }
    &__sub {
      display: block;
      color: var(--op-text-secondary);
    }
  }
</style>
