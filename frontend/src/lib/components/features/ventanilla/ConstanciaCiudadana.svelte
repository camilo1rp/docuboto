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
  ConstanciaCiudadana.svelte — lo que se lleva quien radicó por la web (CR-001 UI-18).

  El código es lo único con lo que podrá consultar sin identificarse: se copia, se imprime y
  enlaza directo a la consulta. La hoja impresa es esta misma página con otros estilos.

  La ventanilla web NO manda correo: la constancia de `acuse_correo.py` es solo del buzón de
  la entidad. Por eso se dice, en vez de dejar que quien dio su correo la espere.

  Props:
    acuse   { tracking_number, verification_code, dependencia_destino? }
    tenant  string — entidad del portal
    asunto, nombre  string — lo que escribió la persona, para su hoja
    anexos  number — cuántos archivos envió
-->
<script>
  import { onMount, tick } from "svelte";
  import { formatearFechaHora } from "$lib/utils/fecha.js";
  import { enlaceConsulta } from "$lib/utils/codigoConsulta.js";

  /** @type {{ tracking_number: string, verification_code: string, dependencia_destino?: string|null }} */
  export let acuse;
  export let tenant = "";
  export let asunto = "";
  export let nombre = "";
  export let anexos = 0;

  /** Fecha y hora oficiales: el acuse no las trae y las del navegador no lo son. */
  let registrado = "";
  let sitio = "";
  let aviso = "";
  let preparando = false;
  /** @type {HTMLElement|null} */
  let titulo = null;
  /** @type {HTMLElement|null} */
  let codigoEl = null;

  onMount(() => {
    sitio = `${window.location.origin}/consulta`;
    // El formulario que tenía el foco desapareció: sin esto, quien usa lector de pantalla
    // no se entera de que radicó.
    titulo?.focus();
  });

  /** La fecha se pide aquí y no al abrir: solo hace falta en la hoja. */
  async function imprimir() {
    preparando = true;
    try {
      const ruta = `/api/v1/public/${encodeURIComponent(tenant)}/verify/${encodeURIComponent(acuse.verification_code)}`;
      const res = registrado ? null : await fetch(ruta);
      const cuerpo = await res?.json();
      if (res?.ok && cuerpo?.tracking_number === acuse.tracking_number) {
        registrado = cuerpo.registered_at ?? "";
      }
    } catch {
      /* sin fecha: la constancia sirve igual, y la consulta la muestra */
    }
    preparando = false;
    await tick();
    window.print();
  }

  async function copiar() {
    try {
      await navigator.clipboard.writeText(acuse.verification_code);
      aviso = "Código copiado.";
    } catch {
      // Sin permiso o sin portapapeles: se deja seleccionado para copiarlo a mano.
      if (codigoEl) window.getSelection()?.selectAllChildren(codigoEl);
      aviso = "No se pudo copiar solo. El código quedó seleccionado: cópielo a mano.";
    }
  }
</script>

