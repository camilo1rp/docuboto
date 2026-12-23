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
  Campos de la plantilla de metadatos del tipo documental (E03, SchemaField T-12;
  CR-001 UI-20). Sin plantilla, o sin campos, no pinta nada.
-->
<script>
  import SchemaField from "$lib/components/ui/SchemaField.svelte";
  import { MENSAJES_METADATOS } from "$lib/utils/apiError.js";
  import { resolveSchemaControl } from "$lib/utils/schemaField.js";

  /** @type {ReturnType<typeof import('$lib/stores/radicarForm.js').crearFormularioRadicar>} */
  export let form;
  /** Plantilla activa del tipo documental, o null. @type {any} */
  export let plantilla = null;
  /** El tipo elegido no tiene plantilla: el servidor no deja radicarlo (ADR-055 §4). */
  export let sinPlantilla = false;
  /** @type {Record<string, any>} */
  export let errores = {};
  /** @type {Set<string>} */
  export let marcados = new Set();
  /** @type {(clave: string) => void} */
  export let desmarcar = () => {};

  const chip = (/** @type {string} */ clave) => (marcados.has(clave) ? "IA" : "");

  // SchemaField ya decide por sí mismo si un constructo es soportado, pero aquí
  // hay que filtrar ANTES de pintar para poder contar los que no lo son (aviso).
  // `resolveSchemaControl` es la misma función que usa SchemaField por dentro
  // (fuente única de verdad, $lib/utils/schemaField.js).
  $: propiedades =
    plantilla?.json_schema?.properties && typeof plantilla.json_schema.properties === "object"
      ? Object.entries(plantilla.json_schema.properties)
      : [];
  $: soportadas = propiedades.filter(([, propSchema]) => resolveSchemaControl(propSchema) !== null);
  $: noSoportadas = propiedades.length - soportadas.length;
</script>

{#if sinPlantilla}
  <div class="radicar-step__field radicar-step__field--full">
    <p class="radicar-step__error" role="alert">{MENSAJES_METADATOS.metadatos_no_declarados}</p>
  </div>
{/if}

{#if propiedades.length > 0}
  <div class="radicar-step__field radicar-step__field--full">
    <p class="radicar-step__section-label">
      <i class="fas fa-tags" aria-hidden="true"></i>
      Metadatos del tipo documental
    </p>
    <div class="radicar-step__grid">
      {#each soportadas as [key, propSchema] (key)}
        <div
          class="radicar-step__field"
          on:input={() => desmarcar(`extra:${key}`)}
          on:change={() => desmarcar(`extra:${key}`)}
        >
          <SchemaField
            propKey={key}
            schema={propSchema}
            required={plantilla.json_schema.required?.includes(key)}
            bind:value={$form.extraMetadata[key]}
            error={errores[`meta_${key}`] ?? ""}
            subErrors={errores.metaSub?.[key] ?? {}}
            chip={chip(`extra:${key}`)}
            onEdit={() => desmarcar(`extra:${key}`)}
          />
        </div>
      {/each}
    </div>
    {#if noSoportadas > 0}
      <p class="radicar-step__meta-warning" role="status">
        {noSoportadas}
        {noSoportadas === 1 ? "campo" : "campos"} de la plantilla no se
        {noSoportadas === 1 ? "puede editar" : "pueden editar"} en este formulario.
      </p>
    {/if}
  </div>
{/if}

{#if errores.extraMetadata}
  <div class="radicar-step__field radicar-step__field--full">
    <p class="radicar-step__error" role="alert">{errores.extraMetadata}</p>
  </div>
{/if}
