<!--
  Docuboto — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
  Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
  Contacto: aurigadl@gmail.com

  Software libre: este archivo se distribuye bajo la Licencia Pública General
  Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
  conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
  SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.
-->

<!-- Resumen de lo que se va a radicar, antes de confirmar (CR-001 UI-20). -->
<script>
  /** @type {ReturnType<typeof import('$lib/stores/radicarForm.js').crearFormularioRadicar>} */
  export let form;
  /** @type {import('$lib/stores/radicarForm.js').AnexoItem[]} */
  export let anexos = [];
  /** @type {any[]} */
  export let trdSeries = [];
  /** Para decir el tipo documental por su nombre y no por su código.
      @type {{ value: string, label: string }[]} */
  export let tiposOptions = [];
</script>

<div class="radicar-resumen" aria-labelledby="resumen-title">
  <h3 id="resumen-title" class="radicar-resumen__title">
    <i class="fas fa-clipboard-check" aria-hidden="true"></i>
    Resumen antes de radicar
  </h3>
  <dl class="radicar-resumen__dl">
    <div>
      <dt>Tipo</dt>
      <dd>
        {$form.docType === "E" ? "Entrada" : $form.docType === "S" ? "Salida" : "Interno"}
      </dd>
    </div>
    <div>
      <dt>Asunto</dt>
      <dd>{$form.subject || "—"}</dd>
    </div>
    {#if $form.senderName}
      <div>
        <dt>{$form.docType === "E" ? "Remitente" : "Destinatario"}</dt>
        <dd>{$form.senderName}{$form.senderEntity ? ` (${$form.senderEntity})` : ""}</dd>
      </div>
    {/if}
    {#if $form.docClass}
      <div>
        <dt>Tipo documental</dt>
        <dd>{tiposOptions.find((t) => t.value === $form.docClass)?.label ?? $form.docClass}</dd>
      </div>
    {/if}
    <div>
      <dt>Nivel de seguridad</dt>
      <dd>
        {$form.nivelSeguridad === "1"
          ? "Pública"
          : $form.nivelSeguridad === "2"
            ? "Reservada"
            : "Clasificada"}
      </dd>
    </div>
    <div>
      <dt>Folios</dt>
      <dd>{$form.pages || 0}</dd>
    </div>
    <div>
      <dt>Anexos</dt>
      <dd>{anexos.filter((a) => a.uploaded).length} archivo(s) subido(s)</dd>
    </div>
    {#if $form.selectedSerieId}
      {@const serie = trdSeries.find((s) => s.id === $form.selectedSerieId)}
      {#if serie}
        <div>
          <dt>Serie TRD</dt>
          <dd>{serie.code} — {serie.name}</dd>
        </div>
      {/if}
    {/if}
    {#if $form.responseDays}
      <div>
        <dt>Plazo</dt>
        <dd>{$form.responseDays} días hábiles</dd>
      </div>
    {/if}
  </dl>
</div>

<style lang="scss">
  .radicar-resumen {
    background: var(--op-bg);
    border: 1px solid var(--op-border);
    border-radius: var(--op-radius-lg);
    padding: var(--op-space-4);
    margin-top: var(--op-space-4);

    &__title {
      font-size: var(--op-font-base);
      font-weight: var(--op-weight-bold);
      color: var(--op-text);
      margin-bottom: var(--op-space-3);

      i {
        color: var(--op-primary);
        margin-right: var(--op-space-1);
      }
    }

    &__dl {
      display: grid;
      grid-template-columns: 1fr 1fr;
      gap: var(--op-space-2) var(--op-space-5);
      font-size: var(--op-font-sm);

      @media (max-width: 540px) {
        grid-template-columns: 1fr;
      }

      dt {
        font-weight: var(--op-weight-medium);
        color: var(--op-text-secondary);
      }
      dd {
        color: var(--op-text);
        word-break: break-word;
      }
    }
  }
</style>
