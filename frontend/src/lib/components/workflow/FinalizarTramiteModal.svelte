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
  FinalizarTramiteModal.svelte — Finaliza el trámite de un radicado (ADR-028).
  POST /api/v1/workflows/{id}/finalizar.

  Es el ÚNICO acto que cierra un radicado y NO se deshace: cierra el paso
  activo y el radicado pasa a `closed` (terminal). Mismo patrón que
  RevertirModal para los actos irreversibles: comentario obligatorio
  (5-500 caracteres, queda en la traza) + casilla de confirmación explícita
  antes de habilitar el botón, que usa la variante `danger`.

  Solo se abre para el POSEEDOR del paso activo (ver $lib/utils/tenencia.js);
  el backend re-valida y un no-poseedor recibe 404 `no_active_step`.

  Pide `motivo_cierre` (obligatorio: respondido | nrr | traslado_competencia |
  otro) además del comentario; el backend da 422 si falta.

  Props:
    open  boolean            — visibilidad
    step  FlowStepResponse   — paso activo que se cierra (o el último `completed`
                               cuando el poseedor cierra un radicado sin paso activo)

  Eventos:
    on:close    — se cerró sin completar el acto
    on:success  — el trámite quedó finalizado; detail = FlowStepResponse
-->
<script>
  import { usarNombresDependencia } from "$lib/stores/dependencias.js";
  const nombresDependencia = usarNombresDependencia();
  import { nombreActual } from "$lib/utils/dependenciaNombre.js";
  import { createEventDispatcher, tick } from "svelte";
  import ConfirmDialog from "$lib/components/ui/ConfirmDialog.svelte";
  import FormField from "$lib/components/ui/FormField.svelte";
  import { notifyError, notifySuccess } from "$lib/stores/notifications.js";
  import { mensajeError } from "$lib/utils/apiError.js";
  import { FINALIZAR_COMENTARIO_MAX, MOTIVOS_CIERRE, esMotivoCierre } from "$lib/utils/tenencia.js";

  export let open = false;
  /** @type {import('$lib/types/api.js').FlowStepResponse | null} */
  export let step = null;

  const dispatch = createEventDispatcher();

  let motivoCierre = "";
  let motivoError = "";
  let loading = false;

  $: if (open) resetForm();

  function resetForm() {
    motivoCierre = "";
    motivoError = "";
  }

  /** @param {CustomEvent<{ motivo: string }>} e */
  async function submit(e) {
    if (!step || loading) return;

    motivoError = "";
    if (!esMotivoCierre(motivoCierre)) {
      motivoError = "Seleccione el motivo de cierre.";
      tick().then(() => {
        document.getElementById("finalizar-motivo")?.focus();
      });
      return;
    }

    loading = true;
    try {
      const res = await fetch(
        `/api/v1/workflows/${encodeURIComponent(step.radicado_id)}/finalizar`,
        {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ comentario: e.detail.motivo, motivo_cierre: motivoCierre }),
        },
      );
      const result = await res.json().catch(() => ({}));
      if (res.status === 403) {
        notifyError("Finalizar exige permiso de trámite con nivel de creación; no lo tiene.");
        return;
      }
      if (!res.ok) {
        const porDefecto =
          {
            409: "No se puede finalizar este radicado en su estado actual.",
            422: "El motivo o el comentario de cierre no son válidos.",
          }[res.status] ?? "No se pudo finalizar el trámite.";
        notifyError(mensajeError(result, porDefecto));
        return;
      }

      notifySuccess(`Se finalizó el trámite de ${step.tracking_number}.`);
      dispatch("success", result);
    } catch (err) {
      notifyError(mensajeError(err, "No se pudo finalizar el trámite."));
    } finally {
      loading = false;
    }
  }
</script>

<ConfirmDialog
  {open}
  titulo="Finalizar trámite"
  accion="Finalizar trámite"
  icono="fas fa-flag-checkered"
  definitivo
  conMotivo
  cargando={loading}
  bloqueado={!step}
  motivoId="finalizar-comentario"
  motivoEtiqueta="Comentario de cierre"
  motivoMax={FINALIZAR_COMENTARIO_MAX}
  motivoPlaceholder="Ej. Se respondió la solicitud y no hay más actuaciones pendientes."
  motivoAyuda="Queda registrado en la traza del radicado."
  on:confirmar={submit}
  on:close={() => dispatch("close")}
>
  {#if step}
    <p>
      El radicado <strong>{step.tracking_number}</strong> ({step.status === "completed"
        ? "último paso en"
        : "actualmente en"}
      {nombreActual(step.to_dept_code, step.to_dept, $nombresDependencia)}) pasa a
      <strong>Cerrado</strong> y nadie podrá tramitarlo más.
    </p>
  {/if}
  <FormField
    slot="campos"
    id="finalizar-motivo"
    label="Motivo de cierre"
    type="select"
    bind:value={motivoCierre}
    required={true}
    options={MOTIVOS_CIERRE}
    placeholder="Seleccione el motivo"
    error={motivoError}
    on:change={() => (motivoError = "")}
  />
</ConfirmDialog>
