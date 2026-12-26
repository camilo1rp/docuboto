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
  Detalle del radicado abierto en el cajón de la Bandeja (CR-001 UI-41).

  Los datos los carga la página; aquí solo vive el formulario de corregir el
  vencimiento, que empieza vacío cada vez que se abre un radicado.
-->
<script>
  import { createEventDispatcher } from "svelte";
  import { userId } from "$lib/stores/auth.js";
  import { notifyError, notifySuccess } from "$lib/stores/notifications.js";
  import { ANULACION_ESTADO_CHIP, ANULACION_ESTADO_LABEL } from "$lib/utils/anulacion.js";
  import { mensajeError } from "$lib/utils/apiError.js";
  import { formatearFecha, formatearFechaHora } from "$lib/utils/fecha.js";
  import { getNivelChip } from "$lib/utils/nivelSeguridad.js";
  import {
    RADICADO_TIPO_LABEL,
    RADICADO_ESTADO_LABEL,
    RADICADO_ESTADO_CHIP,
  } from "$lib/utils/radicado.js";
  import { ubicacionEtiqueta, responsableTexto } from "$lib/utils/ubicacionRadicado.js";
  import LineaDeRadicado from "$lib/components/features/radicados/LineaDeRadicado.svelte";
  import HistorialAcceso from "$lib/components/features/radicados/HistorialAcceso.svelte";
  import { plazoVigente } from "$lib/utils/semaforo.js";
  import Button from "$lib/components/ui/Button.svelte";
  import SemaforoChip from "$lib/components/ui/SemaforoChip.svelte";
  import Loader from "$lib/components/ui/Loader.svelte";
  import SchemaValue from "$lib/components/ui/SchemaValue.svelte";
  import StatusChip from "$lib/components/ui/StatusChip.svelte";
  import HojaRuta from "$lib/components/workflow/HojaRuta.svelte";

  /** @type {import('$lib/types/api.js').DocumentResponse|null} */
  export let doc = null;
  export let cargando = false;
  /** id → username, para nombrar al responsable. @type {Record<string,string>} */
  export let usuariosPorId = {};
  /** Plantilla de metadatos del tipo documental y claves que trae el radicado.
      @type {{ schema: any, claves: string[], cargando: boolean, error: string }} */
  export let plantilla = { schema: null, claves: [], cargando: false, error: "" };
  /** @type {import('$lib/types/api.js').ActorRadicado[]} */
  export let actores = [];
  export let actoresLoading = false;
  /** @type {import('$lib/types/api.js').RespuestaItem[]} */
  export let respuestas = [];
  export let respuestasLoading = false;
  /** @type {import('$lib/types/api.js').AnulacionResponse|null} */
  export let anulacionStatus = null;
  export let anulacionStatusLoading = false;
  /** @type {any|null} */
  export let descPendiente = null;
  export let descLoading = false;
  export let descRetirando = false;
  export let canCorregirPlazo = false;
  export let canReclasificar = false;

  const dispatch = createEventDispatcher();

  // El orden importa: primero de quién viene, después a quién va. Se declara
  // como lista y no se deriva de los datos para que el detalle sea igual en
  // todos los radicados, venga el `rol` que venga del backend.
  const ACTOR_ROLES = [
    { valor: "remitente", singular: "Remitente", plural: "Remitentes" },
    { valor: "destinatario", singular: "Destinatario", plural: "Destinatarios" },
  ];

  let plazoFecha = "";
  let plazoDias = "";
  let plazoMotivo = "";
  let plazoLoading = false;

  // Con el cajón abierto se puede pasar a otro radicado (`?radicado=`): lo que se
  // escribió para el anterior no se queda en el formulario del nuevo.
  /** @type {string|undefined} */
  let radicadoDelPlazo;
  $: if (doc?.id !== radicadoDelPlazo) {
    radicadoDelPlazo = doc?.id;
    plazoFecha = "";
    plazoDias = "";
    plazoMotivo = "";
  }

  /** Fecha o días hábiles, más el motivo (PUT /api/v1/documents/{id}/due-date). */
  async function corregirPlazo() {
    if (!doc || plazoLoading) return;
    const fecha = String(plazoFecha ?? "").trim();
    const dias =
      plazoDias === null || plazoDias === undefined || plazoDias === ""
        ? ""
        : String(plazoDias).trim();
    if ((fecha === "") === (dias === "")) {
      notifyError("Indique la fecha o los días hábiles.");
      return;
    }
    if (plazoMotivo.trim().length < 10) {
      notifyError("El motivo debe tener al menos 10 caracteres.");
      return;
    }
    /** @type {Record<string, unknown>} */
    const cuerpo = { motivo: plazoMotivo.trim() };
    if (fecha) cuerpo.due_date = fecha;
    else cuerpo.business_days = Number(dias);
    plazoLoading = true;
    try {
      const res = await fetch(`/api/v1/documents/${encodeURIComponent(doc.id)}/due-date`, {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(cuerpo),
      });
      const result = await res.json().catch(() => ({}));
      if (!res.ok) {
        notifyError(mensajeError(result, "No se pudo corregir el vencimiento."));
        return;
      }
      // El color lo da el servidor: se retira el viejo mientras la página recarga el radicado.
      doc = { ...doc, due_date: result.due_date, deadline: undefined };
      dispatch("plazo");
      plazoFecha = "";
      plazoDias = "";
      plazoMotivo = "";
      notifySuccess("Vencimiento actualizado.");
    } catch {
      notifyError("No se pudo conectar al servidor.");
    } finally {
      plazoLoading = false;
    }
  }
