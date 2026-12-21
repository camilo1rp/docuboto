<!--
  Docuboto — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
  Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
  Contacto: aurigadl@gmail.com

  Software libre: este archivo se distribuye bajo la Licencia Pública General
  Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
  conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
  SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.
-->

<!-- Serie de la TRD a la que se asocia el radicado (opcional; CR-001 UI-20). -->
<script>
  import { opcionesSerieTrd } from "$lib/utils/trd.js";
  import Card from "$lib/components/ui/Card.svelte";
  import FormField from "$lib/components/ui/FormField.svelte";

  /** @type {ReturnType<typeof import('$lib/stores/radicarForm.js').crearFormularioRadicar>} */
  export let form;
  /** @type {any[]} */
  export let trdSeries = [];

  // Estado del instrumento en la etiqueta, y las vigentes primero.
  //
  // Una serie puede tener VARIAS versiones a la vez (el circuito de
  // convalidación abre una v2 en borrador mientras la v1 convalidada sigue
  // rigiendo), y este desplegable las pintaba todas como `código — nombre`:
  // dos opciones idénticas, imposibles de distinguir, una de ellas un borrador
  // que todavía no rige. Quien clasifica elegía a ciegas entre la vigente y una
  // que no lo es.
  //
  // NO se filtran las no convalidadas: en una entidad recién provisionada todas
  // las series están en borrador, y esconderlas dejaría la radicación sin nada
  // que clasificar — un remedio peor que el defecto. Se muestran todas, se dice
  // cuál es cuál, y las convalidadas salen arriba.
  // El criterio (versión + estado en la etiqueta, vigentes arriba) vive en
  // `$lib/utils/trd.js`: estaba solo aquí, y el mismo desplegable del modal de
  // metadatos del expediente seguía mostrando dos opciones idénticas.
  $: trdSerieOptions = [
    { value: "", label: "— sin clasificar por ahora —" },
    ...opcionesSerieTrd(trdSeries),
  ];
</script>

{#if trdSeries.length === 0}
  <div class="radicar-step__empty">
    <i class="fas fa-info-circle" aria-hidden="true"></i>
    La entidad aún no tiene series TRD configuradas. Puede continuar sin clasificar.
  </div>
{:else}
  <div class="radicar-step__field">
    <FormField
      id="trd_serie"
      label="Serie TRD"
      type="select"
      bind:value={$form.selectedSerieId}
      options={trdSerieOptions}
      hint="La clasificación TRD permite la retención y disposición documental (E04)"
    />
  </div>

  {#if $form.selectedSerieId}
    {@const serie = trdSeries.find((s) => s.id === $form.selectedSerieId)}
    {#if serie}
      <Card>
        <p slot="header">Datos de la serie seleccionada</p>
        <dl class="trd-detail">
          <div>
            <dt>Código</dt>
            <dd>{serie.code}</dd>
          </div>
          <div>
            <dt>Retención gestión</dt>
            <dd>{serie.archivo_gestion_years ?? "—"} años</dd>
          </div>
          <div>
            <dt>Retención central</dt>
            <dd>{serie.archivo_central_years ?? "—"} años</dd>
          </div>
          <div>
            <dt>Disposición</dt>
            <dd>
              {#if serie.disposition === "CT"}Conservar total
              {:else if serie.disposition === "E"}Eliminar
              {:else if serie.disposition === "S"}Selección
              {:else if serie.disposition === "M"}Microfilmar
              {:else}{serie.disposition}
              {/if}
            </dd>
          </div>
        </dl>
      </Card>
    {/if}
  {/if}
{/if}

<style lang="scss">
  .trd-detail {
    display: grid;
    grid-template-columns: 1fr 1fr;
    gap: var(--op-space-3);
    font-size: var(--op-font-sm);

    dt {
      font-weight: var(--op-weight-medium);
      color: var(--op-text-secondary);
    }
    dd {
      color: var(--op-text);
    }
  }
</style>
