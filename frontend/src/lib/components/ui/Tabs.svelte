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
  Tabs.svelte — las pestañas de la aplicación (CR-001 UI-64).

  Solo pinta la lista; cada pantalla pinta sus paneles con los `id` que esperan
  `aria-controls` y `aria-labelledby`: `{prefijo}panel-{id}` y `{prefijo}tab-{id}`.

  Teclado (patrón APG): flechas, Inicio y Fin mueven el foco y activan. Si la
  pestaña es un enlace (`href`), solo mueven el foco: activar es navegar, y eso lo
  decide Intro.
-->
<script>
  import { createEventDispatcher } from "svelte";

  /** @typedef {{ id: string, label: string, icon?: string, href?: string }} Pestana */

  /** Nombre de la lista para un lector de pantalla. */
  export let label = "";
  /** @type {Pestana[]} */
  export let tabs = [];
  export let activa = "";
  export let prefijo = "";
  /** `false` si las pestañas cambian un filtro y no hay un panel por cada una. */
  export let conPaneles = true;

  const dispatch = createEventDispatcher();

  /** @param {string} id */
  function elegir(id) {
    if (id === activa) return;
    activa = id;
    dispatch("cambio", id);
  }

  /** @param {KeyboardEvent} e @param {number} i */
  function tecla(e, i) {
    const destino = {
      ArrowRight: (i + 1) % tabs.length,
      ArrowLeft: (i - 1 + tabs.length) % tabs.length,
      Home: 0,
      End: tabs.length - 1,
    }[e.key];
    if (destino === undefined) return;
    e.preventDefault();
    const tab = tabs[destino];
    if (!tab.href) elegir(tab.id);
    document.getElementById(`${prefijo}tab-${tab.id}`)?.focus();
  }

  /** «fa-x» y «fas fa-x» valen igual. @param {string} icon */
  const claseIcono = (icon) => (/^fa[srlb]? /.test(icon) ? icon : `fas ${icon}`);
</script>

<div class="op-tabs" role="tablist" aria-label={label}>
  {#each tabs as tab, i (tab.id)}
    <!-- svelte-ignore a11y-no-static-element-interactions -->
    <svelte:element
      this={tab.href ? "a" : "button"}
      id="{prefijo}tab-{tab.id}"
      class="op-tabs__tab"
      class:op-tabs__tab--activa={tab.id === activa}
      type={tab.href ? undefined : "button"}
      href={tab.href}
      role="tab"
      aria-selected={tab.id === activa}
      aria-controls={conPaneles ? `${prefijo}panel-${tab.id}` : undefined}
      tabindex={tab.id === activa ? 0 : -1}
      on:click={() => !tab.href && elegir(tab.id)}
      on:keydown={(/** @type {KeyboardEvent} */ e) => tecla(e, i)}
    >
      {#if tab.icon}<i class={claseIcono(tab.icon)} aria-hidden="true"></i>{/if}
      {tab.label}
    </svelte:element>
  {/each}
</div>

<style lang="scss">
  // `op-`: Bulma trae su propia clase `.tabs`, que reparte las pestañas a lo ancho.
  .op-tabs {
    display: flex;
    flex-shrink: 0;
    overflow-x: auto;
    // Sin bloque contenedor propio, un `position: absolute` de dentro se resuelve
    // contra el documento y este `overflow` no lo alcanza.
    position: relative;
    border-bottom: 2px solid var(--op-border);
    background: var(--op-surface);
    scrollbar-width: none;

    &::-webkit-scrollbar {
      display: none;
    }

    &__tab {
      display: inline-flex;
      align-items: center;
      gap: var(--op-space-2);
      padding: var(--op-space-3) var(--op-space-4);
      border: none;
      background: none;
      color: var(--op-text-secondary);
      font-family: inherit;
      font-size: var(--op-font-sm);
      font-weight: var(--op-weight-medium);
      text-decoration: none;
      white-space: nowrap;
      cursor: pointer;

      @media (pointer: coarse) {
        min-height: 44px;
      }

      i {
        font-size: var(--op-font-xs);
      }

      &:hover {
        background: var(--op-bg);
        color: var(--op-text);
      }

      &:focus-visible {
        outline: 2px solid var(--op-primary);
        outline-offset: -2px;
      }

      &--activa {
        // Por dentro: por fuera la recorta el `overflow` de la lista.
        box-shadow: inset 0 -3px 0 var(--op-primary);
        color: var(--op-primary-dark);
        font-weight: var(--op-weight-bold);
      }
    }
  }
</style>
