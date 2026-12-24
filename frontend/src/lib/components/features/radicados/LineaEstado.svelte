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
  Línea de estado de una respuesta: Borrador → Visto bueno → Firma → Envío, con
  el enlace a lo que sigue (CR-001 UI-45). Solo pinta; las reglas están en
  `$lib/utils/lineaEstado.js`. El estado va siempre en palabras, no solo en color.
-->
<script>
  import { permissions } from "$lib/stores/auth.js";

  /** @type {import('$lib/utils/lineaEstado.js').Paso[]} */
  export let pasos = [];
  /** @type {import('$lib/utils/lineaEstado.js').Siguiente|null} */
  export let siguiente = null;
  /** Ruta ya abierta: lo que sigue se hace aquí y se dice sin enlace. */
  export let rutaActual = "";

  const ICONO = {
    hecho: "fas fa-check",
    actual: "fas fa-arrow-right",
    pendiente: "fas fa-clock",
    sin_dato: "fas fa-minus",
  };

  $: conEnlace =
    siguiente !== null &&
    $permissions.includes(siguiente.permiso) &&
    siguiente.href.split("?")[0] !== rutaActual;
</script>

<div class="linea-estado">
  <ol class="linea-estado__pasos" aria-label="Estado de la respuesta">
    {#each pasos as paso (paso.clave)}
      <li
        class="linea-estado__paso linea-estado__paso--{paso.estado}"
        aria-current={paso.estado === "actual" ? "step" : undefined}
      >
        <i class={ICONO[paso.estado]} aria-hidden="true"></i>
        <span class="linea-estado__titulo">{paso.titulo}</span>
        <span class="linea-estado__detalle">{paso.detalle}</span>
      </li>
    {/each}
  </ol>
  {#if siguiente}
    <p class="linea-estado__siguiente">
      Sigue:
      {#if conEnlace}
        <a href={siguiente.href}>{siguiente.texto}</a>
      {:else}
        {siguiente.texto}
      {/if}
    </p>
  {/if}
</div>

<style lang="scss">
  .linea-estado {
    // Los pasos en una fila si caben en el cajón; en un teléfono, de a dos.
    container-type: inline-size;

    &__pasos {
      display: grid;
      grid-template-columns: 1fr 1fr;
      gap: var(--op-space-2);
      list-style: none;
      margin: 0;
      padding: 0;
    }

    @container (min-width: 400px) {
      &__pasos {
        grid-auto-flow: column;
        grid-auto-columns: 1fr;
        grid-template-columns: none;
      }
    }

    &__paso {
      display: grid;
      grid-template-columns: auto 1fr;
      column-gap: var(--op-space-2);
      align-content: start;
      align-items: baseline;
      padding-top: var(--op-space-2);
      border-top: 3px solid var(--op-border);
      font-size: var(--op-font-sm);
      color: var(--op-text-secondary);

      &--hecho {
        border-top-color: var(--op-success);
      }

      &--actual {
        border-top-color: var(--op-primary);
      }
    }

    &__titulo {
      color: var(--op-text);
      font-weight: var(--op-weight-medium);
    }

    &__detalle {
      grid-column: 2;
      font-size: var(--op-font-xs);
    }

    &__siguiente {
      margin: var(--op-space-3) 0 0;
      font-size: var(--op-font-sm);
    }
  }
</style>
