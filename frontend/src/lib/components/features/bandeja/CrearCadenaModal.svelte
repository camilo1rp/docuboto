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
  Crear la cadena de vistos buenos: revisores en orden (T-08c).
-->
<script>
  import { createEventDispatcher } from "svelte";
  import { notifyError, notifySuccess } from "$lib/stores/notifications.js";
  import { mensajeError } from "$lib/utils/apiError.js";
  import Button from "$lib/components/ui/Button.svelte";
  import Loader from "$lib/components/ui/Loader.svelte";
  import Modal from "$lib/components/ui/Modal.svelte";
  import UserPicker from "$lib/components/ui/UserPicker.svelte";

  export let open = false;
  /** @type {import('$lib/types/api.js').DocumentResponse|null} */
  export let radicado = null;
  /** Hay un acto en curso: bloquea también los botones del cajón. */
  export let ocupado = false;
  /** Refresca la bandeja y cierra el detalle. @type {() => Promise<void>} */
  export let alTerminar = async () => {};

  const dispatch = createEventDispatcher();
  const cerrar = () => dispatch("close");

  // T-08c: crear cadena de visto bueno (revisores ordenados)
  /** @type {Array<{id:string; username:string; email?:string; is_active?:boolean}>} */
  let cadenaUsers = [];
  /** @type {string[]} — ids de revisores en orden */
  let cadenaRevisores = [];
  let cadenaUsersLoading = false;
  let cadenaUsersError = "";

  // El formulario empieza limpio en cada apertura.
  let abierto = false;
  $: if (open !== abierto) {
    abierto = open;
    if (open) reiniciar();
  }

  /**
   * Vacía la cadena y carga los usuarios del tenant
   * (GET /api/v1/auth/users/pickable por el BFF, D-05).
   * T-08c.
   */
  async function reiniciar() {
    cadenaRevisores = [];
    cadenaUsersError = "";
    // Recargar siempre: el universo de usuarios puede cambiar entre aperturas.
    cadenaUsersLoading = true;
    try {
      const res = await fetch("/api/v1/auth/users/pickable?size=100");
      const result = await res.json();
      if (!res.ok) throw result;
      cadenaUsers = Array.isArray(result) ? result : [];
      if (cadenaUsers.length === 0) {
        cadenaUsersError = "No hay usuarios disponibles para conformar la cadena.";
      }
    } catch (err) {
      cadenaUsers = [];
      cadenaUsersError = mensajeError(err, "No se pudo cargar la lista de usuarios.");
    } finally {
      cadenaUsersLoading = false;
    }
  }

  /**
   * Crea la cadena de vistos buenos (revisores ordenados) sobre el radicado.
   * POST /api/v1/workflows/{id}/vistos-buenos
   * T-08c.
   */
  async function crearCadena() {
    if (!radicado || ocupado) return;
    if (cadenaRevisores.length === 0) {
      cadenaUsersError = "Seleccione al menos un revisor.";
      return;
    }

    ocupado = true;
    cadenaUsersError = "";
    try {
      const res = await fetch(
        `/api/v1/workflows/${encodeURIComponent(radicado.id)}/vistos-buenos`,
        {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ revisores: cadenaRevisores }),
        },
      );
      const result = await res.json();
      if (!res.ok) throw result;

      cerrar();
      notifySuccess(`Cadena de visto bueno creada (${cadenaRevisores.length} revisor(es)).`);
      await alTerminar();
    } catch (err) {
      // Errores de envío → toast (coherente con las otras acciones de operador).
      // cadenaUsersError se reserva para validación local / carga de usuarios.
      notifyError(mensajeError(err, "No se pudo crear la cadena de visto bueno."));
    } finally {
      ocupado = false;
    }
  }
</script>

<Modal {open} title="Crear cadena de visto bueno" size="md" on:close={cerrar}>
  <p class="modal-desc">
    Define la secuencia ordenada de revisores para el radicado
    <strong>{radicado?.tracking_number ?? ""}</strong>. Cada revisor da su visto bueno en el orden
    establecido.
  </p>
  {#if cadenaUsersLoading}
    <div class="modal-loader">
      <Loader />
      <span>Cargando usuarios…</span>
    </div>
  {:else}
    <div class="modal-form">
      <UserPicker
        id="cadena-vobo"
        label="Revisores (en orden de revisión)"
        users={cadenaUsers}
        bind:value={cadenaRevisores}
        disabled={ocupado}
        error={cadenaUsersError}
        hint="Use la búsqueda para agregar revisores; ordénelos con las flechas."
        max={20}
        noun="revisor"
        nounPlural="revisores"
        listTitle="Cadena de revisión"
        emptyText="Agregue revisores en el orden de revisión."
      />
    </div>
  {/if}
  <svelte:fragment slot="footer">
    <Button
      variant="primary"
      size="sm"
      loading={ocupado}
      disabled={ocupado || cadenaUsersLoading || cadenaRevisores.length === 0}
      on:click={crearCadena}
    >
      <i class="fas fa-users" aria-hidden="true"></i>
      Crear cadena
    </Button>
    <Button variant="ghost" size="sm" disabled={ocupado} on:click={cerrar}>Cancelar</Button>
  </svelte:fragment>
</Modal>

<style lang="scss">
  @use "./modal";

  .modal-loader {
    display: flex;
    align-items: center;
    justify-content: center;
    gap: var(--op-space-3);
    padding: var(--op-space-6) 0;
    font-size: var(--op-font-sm);
    color: var(--op-text-secondary);
  }
</style>
