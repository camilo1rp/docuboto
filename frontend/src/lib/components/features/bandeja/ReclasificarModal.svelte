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
  Reclasificar el nivel de seguridad (RF-SEG-08, Ley 1712), o solicitar la
  desclasificación cuando bajar el nivel exige una segunda persona (ADR-039).
-->
<script>
  import { createEventDispatcher } from "svelte";
  import { notifyError, notifySuccess } from "$lib/stores/notifications.js";
  import { mensajeError } from "$lib/utils/apiError.js";
  import { NIVEL_OPTIONS } from "$lib/utils/nivelSeguridad.js";
  import {
    causalDe,
    causalesParaNivel,
    llevaPlazo,
    requiereSegundaPersona,
    validarClasificacion,
  } from "$lib/utils/reserva.js";
  import Button from "$lib/components/ui/Button.svelte";
  import FormField from "$lib/components/ui/FormField.svelte";
  import Modal from "$lib/components/ui/Modal.svelte";

  export let open = false;
  /** @type {import('$lib/types/api.js').DocumentResponse|null} */
  export let radicado = null;
  /** Catálogo cerrado de causales; `null` si no cargó. @type {any} */
  export let catalogoCausales = null;
  /** @type {number} */
  export let umbralDobleFirma;
  /** @type {number} */
  export let plazoMaxMeses;

  const dispatch = createEventDispatcher();
  const cerrar = () => dispatch("close");

  let reclasificarNivel = "";
  let reclasificarMotivo = "";
  let reclasificarMotivoError = "";
  let reclasificarCausal = "";
  let reclasificarFundamento = "";
  let reclasificarFundamentoError = "";
  let reclasificarPlazo = "";
  let reclasificarCausalError = "";
  let reclasificarPlazoError = "";
  let reclasificarLoading = false;

  // El formulario empieza limpio en cada apertura.
  let abierto = false;
  $: if (open !== abierto) {
    abierto = open;
    if (open) reiniciar();
  }

  function reiniciar() {
    // Preseleccionar el nivel actual del radicado (o "1" si no tiene)
    reclasificarNivel = String(radicado?.nivel_seguridad ?? "1");
    reclasificarMotivo = "";
    reclasificarMotivoError = "";
    reclasificarCausal = "";
    reclasificarFundamento = "";
    reclasificarFundamentoError = "";
    reclasificarPlazo = "";
    reclasificarCausalError = "";
    reclasificarPlazoError = "";
  }

  // Nivel seleccionado como entero (para mostrar/ocultar campos opcionales de reserva en template)
  $: nivelReclasificarInt = parseInt(reclasificarNivel, 10) || 0;
  $: opcionesCausalReserva = causalesParaNivel(catalogoCausales, nivelReclasificarInt);
  // Al cambiar el nivel de destino, una causal de la otra categoría deja de valer.
  $: if (reclasificarCausal && !opcionesCausalReserva.some((o) => o.value === reclasificarCausal)) {
    reclasificarCausal = "";
  }
  $: causalElegida = causalDe(catalogoCausales, reclasificarCausal);
  $: esSolicitudDesclasificacion = requiereSegundaPersona(
    Number(radicado?.nivel_seguridad ?? 0),
    nivelReclasificarInt,
    umbralDobleFirma,
  );

  /**
   * Envía la reclasificación: PATCH /api/v1/documents/{id}/security-level, o la
   * solicitud de desclasificación, POST /api/v1/documents/{id}/desclasificacion.
   * Valida en cliente antes de enviar; traduce 404/403/422 a mensajes claros.
   */
  async function reclasificar() {
    if (!radicado || reclasificarLoading) return;

    reclasificarMotivoError = "";
    reclasificarFundamentoError = "";
    reclasificarCausalError = "";
    reclasificarPlazoError = "";
    const nivelInt = parseInt(reclasificarNivel, 10);

    if (!reclasificarNivel || ![1, 2, 3].includes(nivelInt)) {
      notifyError("Seleccione un nivel de seguridad válido.");
      return;
    }
    // Bajar desde el nivel que exige segunda persona NO es un PATCH: es una
    // solicitud que otra persona debe aprobar (ADR-039). Cambia el endpoint, el
    // mínimo del motivo y el aviso final; las reglas de la causal son las mismas.
    const esSolicitud = esSolicitudDesclasificacion;
    if (!reclasificarMotivo.trim()) {
      reclasificarMotivoError = "El motivo de la reclasificación es obligatorio.";
      return;
    }
    if (esSolicitud && reclasificarMotivo.trim().length < 10) {
      reclasificarMotivoError = "El motivo debe tener al menos 10 caracteres.";
      return;
    }
    // La causal es del catálogo cerrado (Ley 1712 arts. 18-19) y el plazo solo
    // aplica al art. 19; el fundamento jurídico es obligatorio desde Reservada.
    // La fuente de verdad sigue siendo el validador del backend: esto solo ahorra
    // el viaje y deja el error junto al campo que lo causa.
    const errores = validarClasificacion({
      nivel: nivelInt,
      causal: reclasificarCausal,
      fundamento: reclasificarFundamento,
      plazo: reclasificarPlazo,
      catalogo: catalogoCausales,
      plazoMax: plazoMaxMeses,
    });
    if (errores.causal || errores.fundamento || errores.plazo) {
      reclasificarCausalError = errores.causal ?? "";
      reclasificarFundamentoError = errores.fundamento ?? "";
      reclasificarPlazoError = errores.plazo ?? "";
      return;
    }

    reclasificarLoading = true;
    try {
      /** @type {Record<string, unknown>} */
      const reqBody = {
        nivel_seguridad: nivelInt,
        motivo: reclasificarMotivo.trim(),
      };
      // Reservada/clasificada llevan causal y fundamento; el plazo, solo la causal
      // del art. 19 (la clasificada no tiene plazo y el backend lo rechaza).
      if (nivelInt >= 2) {
        reqBody.causal_reserva = reclasificarCausal;
        reqBody.fundamento_juridico = reclasificarFundamento.trim();
        if (llevaPlazo(causalDe(catalogoCausales, reclasificarCausal))) {
          reqBody.plazo_reserva_meses = parseInt(reclasificarPlazo.trim(), 10);
        }
      }

      const id = encodeURIComponent(radicado.id);
      const res = await fetch(
        esSolicitud
          ? `/api/v1/documents/${id}/desclasificacion`
          : `/api/v1/documents/${id}/security-level`,
        {
          method: esSolicitud ? "POST" : "PATCH",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(reqBody),
        },
      );
      const result = await res.json().catch(() => ({}));

      if (res.ok && esSolicitud) {
        notifySuccess(
          "Solicitud enviada. El nivel del radicado no cambia hasta que otra persona la apruebe.",
        );
        cerrar();
      } else if (res.ok) {
        notifySuccess("Nivel de seguridad reclasificado correctamente.");
        // Actualizar el nivel en el detalle local para reflejar el cambio inmediato
        dispatch("nivel", nivelInt);
        cerrar();
      } else if (res.status === 403) {
        notifyError(
          mensajeError(result, "No tiene el nivel de acceso para asignar ese nivel de seguridad."),
        );
        cerrar();
      } else if (res.status === 404) {
        notifyError(
          mensajeError(result, "No fue posible reclasificar el radicado o no tiene acceso a él."),
        );
        cerrar();
      } else {
        // 409 (`desclasificacion_requiere_aprobacion`, `desclasificacion_pendiente`,
        // `nivel_cambio`…) y 422 llevan su mensaje en español en apiError.js.
        notifyError(mensajeError(result, "No se pudo reclasificar el nivel de seguridad."));
      }
    } catch {
      notifyError("No se pudo conectar. Intente de nuevo.");
    } finally {
      reclasificarLoading = false;
    }
  }
