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
  Radicar una entrada en una sola pantalla (CR-001 UI-21, ADR-057 §3): remitente,
  documento, metadatos y destino a la izquierda; archivos y resumen a la derecha.
  Cabe a 1366×768 y se completa sin ratón:

  - `Enter` en un campo de una línea pasa al siguiente;
  - `Ctrl+Enter` radica desde cualquier parte.

  No hay ventana de confirmación: el resumen está a la vista todo el tiempo, y la
  salida legal, si hay un error, se dice junto al botón.
-->
<script>
  import { createEventDispatcher, onMount, tick } from "svelte";
  import { erroresDeVentanilla } from "$lib/utils/radicarReglas.js";
  import Button from "$lib/components/ui/Button.svelte";
  import CargaAnexos from "$lib/components/features/radicar/CargaAnexos.svelte";
  import DestinoBloque from "$lib/components/features/radicar/DestinoBloque.svelte";
  import DocumentoBloque from "$lib/components/features/radicar/DocumentoBloque.svelte";
  import MetadatosBloque from "$lib/components/features/radicar/MetadatosBloque.svelte";
  import RemitenteBloque from "$lib/components/features/radicar/RemitenteBloque.svelte";
  import ResumenRadicado from "$lib/components/features/radicar/ResumenRadicado.svelte";

  /** @type {ReturnType<typeof import('$lib/stores/radicarForm.js').crearFormularioRadicar>} */
  export let form;
  /** @type {import('$lib/stores/radicarForm.js').AnexoItem[]} */
  export let anexos = [];
  /** @type {Record<string, any>} */
  export let errores = {};
  /** @type {Set<string>} */
  export let marcados = new Set();
  /** @type {(clave: string) => void} */
  export let desmarcar = () => {};
  /** @type {{ value: string, label: string }[]} */
  export let tiposOptions = [];
  /** @type {{ value: string, label: string }[]} */
  export let nivelSeguridadOptions = [];
  /** @type {{ value: string, label: string }[]} */
  export let dependenciaOptions = [];
  /** @type {any} */
  export let plantilla = null;
  export let sinPlantilla = false;
  export let cargandoPlantilla = false;
  export let alCambiarTipo = () => {};
  export let enviando = false;

  const dispatch = createEventDispatcher();

  /** @type {HTMLDivElement} */
  let raiz;

  // Un aviso de «falta esto» se retira en cuanto se llena el campo, sin esperar a
  // otro intento. Los que vienen del servidor se quedan: aquí no se puede saber
  // si ya están resueltos.
  $: vigentes = /** @type {Record<string, any>} */ (
    erroresDeVentanilla({ form: $form, anexos, plantilla })
  );
  /** @type {Set<string>} */
  let locales = new Set();
  $: recordarLocales(errores);
  /** @param {Record<string, any>} e */
  function recordarLocales(e) {
    const ahora = /** @type {Record<string, any>} */ (
      erroresDeVentanilla({ form: $form, anexos, plantilla })
    );
    locales = new Set(Object.keys(e).filter((k) => k in ahora));
  }
  $: visibles = Object.fromEntries(
    Object.entries(errores).filter(([k]) => !locales.has(k) || k in vigentes),
  );

  $: bloqueado = enviando || sinPlantilla || cargandoPlantilla;

  /** @param {string} selector */
  const enfocar = (selector) =>
    /** @type {HTMLElement|null} */ (raiz?.querySelector(selector))?.focus();

  onMount(() => enfocar("#tercero-buscar, #sender_name, #subject"));

  // Al fallar la validación, el foco va al primer campo por corregir.
  $: void enfocarError(errores);
  /** @param {Record<string, any>} e */
  async function enfocarError(e) {
    if (Object.keys(e).length === 0) return;
    await tick();
    enfocar(e.anexos ? '[aria-invalid="true"], input[type="file"]' : '[aria-invalid="true"]');
  }

  function radicar() {
    if (!bloqueado) dispatch("radicar");
  }

  /** @param {KeyboardEvent} e */
  function alTeclear(e) {
    if (e.key !== "Enter" || e.defaultPrevented || e.isComposing) return;
    // En una ventana abierta, el teclado es de la ventana.
    if (document.querySelector('[role="dialog"]')) return;
    if (e.ctrlKey || e.metaKey) {
      e.preventDefault();
      if (!e.repeat) radicar();
      return;
    }
    const campo = /** @type {HTMLElement} */ (e.target);
    if (!raiz?.contains(campo) || !campo.matches("select, input:not([type='file'])")) return;
    e.preventDefault();
    const campos = /** @type {HTMLElement[]} */ ([
      ...raiz.querySelectorAll("input, select, textarea, [data-radicar] button"),
    ]).filter((c) => !c.matches(":disabled"));
    campos[campos.indexOf(campo) + 1]?.focus();
  }
</script>

<svelte:window on:keydown={alTeclear} />

