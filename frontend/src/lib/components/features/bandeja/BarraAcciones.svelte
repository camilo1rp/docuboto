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
  Acciones del pie del cajón de la Bandeja (CR-001 UI-41).

  Una acción principal según el estado, «Responder» siempre a la vista en una entrada y
  el resto en «Más» (UI-43): nueve botones del mismo peso no dicen qué toca hacer.

  Decide qué se OFRECE, según los permisos y la tenencia del paso; quien ejecuta es
  la página. La interfaz filtra y el backend re-valida (D-05, ADR-013/020/028).
-->
<script>
  import { createEventDispatcher } from "svelte";
  import { permissions, permissionLevels, userId, sessionUser } from "$lib/stores/auth.js";
  import { notifyError } from "$lib/stores/notifications.js";
  import { admiteAnulacion } from "$lib/utils/anulacion.js";
  import {
    codigosDeDependenciasDelUsuario,
    puedeMarcarEnTramite,
    puedeFinalizarTramite,
    puedeDevolver,
    puedeAsignarAFlujo,
    esPoseedor,
    tieneACargo,
  } from "$lib/utils/tenencia.js";
  import Button from "$lib/components/ui/Button.svelte";
  import TrasladarModal from "$lib/components/workflow/TrasladarModal.svelte";

  /** @type {import('$lib/types/api.js').DocumentResponse|null} */
  export let doc = null;
  /** @type {import('$lib/types/api.js').FlowStepResponse|null} */
  export let currentStep = null;
  /** `null` = no se sabe: no se ofrece asignar. @type {boolean|null} */
  export let hasActiveStep = null;
  export let hasActiveStepLoading = false;
  /** @type {any} */
  export let historialPasos = [];
  /** Nivel desde el que bajar exige una segunda persona. @type {number} */
  export let umbralDobleFirma;
  export let canAnular = false;
  export let canReclasificar = false;
  export let ocupado = false;
  /** Destinos del traslado. @type {Array<{value: string; label: string}>} */
  export let dependencias = [];

  const dispatch = createEventDispatcher();

  $: misDependencias = codigosDeDependenciasDelUsuario($sessionUser);
  $: canManage = $permissions.includes("PERM_RADI") || $permissions.includes("PERM_RADI_ENTRADA");

  // Una cadena de firmas se abre sobre lo que la entidad PRODUCE: una Salida o
  // un Interno. Sobre una Entrada no —el documento lo firmó quien lo envió, y
  // que la entidad receptora lo firme no significa nada—.
  //
  // Coincide hoy con `admiteAnulacion` en los mismos dos tipos, y se escribe
  // aparte a propósito: son dos reglas distintas que hoy dan el mismo conjunto
  // —aquella dice «solo se anula el registro propio», esta «solo se firma lo
  // propio»—. Fundirlas ataría dos cosas que pueden dejar de coincidir, y
  // entonces cambiar una movería la otra sin que nadie lo pidiera.
  const admiteCadenaFirma = (d) => d?.doc_type === "S" || d?.doc_type === "I";
  // El backend gatea /devolver con PERM_TRAMITAR (como assign/transfer/complete),
  // no con PERM_RADI: espejar otro permiso mostraba el botón a quien recibía 403
  // y lo escondía a quien sí podía usarlo.
  $: canDevolver = $permissions.includes("PERM_TRAMITAR");
  // Responder abre un borrador ligado, y el servidor pide PERM_RADI para crearlo.
  $: canResponder = $permissions.includes("PERM_RADI");
  $: aCargo = tieneACargo({
    hayPaso: hasActiveStep,
    step: currentStep,
    historial: historialPasos,
    registeredBy: doc?.registered_by,
    userId: $userId,
    dependencias: misDependencias,
  });
  /** Se avisa antes de redactar: el servidor no dejaría terminar la respuesta. */
  function responder() {
    if (aCargo === false) {
      notifyError("Solo puede responder quien tiene el radicado a cargo. Pida que se lo asignen.");
      return;
    }
    dispatch("responder");
  }
  $: canVoBo = $permissions.includes("PERM_RADI");
  // El router de cadenas de firma exige PERM_FIRMA (RF-FIR-12); ver el
  // radicado, PERM_RADI. Pedir los dos es lo que el acto necesita: ni menos
  // —ofrecería un botón que da 403— ni más.
  $: canAbrirCadenaFirma =
    $permissions.includes("PERM_FIRMA") && $permissions.includes("PERM_RADI");
  $: canTramitarPaso = $permissions.includes("PERM_TRAMITAR");
  $: canDevolverInDrawer = canDevolver && puedeDevolver(currentStep, $userId, misDependencias);
  $: canMarcarEnTramite =
    canTramitarPaso && puedeMarcarEnTramite(currentStep, $userId, misDependencias);
  // «Finalizar»: PERM_TRAMITAR a nivel >=3 (min_crud=3; con 2 el backend da 403)
  // Y tenencia: paso activo propio, o —sin paso activo— haber poseído el último
  // paso completado de un radicado no terminal (R12).
  $: nivelTramitar = $permissionLevels["PERM_TRAMITAR"] ?? 0;
  $: canFinalizarTramite = puedeFinalizarTramite({
    nivel: nivelTramitar,
    step: currentStep,
    historial: historialPasos,
    radicadoStatus: doc?.status,
    userId: $userId,
    dependencias: misDependencias,
  });
  // Acto de publicación (Ley 1712 art. 12): el backend exige PERM_RECLASIFICAR
  // con nivel de ESCRITURA (min_crud=3) — publicar y clasificar son las dos
  // caras de la misma competencia sobre el régimen de acceso. Se refleja el
  // umbral real: ofrecer el botón con permiso de lectura produciría un 403 al
  // pulsarlo, y pedir de más lo escondería a quien sí puede.
  $: canPublicar = ($permissionLevels["PERM_RECLASIFICAR"] ?? 0) >= 3;
  // Disposición final (RF-MET-08, Fase 4 cierre desfase API↔UI): mismo permiso
  // que gatea GET/PATCH /documents/{id}/disposition en el backend.
  $: canDisposicion = $permissions.includes("USUA_PERM_EXPEDIENTE");
  $: canAsignarFlujo = $permissions.includes("PERM_TRAMITAR");
  // ADR-028 R16: sin paso activo solo reparte quien poseía el último paso
  // completado o, sin pasos, quien radicó (`registered_by`; nulo => nadie).
  $: canAsignarSinPaso =
    canAsignarFlujo &&
    puedeAsignarAFlujo({
      step: currentStep,
      historial: historialPasos,
      radicadoStatus: doc?.status,
      registeredBy: doc?.registered_by,
      userId: $userId,
      dependencias: misDependencias,
    });

  let trasladoAbierto = false;
  $: canTrasladar = canTramitarPaso && esPoseedor(currentStep, $userId, misDependencias);
  $: abierto = doc?.status !== "closed" && doc?.status !== "anulado";

  /**
   * @typedef {{ id: string, etiqueta: string, icono: string, si: boolean,
   *             hacer?: () => void, peligro?: boolean }} Accion
   */
  /** En orden: la primera disponible de las marcadas como principal es la que toca. */
  /** @type {Accion[]} */
  $: acciones = !doc
    ? []
    : [
        {
          id: "tramitar",
          etiqueta: "Recibir",
          icono: "fa-play",
          si: canMarcarEnTramite,
        },
        {
          id: "responder",
          etiqueta: "Responder",
          icono: "fa-reply",
          si: canManage && canResponder && doc.doc_type === "E",
          hacer: responder,
        },
        {
          id: "finalizar",
          etiqueta: "Finalizar trámite",
          icono: "fa-flag-checkered",
          si: canFinalizarTramite,
        },
        {
          // T-ASIGNAR: solo radicados SIN paso; los que ya tienen uno se trasladan.
          id: "asignar",
          etiqueta: "Asignar a flujo",
          icono: "fa-inbox",
          si: canAsignarSinPaso && !hasActiveStepLoading && hasActiveStep === false,
        },
        {
          id: "trasladar",
          etiqueta: "Trasladar",
          icono: "fa-arrow-right",
          si: canTrasladar,
          hacer: () => (trasladoAbierto = true),
        },
        // Lo gatea PERM_TRAMITAR en el backend, no PERM_RADI: quien tramita sin ser
        // radicador también lo necesita.
        { id: "devolver", etiqueta: "Devolver", icono: "fa-undo", si: canDevolverInDrawer },
        {
          id: "vistoBueno",
          etiqueta: "Visto bueno",
          icono: "fa-check-double",
          si: canManage && canVoBo && doc.status === "in_progress",
        },
        {
          id: "crearCadena",
          etiqueta: "Cadena de vistos buenos",
          icono: "fa-users",
          si: canManage && canVoBo && doc.status === "in_progress",
        },
        {
          id: "cadenaFirmas",
          etiqueta: "Cadena de firmas",
          icono: "fa-file-signature",
          si:
            canManage && canAbrirCadenaFirma && admiteCadenaFirma(doc) && doc.status !== "anulado",
        },
        {
          id: "reclasificar",
          etiqueta:
            Number(doc.nivel_seguridad ?? 0) >= umbralDobleFirma
              ? "Reclasificar / solicitar desclasificación"
              : "Reclasificar nivel",
          icono: "fa-shield-alt",
          si: canReclasificar,
        },
        {
          id: "disposicion",
          etiqueta: "Disposición final",
          icono: "fa-box-archive",
          si: canDisposicion,
        },
        { id: "publicacion", etiqueta: "Publicación", icono: "fa-bullhorn", si: canPublicar },
        {
          id: "anular",
          etiqueta: "Solicitar anulación",
          icono: "fa-ban",
          si: canManage && canAnular && admiteAnulacion(doc) && abierto,
          peligro: true,
        },
      ].filter((a) => a.si);

  const PRINCIPALES = ["tramitar", "responder", "finalizar", "asignar"];
  // «Responder» solo es lo que toca si se tiene a cargo y sigue abierto; si no, queda a la
  // vista sin destacar, y al pulsarlo dice por qué no se puede.
  $: principal = acciones.find(
    (a) => PRINCIPALES.includes(a.id) && (a.id !== "responder" || (aCargo === true && abierto)),
  );
  $: aLaVista = acciones.filter((a) => a === principal || a.id === "responder");
  $: enMas = acciones.filter((a) => !aLaVista.includes(a));

  /** @type {HTMLDetailsElement|undefined} */
  let menu;
  const cerrarMenu = () => menu && (menu.open = false);

  /** @param {Accion} a */
  function ejecutar(a) {
    cerrarMenu();
    if (a.hacer) a.hacer();
    else dispatch(a.id);
  }

  /** Escape cierra el menú, no el cajón que lo contiene. @param {KeyboardEvent} e */
  function teclaEnMenu(e) {
    if (e.key !== "Escape" || !menu?.open) return;
    e.stopPropagation();
    cerrarMenu();
    menu.querySelector("summary")?.focus();
  }
