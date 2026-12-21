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
  Datos del documento en Radicar (CR-001 UI-20): asunto, tipo documental, nivel
  de seguridad, folios, plazo y observaciones o cuerpo.

  Sus campos son hijos directos de la rejilla de la página. Lo que se pasa en la
  ranura (remitente y destino) queda entre el nivel de seguridad y los folios,
  que es donde ha estado siempre; PR-21 reordena los bloques para la ventanilla.
-->
<script>
  import { puedeConsultarConocimiento } from "$lib/stores/auth.js";
  import FormField from "$lib/components/ui/FormField.svelte";
  import Loader from "$lib/components/ui/Loader.svelte";
  import RichEditor from "$lib/components/editor/RichEditor.svelte";
  import TrdSuggestChips from "$lib/components/features/rag/TrdSuggestChips.svelte";

  /** @type {ReturnType<typeof import('$lib/stores/radicarForm.js').crearFormularioRadicar>} */
  export let form;
  /** @type {Record<string, any>} */
  export let errores = {};
  /** Campos que rellenó la lectura del documento. @type {Set<string>} */
  export let marcados = new Set();
  /** @type {(clave: string) => void} */
  export let desmarcar = () => {};
  /** @type {{ value: string, label: string }[]} */
  export let tiposOptions = [];
  /** @type {{ value: string, label: string }[]} */
  export let nivelSeguridadOptions = [];
  export let cargandoPlantilla = false;
  /** Se llama al cambiar el tipo documental, con el valor ya escrito. */
  export let alCambiarTipo = () => {};
  /** En ventanilla las observaciones ocupan una línea. */
  export let compacto = false;

  const chip = (/** @type {string} */ clave) => (marcados.has(clave) ? "IA" : "");
</script>

<!-- Asunto -->
<div class="radicar-step__field radicar-step__field--full" on:input={() => desmarcar("subject")}>
  <FormField
    id="subject"
    label="Asunto"
    type="text"
    bind:value={$form.subject}
    required={true}
    placeholder="Descripción concisa del documento"
    error={errores.subject ?? ""}
    chip={chip("subject")}
    onEdit={() => desmarcar("subject")}
  />
</div>

<!-- Tipo documental (doc_class) -->
<div class="radicar-step__field">
  <FormField
    id="doc_class"
    label="Tipo documental"
    type="select"
    required={true}
    error={errores.docClass ?? ""}
    bind:value={$form.docClass}
    options={tiposOptions}
    hint="Clasifica el documento según el catálogo"
    chip={chip("doc_class")}
    onEdit={alCambiarTipo}
  />
  {#if cargandoPlantilla}
    <Loader size="sm" />
  {/if}
  <!-- F6: sugerencia de tipo documental basada en precedentes (RAG,
       Patrón A) — el chip propone, nunca aplica solo (regla dura #2). -->
  {#if $puedeConsultarConocimiento}
    <TrdSuggestChips
      query={$form.subject}
      on:apply={(e) => {
        $form.docClass = e.detail.docClass;
        alCambiarTipo();
      }}
    />
  {/if}
</div>

<!-- Nivel de seguridad -->
<div class="radicar-step__field" on:change={() => desmarcar("nivel_seguridad")}>
  <FormField
    id="nivel_seguridad"
    label="Nivel de seguridad"
    type="select"
    bind:value={$form.nivelSeguridad}
    options={nivelSeguridadOptions}
    hint="Si no lo cambia, el radicado queda como público."
    chip={chip("nivel_seguridad")}
    onEdit={() => desmarcar("nivel_seguridad")}
  />
</div>

<slot />

<!-- Folios -->
<div class="radicar-step__field radicar-step__field--corto" on:input={() => desmarcar("pages")}>
  <FormField
    id="pages"
    label="Folios"
    type="number"
    bind:value={$form.pages}
    placeholder="0"
    hint="Número de páginas físicas"
    chip={chip("pages")}
    onEdit={() => desmarcar("pages")}
  />
</div>

<!-- Plazo de respuesta (días hábiles) -->
{#if $form.docType === "E"}
  <div
    class="radicar-step__field radicar-step__field--corto"
    on:input={() => desmarcar("response_days")}
  >
    <FormField
      id="response_days"
      label={compacto ? "Plazo (días hábiles)" : "Plazo de respuesta (días hábiles)"}
      type="number"
      bind:value={$form.responseDays}
      placeholder="ej. 15"
      hint="Déjelo vacío si este radicado no tiene plazo."
      chip={chip("response_days")}
      onEdit={() => desmarcar("response_days")}
    />
  </div>
{/if}

<!-- Cuerpo del documento (solo Salida e Interno) — editor rico T-12b -->
{#if $form.docType === "S" || $form.docType === "I"}
  <div class="radicar-step__field radicar-step__field--full">
    <RichEditor
      id="observations"
      label="Contenido / cuerpo del documento"
      bind:value={$form.observations}
      placeholder="Redacte el cuerpo del documento…"
      hint="El formato se conserva; el servidor sanea el contenido antes de guardarlo."
    />
  </div>
{:else}
  <!-- Observaciones para Entradas -->
  <div
    class="radicar-step__field {compacto ? '' : 'radicar-step__field--full'}"
    on:input={() => desmarcar("observations")}
  >
    <FormField
      id="observations"
      label="Observaciones"
      type="textarea"
      bind:value={$form.observations}
      rows={compacto ? 1 : 3}
      placeholder={compacto ? "Opcional" : "Notas adicionales (opcional)"}
      chip={chip("observations")}
      onEdit={() => desmarcar("observations")}
    />
  </div>
{/if}
