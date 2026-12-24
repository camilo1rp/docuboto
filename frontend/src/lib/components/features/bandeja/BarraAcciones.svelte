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
    tieneACargo,
  } from "$lib/utils/tenencia.js";
  import Button from "$lib/components/ui/Button.svelte";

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
  /** Se avisa antes de redactar: el servidor no dejaría terminar la respuesta. */
  function responder() {
    const aCargo = tieneACargo({
      hayPaso: hasActiveStep,
      step: currentStep,
      historial: historialPasos,
      registeredBy: doc?.registered_by,
      userId: $userId,
      dependencias: misDependencias,
    });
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
</script>

{#if doc && !canManage && canDevolverInDrawer}
  <!-- Devolver lo gatea PERM_TRAMITAR en el backend, no PERM_RADI: quien tramita
       sin ser radicador también lo necesita (con PERM_RADI va en el bloque de abajo). -->
  <Button variant="secondary" size="sm" disabled={ocupado} on:click={() => dispatch("devolver")}>
    <i class="fas fa-undo" aria-hidden="true"></i>
    Devolver
  </Button>
{/if}
{#if doc && canManage}
  <!-- T-08b: acciones de operador -->
  {#if canResponder && doc.doc_type === "E"}
    <Button variant="secondary" size="sm" disabled={ocupado} on:click={responder}>
      <i class="fas fa-reply" aria-hidden="true"></i>
      Responder
    </Button>
  {/if}
  {#if canDevolverInDrawer}
    <Button variant="secondary" size="sm" disabled={ocupado} on:click={() => dispatch("devolver")}>
      <i class="fas fa-undo" aria-hidden="true"></i>
      Devolver
    </Button>
  {/if}
  {#if canVoBo && doc.status === "in_progress"}
    <Button
      variant="secondary"
      size="sm"
      disabled={ocupado}
      on:click={() => dispatch("vistoBueno")}
    >
      <i class="fas fa-check-double" aria-hidden="true"></i>
      VoBo
    </Button>
    <Button
      variant="secondary"
      size="sm"
      disabled={ocupado}
      on:click={() => dispatch("crearCadena")}
    >
      <i class="fas fa-users" aria-hidden="true"></i>
      Cadena VoBo
    </Button>
  {/if}
  {#if canAbrirCadenaFirma && admiteCadenaFirma(doc) && doc.status !== "anulado"}
    <Button
      variant="secondary"
      size="sm"
      disabled={ocupado}
      on:click={() => dispatch("cadenaFirmas")}
    >
      <i class="fas fa-file-signature" aria-hidden="true"></i>
      Cadena de firmas
    </Button>
  {/if}
  {#if canAnular && admiteAnulacion(doc) && doc.status !== "closed" && doc.status !== "anulado"}
    <Button variant="danger" size="sm" disabled={ocupado} on:click={() => dispatch("anular")}>
      <i class="fas fa-ban" aria-hidden="true"></i>
      Anular
    </Button>
  {/if}
{/if}
{#if doc && canMarcarEnTramite}
  <Button variant="primary" size="sm" disabled={ocupado} on:click={() => dispatch("tramitar")}>
    <i class="fas fa-play" aria-hidden="true"></i>
    Marcar en trámite
  </Button>
{/if}
{#if doc && canFinalizarTramite}
  <Button variant="secondary" size="sm" disabled={ocupado} on:click={() => dispatch("finalizar")}>
    <i class="fas fa-flag-checkered" aria-hidden="true"></i>
    Finalizar trámite
  </Button>
{/if}
{#if doc && canAsignarSinPaso && !hasActiveStepLoading && hasActiveStep === false}
  <!-- T-ASIGNAR: solo aplica a radicados SIN paso de flujo (ver openDrawer).
       Los que ya tienen uno se trasladan desde el Tablero (Trasladar). -->
  <Button variant="secondary" size="sm" disabled={ocupado} on:click={() => dispatch("asignar")}>
    <i class="fas fa-inbox" aria-hidden="true"></i>
    Asignar a flujo
  </Button>
{/if}
{#if doc && canReclasificar}
  <Button
    variant="secondary"
    size="sm"
    disabled={ocupado}
    on:click={() => dispatch("reclasificar")}
  >
    <i class="fas fa-shield-alt" aria-hidden="true"></i>
    {Number(doc.nivel_seguridad ?? 0) >= umbralDobleFirma
      ? "Reclasificar / solicitar desclasificación"
      : "Reclasificar nivel"}
  </Button>
{/if}
{#if doc && canDisposicion}
  <Button variant="secondary" size="sm" disabled={ocupado} on:click={() => dispatch("disposicion")}>
    <i class="fas fa-box-archive" aria-hidden="true"></i>
    Disposición final
  </Button>
{/if}
{#if doc && canPublicar}
  <Button variant="secondary" size="sm" disabled={ocupado} on:click={() => dispatch("publicacion")}>
    <i class="fas fa-bullhorn" aria-hidden="true"></i>
    Publicación
  </Button>
{/if}
<Button variant="ghost" size="sm" on:click={() => dispatch("cerrar")}>Cerrar</Button>