</script>

<Modal {open} title="Reclasificar nivel de seguridad" size="md" on:close={cerrar}>
  <p class="modal-desc">
    Reclasifica el nivel de seguridad del radicado
    <strong>{radicado?.tracking_number ?? ""}</strong>. El motivo es obligatorio como acto de
    reserva motivado (Ley 1712 de 2014).
  </p>
  <div class="modal-form">
    <FormField
      id="reclasificar-nivel"
      label="Nivel de seguridad"
      type="select"
      bind:value={reclasificarNivel}
      required={true}
      options={NIVEL_OPTIONS}
      hint="Al elegir Reservada o Clasificada se solicitan datos adicionales de reserva."
    />
    <FormField
      id="reclasificar-motivo"
      label="Motivo"
      type="textarea"
      bind:value={reclasificarMotivo}
      required={true}
      rows={4}
      placeholder="Explique el acto de reserva motivado que justifica este nivel de seguridad…"
      error={reclasificarMotivoError}
      hint="Campo obligatorio. Registre el fundamento que justifica la clasificación."
    />
    <!--
      aria-live="polite": anuncia a lectores de pantalla la aparición de los campos
      de reserva cuando el nivel cambia a Reservada (2) o Clasificada (3).
      WCAG 4.1.3 — los cambios de contenido dinámico deben ser perceptibles.
    -->
    <div aria-live="polite">
      {#if esSolicitudDesclasificacion}
        <p class="modal-desc" role="note">
          Este radicado está <strong>clasificado</strong>: bajar su nivel no es inmediato. Se
          enviará una <strong>solicitud</strong> que debe aprobar otra persona con permiso de aprobación;
          mientras tanto el nivel no cambia.
        </p>
      {/if}
      {#if nivelReclasificarInt >= 2}
        {#if !catalogoCausales}
          <p class="modal-desc" role="alert">
            No se pudo cargar el catálogo de causales de reserva (Ley 1712 de 2014). Sin él no se
            puede reservar ni clasificar: recargue la página e intente de nuevo.
          </p>
        {:else}
          <div class="modal-form">
            <FormField
              id="reclasificar-causal"
              label="Causal de reserva"
              type="select"
              required
              bind:value={reclasificarCausal}
              options={opcionesCausalReserva}
              placeholder="Seleccione la causal…"
              error={reclasificarCausalError}
              hint={nivelReclasificarInt === 3
                ? "Información clasificada: causales del artículo 18 de la Ley 1712 de 2014."
                : "Información reservada: causales del artículo 19 de la Ley 1712 de 2014."}
            />
            <FormField
              id="reclasificar-fundamento"
              label="Fundamento jurídico"
              type="text"
              required
              bind:value={reclasificarFundamento}
              error={reclasificarFundamentoError}
              placeholder="Ej. Ley 1581 de 2012, art. 5"
              hint="Obligatorio: la norma especial concreta que sustenta la reserva. Es interno y no se publica. Máx. 300 caracteres."
            />
            {#if llevaPlazo(causalElegida)}
              <FormField
                id="reclasificar-plazo"
                label="Plazo de reserva en meses"
                type="text"
                required
                inputmode="numeric"
                bind:value={reclasificarPlazo}
                error={reclasificarPlazoError}
                placeholder="Ej. 60"
                hint={`Obligatorio para el artículo 19: número entero de 1 a ${plazoMaxMeses} meses (15 años, art. 22).`}
              />
            {/if}
          </div>
        {/if}
      {/if}
    </div>
  </div>
  <svelte:fragment slot="footer">
    <Button
      variant="primary"
      size="sm"
      loading={reclasificarLoading}
      disabled={reclasificarLoading}
      on:click={reclasificar}
    >
      <i class="fas fa-shield-alt" aria-hidden="true"></i>
      {esSolicitudDesclasificacion ? "Solicitar desclasificación" : "Confirmar reclasificación"}
    </Button>
    <Button variant="ghost" size="sm" disabled={reclasificarLoading} on:click={cerrar}>
      Cancelar
    </Button>
  </svelte:fragment>
</Modal>

<style lang="scss">
  @use "./modal";
</style>