</script>

{#if cargando}
  <Loader type="skeleton" lines={8} label="Cargando detalle…" />
{:else if doc}
  <article class="doc-detail" aria-label="Detalle del radicado {doc.tracking_number}">
    <!-- Encabezado del detalle -->
    <header class="doc-detail__header">
      <h3 class="doc-detail__tracking">{doc.tracking_number}</h3>
      <StatusChip
        status={RADICADO_ESTADO_CHIP[doc.status] ?? "neutral"}
        label={RADICADO_ESTADO_LABEL[doc.status] ?? doc.status}
        dot={true}
      />
    </header>

    <LineaDeRadicado {doc} />

    <!-- Asunto -->
    <section class="doc-detail__section" aria-labelledby="detail-subject-heading">
      <h4 id="detail-subject-heading" class="doc-detail__section-title">Asunto</h4>
      <p class="doc-detail__subject">{doc.subject}</p>
    </section>

    <!-- Metadatos principales -->
    <section class="doc-detail__section" aria-labelledby="detail-meta-heading">
      <h4 id="detail-meta-heading" class="doc-detail__section-title">Información</h4>
      <dl class="doc-detail__dl">
        <dt class="doc-detail__ubicacion-dt">Ubicación actual</dt>
        <dd class="doc-detail__ubicacion" data-testid="detalle-ubicacion-actual">
          {ubicacionEtiqueta(doc) ?? "—"}
          {#if responsableTexto(doc, $userId, usuariosPorId)}
            <span class="doc-detail__responsable" data-testid="detalle-responsable">
              · {responsableTexto(doc, $userId, usuariosPorId)}
            </span>
          {/if}
        </dd>

        <dt>Tipo</dt>
        <dd>{RADICADO_TIPO_LABEL[doc.doc_type] ?? doc.doc_type}</dd>

        <dt>Fecha de radicación</dt>
        <dd>
          <time datetime={doc.registered_at}>{formatearFecha(doc.registered_at)}</time>
        </dd>

        {#if doc.due_date || canCorregirPlazo}
          <dt>Fecha de vencimiento</dt>
          <dd>
            {#if doc.due_date}
              <time datetime={doc.due_date} class="due-date">{doc.due_date}</time>
              <SemaforoChip deadline={plazoVigente(doc)} />
            {:else}
              Sin plazo
            {/if}
            {#if canCorregirPlazo}
              <form
                class="doc-detail__plazo"
                data-testid="corregir-vencimiento"
                on:submit|preventDefault={corregirPlazo}
              >
                <label>
                  Nueva fecha
                  <input type="date" bind:value={plazoFecha} />
                </label>
                <label>
                  Días hábiles
                  <input type="number" min="1" max="3650" bind:value={plazoDias} />
                </label>
                <label>
                  Motivo
                  <input bind:value={plazoMotivo} maxlength="500" />
                </label>
                <Button type="submit" size="sm" loading={plazoLoading}>Guardar vencimiento</Button>
              </form>
            {/if}
          </dd>
        {/if}

        <dt>Dependencia de radicación</dt>
        <dd data-testid="detalle-dependencia-radicacion">{doc.dest_dept ?? "—"}</dd>

        <dt>Dependencia origen</dt>
        <dd>{doc.origin_dept ?? "—"}</dd>

        {#if doc.sender_name}
          <dt>Remitente</dt>
          <dd>{doc.sender_name}</dd>
        {/if}

        {#if doc.sender_entity}
          <dt>Entidad remitente</dt>
          <dd>{doc.sender_entity}</dd>
        {/if}

        <dt>Páginas</dt>
        <dd>{doc.pages}</dd>

        {#if doc.doc_class}
          <dt>Clase documental</dt>
          <dd>{doc.doc_class}</dd>
        {/if}

        {#if doc.inherited_metadata}
          <dt>Metadatos</dt>
          <dd>
            Este radicado se importó o es histórico y se admitió sin la plantilla de metadatos del
            tipo. La deuda queda a la vista hasta que se complete.
          </dd>
        {/if}

        {#if doc.nivel_seguridad}
          {@const nivelChip = getNivelChip(doc.nivel_seguridad)}
          <dt>Nivel de seguridad</dt>
          <dd>
            <StatusChip status={nivelChip.status} label={nivelChip.label} dot />
          </dd>
        {/if}
      </dl>
    </section>

    <!-- Metadatos del tipo documental (B6-25): solo lectura, con las etiquetas de
         la plantilla; sin metadatos no hay sección. -->
    {#if plantilla.claves.length > 0}
      <section class="doc-detail__section" aria-labelledby="detail-meta-heading">
        <h4 id="detail-meta-heading" class="doc-detail__section-title">
          Metadatos del tipo documental
        </h4>
        <SchemaValue
          schema={plantilla.schema}
          value={doc.metadata}
          loading={plantilla.cargando}
          loadError={plantilla.error}
        />
      </section>
    {/if}

    <!-- Observaciones / cuerpo -->
    {#if doc.observations}
      <section class="doc-detail__section" aria-labelledby="detail-obs-heading">
        <h4 id="detail-obs-heading" class="doc-detail__section-title">
          {doc.doc_type === "E" ? "Observaciones" : "Cuerpo del documento"}
        </h4>
        {#if doc.doc_type === "S" || doc.doc_type === "I"}
          <!-- Cuerpo rico (T-12b): observations_html ya viene saneado de la app (D-05). -->
          <div class="doc-detail__obs doc-detail__obs--rich">
            <!-- `observations_html` lo sanea la app al leer (`DocumentResponse`);
                 el crudo `observations` nunca se renderiza como HTML. -->
            <!-- eslint-disable-next-line svelte/no-at-html-tags -->
            {@html doc.observations_html ?? ""}
          </div>
        {:else}
          <!-- Entrada: texto plano; Svelte lo escapa, white-space conserva saltos. -->
          <p class="doc-detail__obs">{doc.observations}</p>
        {/if}
      </section>
    {/if}

    <!-- Anexos -->
    {#if doc.anexos?.length > 0}
      <section class="doc-detail__section" aria-labelledby="detail-anexos-heading">
        <h4 id="detail-anexos-heading" class="doc-detail__section-title">
          Anexos ({doc.anexos.length})
        </h4>
        <ul class="anexos-list" role="list">
          {#each doc.anexos as anexo (anexo.id)}
            <li class="anexos-list__item">
              <i class="fas fa-paperclip anexos-list__icon" aria-hidden="true"></i>
              <span class="anexos-list__name" title={anexo.filename}>{anexo.filename}</span>
              {#if anexo.file_size}
                <span class="anexos-list__size">
                  ({(anexo.file_size / 1024).toFixed(1)} KB)
                </span>
              {/if}
            </li>
          {/each}
        </ul>
      </section>
    {/if}

    <!-- Actores del radicado: la copia CONGELADA de a quién iba dirigido.
         Se separan por rol porque son dos preguntas distintas —de quién viene
         y a quién va—, y porque una Salida con varios destinatarios solo se
         puede ver como tal si se enumeran todos. -->
    {#if actoresLoading}
      <section class="doc-detail__section" aria-label="Actores del radicado">
        <Loader type="skeleton" lines={2} label="Consultando actores…" />
      </section>
    {:else if actores.length > 0}
      {#each ACTOR_ROLES as rol (rol.valor)}
        {@const delRol = actores.filter((a) => a.rol === rol.valor)}
        {#if delRol.length > 0}
          <section class="doc-detail__section" aria-labelledby="detail-actores-{rol.valor}">
            <h4 id="detail-actores-{rol.valor}" class="doc-detail__section-title">
              {delRol.length === 1 ? rol.singular : rol.plural} ({delRol.length})
            </h4>
            <ul class="actores-list" role="list">
              {#each delRol as actor (actor.id)}
                <li class="actores-list__item">
                  <span class="actores-list__nombre">
                    {actor.nombre}
                    {#if actor.principal && delRol.length > 1}
                      <span class="actores-list__principal">principal</span>
                    {/if}
                  </span>
                  {#if actor.entidad}
                    <span class="actores-list__entidad" title={actor.entidad}>
                      {actor.entidad}
                    </span>
                  {/if}
                  {#if actor.email || actor.telefono}
                    <span class="actores-list__contacto">
                      {[actor.email, actor.telefono].filter(Boolean).join(" · ")}
                    </span>
                  {/if}
                  {#if actor.direccion || actor.municipio}
                    <span class="actores-list__lugar">
                      {[actor.direccion, actor.municipio, actor.departamento]
                        .filter(Boolean)
                        .join(", ")}
                    </span>
                  {/if}
                </li>
              {/each}
            </ul>
          </section>
        {/if}
      {/each}
    {/if}

    <!-- F6: Salidas que responden a este radicado -->
    {#if respuestasLoading}
      <section class="doc-detail__section" aria-label="Respuestas">
        <Loader type="skeleton" lines={2} label="Consultando respuestas…" />
      </section>
    {:else if respuestas.length > 0}
      <section class="doc-detail__section" aria-labelledby="detail-respuestas-heading">
        <h4 id="detail-respuestas-heading" class="doc-detail__section-title">
          Respuestas ({respuestas.length})
        </h4>
        <ul class="respuestas-list" role="list">
          {#each respuestas as r (r.id)}
            <li class="respuestas-list__item">
              <span class="respuestas-list__tracking">{r.tracking_number}</span>
              <StatusChip
                status={RADICADO_ESTADO_CHIP[r.status] ?? "neutral"}
                label={RADICADO_ESTADO_LABEL[r.status] ?? r.status}
                dot
              />
              <span class="respuestas-list__subject" title={r.subject}>{r.subject}</span>
              <time datetime={r.registered_at} class="respuestas-list__date">
                {formatearFecha(r.registered_at)}
              </time>
            </li>
          {/each}
        </ul>
      </section>
    {/if}

    <!-- Estado de anulación (si el radicado tiene/tuvo una solicitud) -->
    {#if anulacionStatusLoading}
      <section class="doc-detail__section" aria-label="Estado de anulación">
        <Loader type="skeleton" lines={2} label="Consultando estado de anulación…" />
      </section>
    {:else if anulacionStatus}
      <section class="doc-detail__section" aria-labelledby="detail-anulacion-heading">
        <h4 id="detail-anulacion-heading" class="doc-detail__section-title">Anulación</h4>
        <dl class="doc-detail__dl">
          <dt>Estado</dt>
          <dd>
            <StatusChip
              status={ANULACION_ESTADO_CHIP[anulacionStatus.estado] ?? "neutral"}
              label={ANULACION_ESTADO_LABEL[anulacionStatus.estado] ?? anulacionStatus.estado}
              dot
            />
          </dd>
          <dt>Causal</dt>
          <dd>{anulacionStatus.causal}</dd>
          {#if anulacionStatus.observacion}
            <dt>Observación del aprobador</dt>
            <dd>{anulacionStatus.observacion}</dd>
          {/if}
        </dl>
      </section>
    {/if}

    <!-- Solicitud de desclasificación pendiente (C-2, ADR-039): bajar un radicado
         CLASIFICADO lo decide otra persona. -->
    {#if descLoading}
      <section class="doc-detail__section" aria-label="Solicitud de desclasificación">
        <Loader type="skeleton" lines={2} label="Consultando solicitud de desclasificación…" />
      </section>
    {:else if descPendiente}
      <section class="doc-detail__section" aria-labelledby="detail-desclasificacion-heading">
        <h4 id="detail-desclasificacion-heading" class="doc-detail__section-title">
          Desclasificación pendiente
        </h4>
        <dl class="doc-detail__dl">
          <dt>Estado</dt>
          <dd><StatusChip status="pending" label="Pendiente de aprobación" dot /></dd>
          <dt>Nivel solicitado</dt>
          <dd>
            {getNivelChip(descPendiente.nivel_nuevo).label}
            (desde {getNivelChip(descPendiente.nivel_anterior).label})
          </dd>
          <dt>Motivo</dt>
          <dd>{descPendiente.motivo}</dd>
          <dt>Solicitada el</dt>
          <dd>{formatearFechaHora(descPendiente.solicitado_at)}</dd>
          <dt>Vence el</dt>
          <dd>{formatearFechaHora(descPendiente.vence_at)}</dd>
        </dl>
        <p class="doc-detail__hint">
          El nivel del radicado no cambia hasta que otra persona con permiso de aprobación la
          apruebe.
        </p>
        {#if canReclasificar}
          <Button
            variant="ghost"
            size="sm"
            loading={descRetirando}
            disabled={descRetirando}
            on:click={() => dispatch("retirarDesclasificacion")}
          >
            <i class="fas fa-undo" aria-hidden="true"></i>
            Retirar mi solicitud
          </Button>
        {/if}
      </section>
    {/if}

    <!-- Hoja de ruta (T-Fase1): trazabilidad de flujo del radicado abierto en el
         drawer. No navega a otra pantalla — mismo objeto, sin perder la bandeja. -->
    <section class="doc-detail__section" aria-labelledby="detail-hoja-ruta-heading">
      <h4 id="detail-hoja-ruta-heading" class="doc-detail__section-title">Hoja de ruta</h4>
      {#key doc.id}
        <HojaRuta radicadoId={doc.id} />
      {/key}
    </section>

    <!-- Pista de acceso (RF-BUS-10). Va DESPUÉS de la hoja de ruta y plegado:
         la hoja de ruta cuenta qué le ha pasado al documento, que es lo que se
         viene a mirar; esto cuenta quién lo ha visto, que se pregunta menos y
         cuesta una consulta más. -->
    <section class="doc-detail__section" aria-labelledby="detail-acceso-heading">
      <h4 id="detail-acceso-heading" class="doc-detail__section-title">Acceso</h4>
      {#key doc.id}
        <HistorialAcceso radicadoId={doc.id} />
      {/key}
    </section>
  </article>
{/if}

<style lang="scss">
  .doc-detail {
    display: flex;
    flex-direction: column;
    gap: var(--op-space-4);
  }

  .doc-detail__header {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: var(--op-space-3);
    flex-wrap: wrap;
  }

  .doc-detail__tracking {
    font-family: var(--op-font-family-mono);
    font-size: var(--op-font-sm);
    font-weight: var(--op-weight-bold);
    color: var(--op-primary-dark);
    background: var(--op-primary-light);
    padding: var(--op-space-1) var(--op-space-3);
    border-radius: var(--op-radius-sm);
    margin: 0;
  }

  .doc-detail__section {
    border-top: 1px solid var(--op-border);
    padding-top: var(--op-space-3);
  }

  .doc-detail__section-title {
    font-size: var(--op-font-xs);
    font-weight: var(--op-weight-bold);
    color: var(--op-text-secondary);
    text-transform: uppercase;
    letter-spacing: 0.5px;
    margin: 0 0 var(--op-space-3);
  }

  .doc-detail__hint {
    margin: var(--op-space-2) 0;
    font-size: var(--op-font-sm);
    color: var(--op-text-secondary);
  }

  .doc-detail__subject {
    font-size: var(--op-font-sm);
    color: var(--op-text);
    margin: 0;
    line-height: var(--op-line-height);
  }

  .doc-detail__dl {
    display: grid;
    grid-template-columns: 140px 1fr;
    gap: var(--op-space-2) var(--op-space-3);
    font-size: var(--op-font-sm);
    margin: 0;

    dt {
      font-weight: var(--op-weight-medium);
      color: var(--op-text-secondary);
    }

    dd {
      color: var(--op-text);
      margin: 0;
      overflow-wrap: break-word;
    }
  }

  // Ubicación actual: lo primero que se lee del detalle, destacada.
  .doc-detail__ubicacion-dt {
    color: var(--op-primary-dark);
    font-weight: var(--op-weight-medium);
  }

  .doc-detail__ubicacion {
    background: var(--op-primary-light);
    border-radius: var(--op-radius-sm);
    padding: var(--op-space-1) var(--op-space-2);
    font-weight: var(--op-weight-medium);
  }

  .doc-detail__responsable {
    color: var(--op-text-secondary);
    font-size: var(--op-font-sm);
  }

  // Sin color propio: el del plazo lo pone el semáforo.
  .due-date {
    font-weight: var(--op-weight-medium);
  }

  .doc-detail__obs {
    font-size: var(--op-font-sm);
    color: var(--op-text-secondary);
    margin: 0;
    font-style: italic;
    line-height: var(--op-line-height);
    white-space: pre-wrap; // conserva saltos de línea del texto plano (Entrada)
  }

  // Cuerpo rico (Salida/Interno): HTML saneado del editor TipTap.
  .doc-detail__obs--rich {
    font-style: normal;
    color: var(--op-text);

    :global(p) {
      margin: 0 0 var(--op-space-2);
    }
    :global(h2),
    :global(h3) {
      margin: var(--op-space-2) 0 var(--op-space-1);
      color: var(--op-text);
    }
    :global(ul),
    :global(ol) {
      margin: 0 0 var(--op-space-2) var(--op-space-5);
    }
    :global(blockquote) {
      margin: 0 0 var(--op-space-2);
      padding-left: var(--op-space-3);
      border-left: 3px solid var(--op-primary-light);
    }
    :global(a) {
      color: var(--op-primary);
      text-decoration: underline;
    }
  }

  .anexos-list {
    list-style: none;
    padding: 0;
    margin: 0;
    display: flex;
    flex-direction: column;
    gap: var(--op-space-2);
  }

  .anexos-list__item {
    display: flex;
    align-items: center;
    gap: var(--op-space-2);
    font-size: var(--op-font-sm);
    padding: var(--op-space-2) var(--op-space-3);
    background: var(--op-bg);
    border-radius: var(--op-radius-sm);
    border: 1px solid var(--op-border);
  }

  .anexos-list__icon {
    color: var(--op-text-secondary);
    flex-shrink: 0;
    font-size: var(--op-font-xs);
  }

  .anexos-list__name {
    flex: 1;
    overflow: hidden;
    white-space: nowrap;
    text-overflow: ellipsis;
    color: var(--op-text);
  }

  .anexos-list__size {
    font-size: var(--op-font-xs);
    color: var(--op-text-secondary);
    flex-shrink: 0;
  }

  .respuestas-list {
    list-style: none;
    padding: 0;
    margin: 0;
    display: flex;
    flex-direction: column;
    gap: var(--op-space-2);
  }

  .respuestas-list__item {
    display: flex;
    align-items: center;
    flex-wrap: wrap;
    gap: var(--op-space-2);
    font-size: var(--op-font-sm);
    padding: var(--op-space-2) var(--op-space-3);
    background: var(--op-bg);
    border-radius: var(--op-radius-sm);
    border: 1px solid var(--op-border);
  }

  .respuestas-list__tracking {
    font-family: var(--op-font-family-mono);
    font-size: var(--op-font-xs);
    color: var(--op-text);
    font-weight: var(--op-weight-medium);
  }

  .respuestas-list__subject {
    flex: 1 1 160px;
    min-width: 0;
    overflow: hidden;
    white-space: nowrap;
    text-overflow: ellipsis;
    color: var(--op-text-secondary);
  }

  .respuestas-list__date {
    font-size: var(--op-font-xs);
    color: var(--op-text-secondary);
    flex-shrink: 0;
  }

  .actores-list {
    list-style: none;
    padding: 0;
    margin: 0;
    display: flex;
    flex-direction: column;
    gap: var(--op-space-2);
  }

  // Cada actor va en COLUMNA y no en fila: la dirección es prosa —«Cra 7 # 32-16
  // of. 402»— y en un contenedor horizontal se trocea en pedazos ilegibles.
  .actores-list__item {
    display: flex;
    flex-direction: column;
    gap: var(--op-space-1);
    font-size: var(--op-font-sm);
    padding: var(--op-space-2) var(--op-space-3);
    background: var(--op-bg);
    border-radius: var(--op-radius-sm);
    border: 1px solid var(--op-border);
  }

  .actores-list__nombre {
    color: var(--op-text);
    font-weight: var(--op-weight-medium);
  }

  .actores-list__principal {
    font-size: var(--op-font-xs);
    font-weight: var(--op-weight-regular);
    color: var(--op-text-secondary);
    border: 1px solid var(--op-border);
    border-radius: var(--op-radius-sm);
    padding: 0 var(--op-space-1);
    margin-left: var(--op-space-1);
  }

  .actores-list__entidad,
  .actores-list__contacto,
  .actores-list__lugar {
    font-size: var(--op-font-xs);
    color: var(--op-text-secondary);
  }

  .actores-list__entidad {
    overflow: hidden;
    white-space: nowrap;
    text-overflow: ellipsis;
  }

  .doc-detail__plazo {
    display: flex;
    flex-wrap: wrap;
    gap: var(--op-space-2);
    align-items: end;
    margin-top: var(--op-space-2);
  }
</style>
