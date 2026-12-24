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
  ConfirmDialog.svelte — la única forma de confirmar un acto (CR-001 UI-63, ADR-057 §6).

  Niveles:
    1  Sin diálogo: el acto se deshace. No se usa este componente.
    2  Motivo: se corrige con otro acto (devolver al paso anterior).
    3  Consecuencia a la vista, y motivo si el acto lo guarda (`conMotivo`).
    4  Además, teclear el identificador. Solo para lo catastrófico.

  No hay casillas de «Entiendo…» ni palabras fijas: se marcan y se teclean de
  memoria. Lo que protege es leer qué va a pasar y a qué. Un guardián vigila que no
  vuelvan (`una-sola-forma-de-confirmar.test.js`).

  Slots:
    default  — qué va a pasar, con el nombre de aquello a lo que le pasa
    campos   — datos propios del acto (una causa, un código de verificación)

  Eventos:
    on:confirmar  { motivo, identificador }  — ya validados y sin espacios sobrantes
    on:close
-->
<script context="module">
  /** Mínimo de un motivo, el mismo en toda la aplicación. */
  export const MOTIVO_MIN = 10;
</script>

<script>
  import { createEventDispatcher, tick } from "svelte";
  import Button from "./Button.svelte";
  import FormField from "./FormField.svelte";
  import Modal from "./Modal.svelte";

  export let open = false;
  export let titulo = "";
  /** @type {2|3|4} */
  export let nivel = 3;
  /** Texto del botón: el verbo del acto, nunca «Aceptar». */
  export let accion = "";
  export let icono = "";
  /** @type {'sm'|'md'|'lg'} */
  export let size = "sm";
  /** No existe un acto que lo corrija: se dice con candado. */
  export let definitivo = false;
  export let cargando = false;
  /** Falta un dato de `campos`. */
  export let bloqueado = false;
  /** Lo que respondió el servidor. */
  export let error = "";

  export let conMotivo = false;
  export let motivo = "";
  export let motivoId = "confirm-motivo";
  export let motivoEtiqueta = "Motivo";
  export let motivoMin = MOTIVO_MIN;
  export let motivoMax = 500;
  export let motivoPlaceholder = "";
  export let motivoAyuda = "Queda en el registro de auditoría.";

  /** Nivel 4: lo que hay que teclear. */
  export let identificador = "";
  export let identificadorId = "confirm-identificador";
  export let identificadorEtiqueta = "";

  const dispatch = createEventDispatcher();

  let motivoError = "";
  let tecleado = "";

  $: pideMotivo = nivel === 2 || conMotivo;
  $: coincide = nivel !== 4 || (identificador !== "" && tecleado.trim() === identificador);

  // Empieza limpio en cada apertura.
  let abierto = false;
  $: if (open !== abierto) {
    abierto = open;
    if (open) {
      motivo = "";
      motivoError = "";
      tecleado = "";
    }
  }

  // Un motivo por encima del máximo lo rechaza el servidor.
  $: if (motivo.length > motivoMax) motivo = motivo.slice(0, motivoMax);

  function cerrar() {
    // Con el acto en curso, cerrar escondería su resultado.
    if (!cargando) dispatch("close");
  }

  async function confirmar() {
    if (cargando || bloqueado || !coincide) return;
    if (pideMotivo && motivo.trim().length < motivoMin) {
      motivoError = `Escriba el ${motivoEtiqueta.toLowerCase()} (mínimo ${motivoMin} caracteres).`;
      await tick();
      document.getElementById(motivoId)?.focus();
      return;
    }
    dispatch("confirmar", { motivo: motivo.trim(), identificador: tecleado.trim() });
  }
</script>

<Modal {open} title={titulo} {size} on:close={cerrar}>
  <div class="confirm">
    <div class="confirm__consecuencia" class:confirm__consecuencia--seria={nivel >= 3}>
      <slot />
      {#if definitivo}
        <p class="confirm__definitivo">
          <i class="fas fa-lock" aria-hidden="true"></i>
          <span><strong>Definitivo.</strong> No se puede deshacer.</span>
        </p>
      {/if}
    </div>

    <slot name="campos" />

    {#if pideMotivo}
      <FormField
        id={motivoId}
        label={motivoEtiqueta}
        type="textarea"
        rows={3}
        required
        bind:value={motivo}
        placeholder={motivoPlaceholder}
        error={motivoError}
        hint={motivoError ? "" : `${motivo.length}/${motivoMax} caracteres. ${motivoAyuda}`}
        on:input={() => (motivoError = "")}
      />
    {/if}

    {#if nivel === 4}
      <FormField
        id={identificadorId}
        label={identificadorEtiqueta || `Escriba ${identificador} para confirmar`}
        type="text"
        required
        autocomplete="off"
        bind:value={tecleado}
      />
    {/if}

    {#if error}
      <p class="confirm__error" role="alert">{error}</p>
    {/if}
  </div>

  <svelte:fragment slot="footer">
    <Button
      variant={nivel >= 3 ? "danger" : "primary"}
      size="sm"
      icon={icono}
      loading={cargando}
      disabled={bloqueado || !coincide}
      on:click={confirmar}
    >
      {accion}
    </Button>
    <Button variant="ghost" size="sm" disabled={cargando} on:click={cerrar}>Cancelar</Button>
  </svelte:fragment>
</Modal>

<style lang="scss">
  .confirm {
    display: flex;
    flex-direction: column;
    gap: var(--op-space-4);
    font-size: var(--op-font-sm);

    &__consecuencia {
      display: flex;
      flex-direction: column;
      gap: var(--op-space-2);

      :global(p) {
        margin: 0;
      }

      &--seria {
        padding: var(--op-space-3) var(--op-space-4);
        border-left: 3px solid var(--op-error);
        border-radius: var(--op-radius-sm);
        background: var(--op-error-bg);
      }
    }

    &__definitivo i {
      margin-right: var(--op-space-1);
      color: var(--op-error);
    }

    &__error {
      margin: 0;
      color: var(--op-error-fg);
    }
  }
</style>