</script>

<svelte:window
  on:click={(e) => {
    if (menu?.open && !menu.contains(/** @type {Node} */ (e.target))) cerrarMenu();
  }}
/>

{#each aLaVista as a (a.id)}
  <Button
    variant={a === principal ? "primary" : "secondary"}
    size="sm"
    disabled={ocupado}
    on:click={() => ejecutar(a)}
  >
    <i class="fas {a.icono}" aria-hidden="true"></i>
    {a.etiqueta}
  </Button>
{/each}
{#if enMas.length > 0}
  <!-- svelte-ignore a11y-no-noninteractive-element-interactions -->
  <details class="mas" bind:this={menu} on:keydown={teclaEnMenu}>
    <summary class="mas__boton">
      Más
      <i class="fas fa-chevron-up" aria-hidden="true"></i>
    </summary>
    <ul class="mas__lista">
      {#each enMas as a (a.id)}
        <li>
          <button
            type="button"
            class="mas__accion"
            class:mas__accion--peligro={a.peligro}
            disabled={ocupado}
            on:click={() => ejecutar(a)}
          >
            <i class="fas {a.icono}" aria-hidden="true"></i>
            {a.etiqueta}
          </button>
        </li>
      {/each}
    </ul>
  </details>
{/if}
<Button variant="ghost" size="sm" on:click={() => dispatch("cerrar")}>Cerrar</Button>

{#if canTrasladar}
  <TrasladarModal
    open={trasladoAbierto}
    step={currentStep}
    vence={doc?.due_date ?? null}
    {dependencias}
    on:close={() => (trasladoAbierto = false)}
    on:success={() => {
      trasladoAbierto = false;
      dispatch("trasladado");
    }}
  />
{/if}

<style lang="scss">
  .mas {
    position: relative;

    &__boton {
      display: inline-flex;
      align-items: center;
      gap: var(--op-space-1);
      height: 100%;
      min-height: 28px;
      padding: 0 var(--op-space-3);
      border: 1px solid var(--op-control-border);
      border-radius: var(--op-radius-sm);
      background: var(--op-surface);
      color: var(--op-text);
      font-size: var(--op-font-xs);
      font-weight: var(--op-weight-medium);
      list-style: none;
      cursor: pointer;

      &::-webkit-details-marker {
        display: none;
      }
      &:hover {
        background: var(--op-bg);
      }
      &:focus-visible {
        outline: 2px solid var(--op-primary);
        outline-offset: 2px;
      }
      @media (pointer: coarse) {
        min-height: 44px;
      }
    }

    // El pie está abajo del cajón: el menú abre hacia arriba.
    &__lista {
      position: absolute;
      right: 0;
      bottom: calc(100% + var(--op-space-1));
      z-index: 1;
      min-width: 240px;
      max-height: 60vh;
      overflow-y: auto;
      margin: 0;
      padding: var(--op-space-1);
      list-style: none;
      background: var(--op-surface);
      border: 1px solid var(--op-border);
      border-radius: var(--op-radius-sm);
      box-shadow: var(--op-shadow-lg);
    }

    &__accion {
      display: flex;
      align-items: center;
      gap: var(--op-space-2);
      width: 100%;
      min-height: 36px;
      padding: 0 var(--op-space-3);
      border: 0;
      border-radius: var(--op-radius-sm);
      background: none;
      color: var(--op-text);
      font: inherit;
      font-size: var(--op-font-sm);
      text-align: left;
      cursor: pointer;

      &:hover:not(:disabled) {
        background: var(--op-bg);
      }
      &:focus-visible {
        outline: 2px solid var(--op-primary);
        outline-offset: -2px;
      }
      &:disabled {
        opacity: 0.5;
        cursor: not-allowed;
      }
      &--peligro {
        color: var(--op-error);
      }
      @media (pointer: coarse) {
        min-height: 44px;
      }
    }
  }
</style>
