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
  RevertirModal.svelte — Devuelve un radicado al paso anterior (T-Fase1,
  RF-FLU-08). POST /api/v1/workflows/{id}/rollback.

  Es un acto que se corrige con otro registro, no uno definitivo (ADR-057 §6,
  CR-001 UI-05): si la devolución fue un error, el radicado se traslada de
  nuevo. Por eso pide motivo (5 a 500 caracteres) y nada más: sin casilla de
  «Entiendo…» y sin decir que no se puede deshacer, que no era cierto. El
  botón usa la variante `primary`; el rojo queda para lo definitivo.

  NOTA DE CONTRATO (verificado contra `workflow/schemas/workflow.py`):
  `POST /workflows/{id}/rollback` EXIGE `{ motivo: string (5..500) }`, contado
  sin los blancos de los extremos — el backend lo asienta de forma atómica
  en `flow_events.comentario` y en `public.audit_log` junto con la mutación. El motivo
  que el operador escribe aquí SÍ queda en la traza de auditoría del
  radicado — por eso se le informa explícitamente.

  Props:
    open  boolean            — controla la visibilidad
    step  FlowStepResponse   — paso activo cuya asignación se revierte

  Eventos:
    on:close    — se cerró sin completar la acción
    on:success  — la reversión se ejecutó; detail = FlowStepResponse del paso anterior
-->
<script>
  import { usarNombresDependencia } from "$lib/stores/dependencias.js";
  const nombresDependencia = usarNombresDependencia();
  import { nombreActual } from "$lib/utils/dependenciaNombre.js";
  import { createEventDispatcher } from "svelte";
  import ConfirmDialog from "$lib/components/ui/ConfirmDialog.svelte";
  import { notifyError, notifySuccess } from "$lib/stores/notifications.js";
  import { mensajeError } from "$lib/utils/apiError.js";

  export let open = false;
  /** @type {import('$lib/types/api.js').FlowStepResponse | null} */
  export let step = null;

  const dispatch = createEventDispatcher();

  let loading = false;

  /** @param {CustomEvent<{ motivo: string }>} e */
  async function submit(e) {
    if (!step || loading) return;

    loading = true;
    try {
      const res = await fetch(
        `/api/v1/workflows/${encodeURIComponent(step.radicado_id)}/rollback`,
        {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ motivo: e.detail.motivo }),
        },
      );
      const result = await res.json().catch(() => ({}));
      if (!res.ok) {
        const porDefecto =
          {
            409: "Este radicado no se puede devolver en su estado actual.",
            422: "El motivo de la devolución no es válido.",
          }[res.status] ?? "No se pudo devolver el radicado al paso anterior.";
        notifyError(mensajeError(result, porDefecto));
        return;
      }

      notifySuccess(`El radicado ${step.tracking_number} volvió al paso anterior.`);
      dispatch("success", result);
    } catch (err) {
      notifyError(mensajeError(err, "No se pudo devolver el radicado al paso anterior."));
    } finally {
      loading = false;
    }
  }
</script>

<ConfirmDialog
  {open}
  nivel={2}
  titulo="Devolver al paso anterior"
  accion="Devolver"
  icono="fas fa-rotate-left"
  cargando={loading}
  bloqueado={!step}
  motivoId="revertir-motivo"
  motivoEtiqueta="Motivo de la devolución"
  motivoPlaceholder="Ej. Se asignó a la dependencia equivocada."
  motivoAyuda="Queda registrado en la traza del radicado."
  on:confirmar={submit}
  on:close={() => dispatch("close")}
>
  {#if step}
    <p>
      El radicado <strong>{step.tracking_number}</strong> sale de {nombreActual(
        step.to_dept_code,
        step.to_dept,
        $nombresDependencia,
      )} y vuelve a quien lo tenía antes. Si fue un error, puede trasladarlo de nuevo.
    </p>
  {/if}
</ConfirmDialog>