<div class="ventanilla" bind:this={raiz}>
  <div class="ventanilla__campos">
    <section aria-labelledby="v-remitente">
      <h2 id="v-remitente" class="ventanilla__titulo">Remitente</h2>
      <div class="radicar-step__grid">
        <RemitenteBloque
          {form}
          errores={visibles}
          {marcados}
          {desmarcar}
          compacto
          on:elegido={async () => {
            await tick();
            enfocar("#subject");
          }}
        />
      </div>
    </section>

    <section aria-labelledby="v-documento">
      <h2 id="v-documento" class="ventanilla__titulo">Documento</h2>
      <div class="radicar-step__grid">
        <DocumentoBloque
          {form}
          errores={visibles}
          {marcados}
          {desmarcar}
          {tiposOptions}
          {nivelSeguridadOptions}
          {cargandoPlantilla}
          {alCambiarTipo}
          compacto
        />
      </div>
    </section>

    <section class="ventanilla__metadatos" aria-label="Metadatos">
      <MetadatosBloque
        {form}
        {plantilla}
        {sinPlantilla}
        errores={visibles}
        {marcados}
        {desmarcar}
      />
    </section>

    <section aria-labelledby="v-destino">
      <h2 id="v-destino" class="ventanilla__titulo">Destino</h2>
      <div class="radicar-step__grid">
        <DestinoBloque {form} errores={visibles} {marcados} {desmarcar} {dependenciaOptions} />
      </div>
    </section>
  </div>

  <div class="ventanilla__lado">
    <section aria-labelledby="v-archivos">
      <h2 id="v-archivos" class="ventanilla__titulo">Documento escaneado y anexos</h2>
      <CargaAnexos bind:anexos error={visibles.anexos ?? ""} autosubir />
    </section>

    <ResumenRadicado {form} {anexos} {tiposOptions} />

    <div class="ventanilla__acto" data-radicar>
      <Button
        variant="primary"
        fullWidth
        disabled={bloqueado}
        loading={enviando}
        on:click={radicar}
      >
        Radicar
      </Button>
      <p class="ventanilla__nota">
        <kbd>Ctrl</kbd> + <kbd>Enter</kbd> también radica. El número es definitivo: si hay un error, solicite
        la anulación.
      </p>
    </div>
  </div>
</div>

<style lang="scss">
  .ventanilla {
    display: grid;
    grid-template-columns: minmax(0, 1.6fr) minmax(0, 1fr);
    gap: var(--op-space-5);
    align-items: start;

    @media (max-width: 1023px) {
      grid-template-columns: minmax(0, 1fr);
    }

    &__campos,
    &__lado {
      display: grid;
      gap: var(--op-space-3);
    }

    &__titulo {
      margin: 0 0 var(--op-space-1);
      font-size: var(--op-font-base);
      font-weight: var(--op-weight-bold);
      color: var(--op-text);
    }

    &__nota {
      margin: var(--op-space-2) 0 0;
      font-size: var(--op-font-xs);
      color: var(--op-text-secondary);
    }

    kbd {
      font-family: var(--op-font-family-mono);
    }

    // Más densa que el formulario por pasos: a 1366×768 no puede desplazar. El
    // `&#{&}` sube la especificidad sobre los estilos compartidos de la página.
    &#{&} {
      :global(.radicar-step__grid) {
        grid-template-columns: repeat(12, minmax(0, 1fr));
        gap: var(--op-space-2) var(--op-space-3);

        @media (max-width: 640px) {
          grid-template-columns: minmax(0, 1fr);
        }
      }

      :global(.radicar-step__section-label) {
        margin-bottom: var(--op-space-1);
      }

      @media (min-width: 641px) {
        :global(.radicar-step__field) {
          grid-column: span 6;
        }
        :global(.radicar-step__field--full) {
          grid-column: 1 / -1;
        }
        :global(.radicar-step__field:has(> .dest)),
        :global(.radicar-step__field:has(#sender_name)),
        :global(.radicar-step__field:has(#sender_entity)),
        :global(.radicar-step__field:has(#observations)) {
          grid-column: span 4;
        }
        // Con la ficha elegida no hay nombre ni entidad que llenar.
        :global(.radicar-step__field:has(> .dest):only-child) {
          grid-column: 1 / -1;
        }
        :global(.radicar-step__field:has(#subject)) {
          grid-column: span 6;
        }
        :global(.radicar-step__field:has(#nivel_seguridad)),
        :global(.radicar-step__field:has(#response_days)) {
          grid-column: span 3;
        }
        :global(.radicar-step__field:has(#pages)) {
          grid-column: span 2;
        }
      }

      // La ayuda sigue en el DOM para los lectores de pantalla (`aria-describedby`).
      :global(.op-field__hint) {
        position: absolute;
        width: 1px;
        height: 1px;
        overflow: hidden;
        clip-path: inset(50%);
        white-space: nowrap;
      }

      :global(.op-field) {
        position: relative;
      }

      :global(.op-field__textarea) {
        min-height: 0;
      }

      :global(.drop-zone) {
        display: flex;
        flex-wrap: wrap;
        align-items: center;
        justify-content: center;
        gap: var(--op-space-2);
        margin-bottom: var(--op-space-2);
        padding: var(--op-space-3);
      }

      :global(.drop-zone__icon) {
        display: none;
      }

      :global(.drop-zone__text) {
        margin: 0;
      }

      // Con muchos archivos se desplaza la lista, no la pantalla.
      :global(.anexos-list) {
        max-height: 7rem;
        overflow-y: auto;
        margin-bottom: 0;
      }

      :global(.anexo-item) {
        padding: var(--op-space-2) var(--op-space-3);
      }

      // Un asunto largo ya se lee en su campo: aquí no puede estirar la columna.
      :global(.radicar-resumen dd) {
        display: -webkit-box;
        overflow: hidden;
        -webkit-box-orient: vertical;
        -webkit-line-clamp: 2;
        line-clamp: 2;
      }

      :global(.radicar-resumen) {
        margin-top: 0;
        padding: var(--op-space-3);
      }
    }
  }
</style>
