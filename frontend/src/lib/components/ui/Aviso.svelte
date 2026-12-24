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
  Aviso.svelte — un mensaje dentro de la página (CR-001 UI-64).

  Cuatro tipos: `info`, `exito`, `advertencia` y `error`. El icono acompaña al color:
  ninguno dice solo con color de qué se trata.

  Un `error` se anuncia de inmediato (`role="alert"`). Los demás no se anuncian salvo
  que quien los use pase `role="status"`, para lo que aparece mientras se trabaja.

  El texto va en su propio bloque: suelto dentro de un contenedor flex, cada
  `<strong>` se volvía una columna (`avisos-flex-no-parten-la-frase.test.js`).
-->
<script>
  /** @type {'info'|'exito'|'advertencia'|'error'} */
  export let tipo = "info";
  /** Aire arriba y abajo, cuando el contenedor no lo pone. */
  export let separado = false;

  const ICONO = {
    info: "fa-circle-info",
    exito: "fa-circle-check",
    advertencia: "fa-triangle-exclamation",
    error: "fa-circle-exclamation",
  };
</script>

<div
  class="op-aviso op-aviso--{tipo}"
  class:op-aviso--separado={separado}
  role={tipo === "error" ? "alert" : undefined}
  {...$$restProps}
>
  <i class="fas {ICONO[tipo]} op-aviso__icono" aria-hidden="true"></i>
  <div class="op-aviso__texto"><slot /></div>
</div>

<style lang="scss">
  .op-aviso {
    display: flex;
    align-items: flex-start;
    gap: var(--op-space-2);
    padding: var(--op-space-3) var(--op-space-4);
    border-left: 3px solid var(--color);
    border-radius: var(--op-radius-sm);
    // El texto va en tinta: el color lo dicen el borde, el fondo y el icono.
    color: var(--op-text);
    font-size: var(--op-font-sm);
    text-align: left;

    &--separado {
      margin: var(--op-space-3) 0;
    }

    &--info {
      background: var(--op-info-bg);
      --color: var(--op-info-fg);
    }

    &--exito {
      background: var(--op-success-bg);
      --color: var(--op-success-fg);
    }

    &--advertencia {
      background: var(--op-warning-bg);
      --color: var(--op-warning-fg);
    }

    &--error {
      background: var(--op-error-bg);
      --color: var(--op-error-fg);
    }

    &__icono {
      flex-shrink: 0;
      margin-top: 0.25em;
      color: var(--color);
    }

    &__texto {
      flex: 1;
      min-width: 0;
      overflow-wrap: anywhere;

      :global(p) {
        margin: 0;
      }

      // Un enlace no puede distinguirse solo por el color, y menos sobre un fondo de color.
      :global(a) {
        color: inherit;
        text-decoration: underline;
      }

      :global(p + p) {
        margin-top: var(--op-space-2);
      }
    }
  }
</style>
