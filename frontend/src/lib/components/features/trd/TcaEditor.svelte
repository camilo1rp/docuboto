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
  La tabla de control de acceso (TCA) de una versión de serie (ADR-055 §2).

  Va con la versión: se declara mientras es borrador y se convalida con ella; la versión
  siguiente nace con una copia. Fuera de borrador (o sin nivel 3) se muestra, no se
  edita: el backend lo negaría (409 trd_version_inmutable) y la UI no ofrece lo que se
  rechaza. Las causales vienen del catálogo cerrado de la ley (ADR-039), filtradas por
  nivel; el backend vuelve a validar todo.
-->
<script>
  import Modal from "$lib/components/ui/Modal.svelte";
  import Button from "$lib/components/ui/Button.svelte";
  import FormField from "$lib/components/ui/FormField.svelte";
  import { notifyError, notifySuccess } from "$lib/stores/notifications.js";
  import { mensajeError } from "$lib/utils/apiError.js";
  import { POR_CLASIFICAR, PLAZO_MAX_MESES_DEFECTO } from "$lib/utils/reserva.js";
  import { ACCESS_CATEGORY_LABELS, termText } from "$lib/utils/publicInstruments.js";

  /** La versión de serie (o agrupación TVD): id, code, version, estado. */
  export let item;
  export let canWrite = false;

  const NIVELES = [
    { value: "1", label: "Pública" },
    { value: "2", label: "Reservada (art. 19, con plazo)" },
    { value: "3", label: "Clasificada (art. 18, sin plazo)" },
  ];

  let open = false;
  let cargando = false;
  let guardando = false;
  /** @type {any} */
  let actual = null;
  /** @type {any[]} */
  let causales = [];
  let plazoMax = PLAZO_MAX_MESES_DEFECTO;

  let fNivel = "1";
  let fCausal = "";
  let fNorma = "";
  let fPlazo = "";

  $: editable = canWrite && item?.estado === "borrador";
  $: opcionesCausal = causales
    .filter((c) => String(c.nivel) === fNivel && c.codigo !== POR_CLASIFICAR)
    .map((c) => ({ value: c.codigo, label: `${c.articulo}, lit. ${c.literal}: ${c.descripcion}` }));
  $: faltante =
    fNivel !== "1" && (!fCausal || !fNorma.trim() || (fNivel === "2" && !fPlazo))
      ? "Indique la causal, la norma que la sustenta y, si es reservada, el plazo."
      : "";

  function rellenar(t) {
    fNivel = String(t?.access_level ?? 1);
    fCausal = t?.reserve_cause?.code ?? "";
    fNorma = t?.legal_norm ?? "";
    fPlazo = t?.reserve_term_months != null ? String(t.reserve_term_months) : "";
  }

  async function abrir() {
    open = true;
    cargando = true;
    try {
      const [rt, rc] = await Promise.all([
        fetch(`/api/v1/trd/${encodeURIComponent(item.id)}/tca`),
        causales.length ? null : fetch("/api/v1/documents/causales-reserva"),
      ]);
      if (!rt.ok) throw await rt.json().catch(() => ({}));
      actual = await rt.json();
      if (rc) {
        if (!rc.ok) throw await rc.json().catch(() => ({}));
        const cat = await rc.json();
        causales = cat.causales ?? [];
        plazoMax = cat.plazo_max_meses ?? PLAZO_MAX_MESES_DEFECTO;
      }
      rellenar(actual);
    } catch (err) {
      notifyError(mensajeError(err, "No se pudo leer la tabla de control de acceso."));
      open = false;
    } finally {
      cargando = false;
    }
  }

  function cerrar() {
    if (!guardando) open = false;
  }

  /** Cambiar de nivel invalida la causal (y el plazo deja de aplicar fuera del art. 19). */
  function onNivel() {
    if (!opcionesCausal.some((o) => o.value === fCausal)) fCausal = "";
    if (fNivel !== "2") fPlazo = "";
  }

  async function guardar() {
    if (faltante) return;
    guardando = true;
    const reservada = fNivel !== "1";
    try {
      const res = await fetch(`/api/v1/trd/${encodeURIComponent(item.id)}/tca`, {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          access_level: Number(fNivel),
          reserve_cause: reservada ? fCausal : null,
          legal_norm: reservada ? fNorma.trim() : null,
          reserve_term_months: fNivel === "2" ? Number(fPlazo) : null,
        }),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) {
        notifyError(mensajeError(data, "No se pudo guardar la tabla de control de acceso."));
        return;
      }
      actual = data;
      open = false;
      notifySuccess(`Control de acceso de «${item.code}» guardado.`);
    } catch {
      notifyError("No se pudo conectar al servidor.");
    } finally {
      guardando = false;
    }
  }

  async function quitar() {
    guardando = true;
    try {
      const res = await fetch(`/api/v1/trd/${encodeURIComponent(item.id)}/tca`, {
        method: "DELETE",
      });
      if (!res.ok) {
        notifyError(
          mensajeError(
            await res.json().catch(() => ({})),
            "No se pudo quitar el control de acceso.",
          ),
        );
        return;
      }
      actual = null;
      rellenar(null);
      open = false;
      notifySuccess(`Control de acceso de «${item.code}» retirado.`);
    } catch {
      notifyError("No se pudo conectar al servidor.");
    } finally {
      guardando = false;
    }
  }