<section class="constancia">
  <h1 class="constancia__titulo constancia__pantalla" bind:this={titulo} tabindex="-1">
    Su documento quedó radicado
  </h1>
  <p class="constancia__impresa constancia__subtitulo">Constancia de radicación</p>

  <dl class="constancia__datos">
    <div>
      <dt>Número de radicado</dt>
      <dd><code class="op-dato">{acuse.tracking_number}</code></dd>
    </div>
    <div>
      <dt>Código de verificación</dt>
      <dd>
        <code class="op-dato constancia__codigo" bind:this={codigoEl}
          >{acuse.verification_code}</code
        >
      </dd>
    </div>
    {#if registrado}
      <div>
        <dt>Fecha y hora de radicación</dt>
        <dd>{formatearFechaHora(registrado)}</dd>
      </div>
    {/if}
    {#if acuse.dependencia_destino}
      <div>
        <dt>Recibido por</dt>
        <dd>{acuse.dependencia_destino}</dd>
      </div>
    {/if}
    {#if asunto}
      <div class="constancia__impresa">
        <dt>Asunto</dt>
        <dd>{asunto}</dd>
      </div>
    {/if}
    {#if nombre}
      <div class="constancia__impresa">
        <dt>Presentado por</dt>
        <dd>{nombre}</dd>
      </div>
    {/if}
    <div class="constancia__impresa">
      <dt>Archivos adjuntos</dt>
      <dd>{anexos === 0 ? "Ninguno" : anexos}</dd>
    </div>
  </dl>

  <p class="constancia__aviso">
    <strong>Guarde el código: lo necesita para consultar su trámite.</strong>
    <span class="constancia__pantalla"
      >Esta constancia no se envía por correo: imprímala o copie el código antes de cerrar la
      página.</span
    >
  </p>

  <div class="constancia__acciones constancia__pantalla">
    <button type="button" class="constancia__boton" on:click={copiar}>
      <i class="fas fa-copy" aria-hidden="true"></i>
      Copiar código
    </button>
    <button type="button" class="constancia__boton" disabled={preparando} on:click={imprimir}>
      <i class="fas fa-print" aria-hidden="true"></i>
      Imprimir constancia
    </button>
    <a
      class="constancia__boton constancia__boton--otro"
      href={enlaceConsulta(acuse.verification_code)}>Consultar mi trámite</a
    >
  </div>
  <p class="constancia__estado constancia__pantalla" role="status">{aviso}</p>

  <p class="constancia__impresa constancia__pie">
    Consulte el estado en {sitio} con el código de verificación. No necesita una cuenta.
  </p>
</section>

<style lang="scss">
  .constancia {
    &__titulo {
      margin: 0 0 var(--op-space-4);
      color: var(--op-text);

      &:focus {
        outline: none;
      }
    }

    &__impresa {
      display: none;
    }

    &__datos {
      display: grid;
      gap: var(--op-space-4);
      margin: 0 0 var(--op-space-4);

      div {
        gap: 4px;

        &:not(.constancia__impresa) {
          display: grid;
        }
      }
      dt {
        font-size: var(--op-font-sm);
        color: var(--op-text-secondary);
      }
      dd {
        margin: 0;
        overflow-wrap: anywhere;
      }
    }

    // Lo único que no puede perder quien radica pesa más que el número.
    &__codigo {
      font-size: 1.15rem;
      font-weight: var(--op-weight-bold);
    }

    &__aviso {
      margin: 0 0 var(--op-space-4);
      padding: var(--op-space-3);
      border-radius: var(--op-radius);
      background: var(--op-primary-light);
      color: var(--op-primary-dark);
      font-size: var(--op-font-sm);

      strong {
        color: inherit;
      }
    }

    &__acciones {
      display: flex;
      flex-wrap: wrap;
      gap: var(--op-space-3);
    }

    &__boton {
      display: inline-flex;
      align-items: center;
      gap: var(--op-space-2);
      min-height: 44px;
      padding: 0 var(--op-space-4);
      border: 1px solid var(--op-primary-dark);
      border-radius: var(--op-radius);
      background: var(--op-primary-dark);
      color: var(--db-ink-inverse);
      font: inherit;
      font-weight: var(--op-weight-medium);
      text-decoration: none;
      cursor: pointer;

      &:hover {
        background: var(--op-brand-700);
      }
      &:focus-visible {
        outline: 2px solid var(--op-primary);
        outline-offset: 2px;
      }
      &--otro {
        background: var(--op-surface);
        color: var(--op-primary-dark);

        &:hover {
          background: var(--op-primary-light);
        }
      }
    }

    &__estado {
      min-height: 1.5em;
      margin: var(--op-space-3) 0 0;
      font-size: var(--op-font-sm);
      color: var(--op-text);
    }
  }

  @media print {
    .constancia {
      &__pantalla {
        display: none;
      }
      &__impresa {
        display: block;
      }
      &__subtitulo {
        margin: 0 0 var(--op-space-5);
        font-size: var(--op-font-xl);
        font-weight: var(--op-weight-bold);
      }
      &__aviso {
        padding: 0;
        background: none;
        color: inherit;
      }
      &__datos div {
        break-inside: avoid;
      }
      &__pie {
        margin-top: var(--op-space-5);
        font-size: var(--op-font-sm);
      }
    }
  }
</style>