</script>

<Button variant="ghost" size="sm" icon="fas fa-user-lock" on:click={abrir}>Acceso</Button>

<Modal
  {open}
  title={`Control de acceso — «${item?.code}» v${item?.version}`}
  size="md"
  on:close={cerrar}
>
  {#if cargando}
    <p aria-live="polite">Cargando…</p>
  {:else if !editable}
    {#if actual}
      <dl class="tca-ed__dl">
        <dt>Categoría</dt>
        <dd>{ACCESS_CATEGORY_LABELS[actual.access_category] ?? actual.access_category}</dd>
        {#if actual.reserve_cause}
          <dt>Causal</dt>
          <dd>
            {actual.reserve_cause.article}, literal {actual.reserve_cause.literal}: {actual
              .reserve_cause.description}
          </dd>
          <dt>Fundamento legal</dt>
          <dd>{actual.legal_norm}</dd>
        {/if}
        {#if actual.reserve_term_months != null}
          <dt>Plazo de reserva</dt>
          <dd>{termText(actual.reserve_term_months)}</dd>
        {/if}
      </dl>
    {:else}
      <p>Esta versión no declara control de acceso.</p>
    {/if}
    <p class="tca-ed__nota">
      {#if item?.estado !== "borrador"}
        La tabla va con la versión y ya no es un borrador: para cambiarla, abra una nueva versión
        (nace con una copia de esta).
      {:else}
        Declararla requiere nivel 3 en el permiso de TRD.
      {/if}
    </p>
  {:else}
    <p class="tca-ed__nota">
      La categoría que la entidad declara para la serie (Ley 1712 de 2014, arts. 18 y 19). Se
      convalida con la versión y se publica en el portal. No cambia el acceso a cada expediente: ese
      lo decide su propio nivel de seguridad.
    </p>
    <FormField
      id="tca-nivel"
      label="Categoría de acceso"
      type="select"
      required
      bind:value={fNivel}
      options={NIVELES}
      on:change={onNivel}
    />
    {#if fNivel !== "1"}
      <FormField
        id="tca-causal"
        label="Causal"
        type="select"
        required
        bind:value={fCausal}
        options={opcionesCausal}
        placeholder="— elija la causal —"
      />
      <FormField
        id="tca-norma"
        label="Norma que la sustenta"
        required
        maxlength={160}
        bind:value={fNorma}
        hint="Una cita normativa con su número, por ejemplo «Ley 1581 de 2012 art. 5»."
      />
    {/if}
    {#if fNivel === "2"}
      <FormField
        id="tca-plazo"
        label="Plazo de reserva (meses)"
        type="number"
        required
        bind:value={fPlazo}
        hint={`Entre 1 y ${plazoMax} meses (15 años, art. 22 de la Ley 1712 de 2014).`}
      />
    {/if}
    {#if faltante}<p class="tca-ed__nota" aria-live="polite">{faltante}</p>{/if}
  {/if}

  <svelte:fragment slot="footer">
    {#if editable && !cargando}
      {#if actual}
        <Button variant="ghost" icon="fas fa-eraser" on:click={quitar} disabled={guardando}
          >Quitar</Button
        >
      {/if}
      <Button variant="ghost" on:click={cerrar} disabled={guardando}>Cancelar</Button>
      <Button
        variant="primary"
        icon="fas fa-floppy-disk"
        loading={guardando}
        disabled={guardando || !!faltante}
        on:click={guardar}>Guardar</Button
      >
    {:else}
      <Button variant="ghost" on:click={cerrar}>Cerrar</Button>
    {/if}
  </svelte:fragment>
</Modal>

<style lang="scss">
  .tca-ed__dl {
    display: grid;
    grid-template-columns: max-content 1fr;
    gap: var(--op-space-1) var(--op-space-3);
    margin: 0 0 var(--op-space-3);

    dt {
      color: var(--op-text-secondary);
    }

    dd {
      margin: 0;
    }
  }

  .tca-ed__nota {
    color: var(--op-text-secondary);
    font-size: var(--op-font-sm);
  }
</style>
