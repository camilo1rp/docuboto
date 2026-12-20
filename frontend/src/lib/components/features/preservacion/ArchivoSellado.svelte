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
  ArchivoSellado.svelte — faceta «Archivo sellado» de /admin/preservacion
  (ADR-050 PR 2b-3).

  Un sello pasa por dos colas y esta pantalla enseña las dos:
  - Peticiones: el acto firmado aún no logró registrar su sello (TRD sin
    retención, document caído…). Agotada, ninguna barrida vuelve a tomarla:
    «Reintentar» la devuelve al principio y la repite ahora.
  - Sellos: registrados, pendientes de quedar bajo Object Lock en la nube. El
    bucle nunca se rinde, pero espera hasta un día entre intentos: «Reintentar
    ahora» lo adelanta a su próxima pasada.

  - La faceta solo se monta con USUA_PERM_ADMIN >= 3 (la página decide).
  - Un expediente reservado SE MUESTRA como «Expediente reservado»: el sello hay
    que vigilarlo aunque no se pueda nombrar.
  - 403 se dice «Sin permiso», nunca «No hay sellos»: un error no es un vacío.
-->
<script>
  import { formatearFechaHora } from "$lib/utils/fecha.js";
  import { mensajeError } from "$lib/utils/apiError.js";
  import { notifySuccess, notifyError } from "$lib/stores/notifications.js";
  import {
    EVENTO_LABELS,
    ESTADO_SELLO_LABELS,
    RESULTADO_REINTENTO,
    textoDueno,
    textoRetencion,
  } from "$lib/utils/sellado.js";
  import EmptyState from "$lib/components/ui/EmptyState.svelte";
  import Loader from "$lib/components/ui/Loader.svelte";
  import StatusChip from "$lib/components/ui/StatusChip.svelte";
  import Button from "$lib/components/ui/Button.svelte";

  /**
   * Datos de la carga SSR: { resumen, sellos, peticiones }, cada uno {data, error};
   * `sellos.data` y `peticiones.data` son {items, total}.
   * @type {any}
   */
  export let inicial = null;

  const TAM = 20;
  const FILTROS_SELLO = [
    { id: "pending", label: "Pendientes" },
    { id: "sealed", label: "Sellados" },
    { id: "all", label: "Todos" },
  ];

  let resumen = inicial?.resumen?.data ?? null;
  let resumenError = inicial?.resumen?.error ?? null;

  // Una lista paginada: filas, total (null = desconocido), error, página, cargando.
  const lista = (faceta) => ({
    filas: faceta?.data?.items ?? [],
    total: faceta?.data?.total ?? null,
    error: faceta?.error ?? null,
    pagina: 1,
    cargando: false,
    turno: 0,
  });
  let peticiones = lista(inicial?.peticiones);
  let sellos = lista(inicial?.sellos);
  let soloAgotadas = false;
  let filtroSello = "pending";

  /** @type {Record<string, boolean>} */
  let reintentando = {};

  $: sinPermiso = [resumenError, peticiones.error, sellos.error].some((e) => e?.status === 403);

  const fmt = (iso) => (iso ? formatearFechaHora(iso) : "—");
  const hayMas = (l) => (l.total != null ? l.pagina * TAM < l.total : l.filas.length === TAM);
  const paginas = (l) => Math.max(1, Math.ceil((l.total ?? 0) / TAM));

  /**
   * @param {string} url
   * @returns {Promise<{filas: any[], total: number|null, error: any}>}
   */
  async function traer(url) {
    try {
      const res = await fetch(url);
      const cuerpo = await res.json().catch(() => (res.ok ? [] : {}));
      if (!res.ok) {
        return {
          filas: [],
          total: null,
          error: {
            status: res.status,
            detail: mensajeError(cuerpo, "No se pudo cargar la lista. Intente de nuevo."),
          },
        };
      }
      const t = Number(res.headers.get("X-Total-Count"));
      return {
        filas: Array.isArray(cuerpo) ? cuerpo : [],
        total: res.headers.has("X-Total-Count") && Number.isFinite(t) ? t : null,
        error: null,
      };
    } catch {
      return {
        filas: [],
        total: null,
        error: { status: 503, detail: "No se pudo conectar al servidor." },
      };
    }
  }

  async function recargarResumen() {
    try {
      const res = await fetch("/api/v1/seals/summary");
      if (res.ok) {
        resumen = await res.json().catch(() => resumen);
        resumenError = null;
      } else {
        resumenError = {
          status: res.status,
          detail: "No se pudo cargar el resumen. Intente de nuevo.",
        };
      }
    } catch {
      resumenError = { status: 503, detail: "No se pudo conectar al servidor." };
    }
  }

  async function recargarPeticiones() {
    const mia = ++peticiones.turno;
    peticiones = { ...peticiones, cargando: true };
    const qs = new URLSearchParams({ page: String(peticiones.pagina), size: String(TAM) });
    if (soloAgotadas) qs.set("exhausted", "true");
    const r = await traer(`/api/v1/seals/requests?${qs}`);
    if (mia !== peticiones.turno) return;
    peticiones = { ...peticiones, ...r, cargando: false };
  }

  async function recargarSellos() {
    const mia = ++sellos.turno;
    sellos = { ...sellos, cargando: true };
    const qs = new URLSearchParams({
      page: String(sellos.pagina),
      size: String(TAM),
      status: filtroSello,
    });
    const r = await traer(`/api/v1/seals?${qs}`);
    if (mia !== sellos.turno) return;
    sellos = { ...sellos, ...r, cargando: false };
  }

  function alternarAgotadas() {
    soloAgotadas = !soloAgotadas;
    peticiones = { ...peticiones, pagina: 1 };
    recargarPeticiones();
  }

  /** @param {string} id */
  function filtrarSellos(id) {
    filtroSello = id;
    sellos = { ...sellos, pagina: 1 };
    recargarSellos();
  }

  /** @param {any} p */
  async function reintentarPeticion(p) {
    const clave = `p:${p.event}:${p.request_id}`;
    reintentando = { ...reintentando, [clave]: true };
    try {
      const res = await fetch("/api/v1/seals/requests/retry", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ event: p.event, request_id: p.request_id }),
      });
      const cuerpo = await res.json().catch(() => ({}));
      if (!res.ok) {
        notifyError(mensajeError(cuerpo, "No se pudo reintentar la petición del sello."));
        return;
      }
      const r = RESULTADO_REINTENTO[cuerpo.result];
      if (r?.ok) notifySuccess(r.texto);
      else notifyError(r?.texto ?? "La petición no se pudo completar.");
      await Promise.all([recargarPeticiones(), recargarSellos(), recargarResumen()]);
    } catch {
      notifyError("No se pudo conectar con el servidor para reintentar la petición.");
    } finally {
      reintentando = { ...reintentando, [clave]: false };
    }
  }

  /** @param {any} s */
  async function reintentarSello(s) {
    const clave = `s:${s.id}`;
    reintentando = { ...reintentando, [clave]: true };
    try {
      const res = await fetch(`/api/v1/seals/${s.id}/retry`, { method: "POST" });
      const cuerpo = await res.json().catch(() => ({}));
      if (!res.ok) {
        notifyError(mensajeError(cuerpo, "No se pudo reintentar el sello."));
        return;
      }
      notifySuccess("El sello pasó al frente de la cola: el sellado lo intentará en segundos.");
      await recargarSellos();
    } catch {
      notifyError("No se pudo conectar con el servidor para reintentar el sello.");
    } finally {
      reintentando = { ...reintentando, [clave]: false };
    }
  }
</script>

<section aria-labelledby="sellado-titulo" class="sellado">
  <h2 id="sellado-titulo" class="op-card-title">Archivo sellado en la nube</h2>
  <p class="sellado__nota">
    <i class="fas fa-circle-info" aria-hidden="true"></i>
    Cada hecho definitivo (cierre de un expediente, transferencia, eliminación) sella lo que dejó firmado:
    lo copia a la nube de la entidad bajo una retención que nadie puede levantar antes de la fecha de
    la TRD. Aquí se ve lo que aún no ha terminado de sellarse.
  </p>

  {#if sinPermiso}
    <EmptyState
      icon="fas fa-lock"
      title="Sin permiso"
      description="Consultar el archivo sellado exige el permiso de administración con nivel 3."
    />
  {:else}
    {#if resumenError}
      <p class="sellado__error" role="alert">
        {mensajeError(resumenError, "No se pudo cargar el resumen. Intente de nuevo.")}
      </p>
    {:else if resumen}
      <ul class="sellado__resumen" aria-label="Resumen del archivo sellado">
        <li class:sellado__tile--alerta={resumen.requests_exhausted > 0}>
          <span class="sellado__tile-n">{resumen.requests_exhausted}</span>
          <span class="sellado__tile-l">Peticiones agotadas</span>
        </li>
        <li>
          <span class="sellado__tile-n">{resumen.requests_waiting}</span>
          <span class="sellado__tile-l">Peticiones sin registrar</span>
        </li>
        <li class:sellado__tile--alerta={resumen.pending_failing > 0}>
          <span class="sellado__tile-n">{resumen.pending_failing}</span>
          <span class="sellado__tile-l">Sellos con fallos</span>
        </li>
        <li>
          <span class="sellado__tile-n">{resumen.pending}</span>
          <span class="sellado__tile-l">Sellos pendientes</span>
        </li>
        <li>
          <span class="sellado__tile-n">{resumen.sealed}</span>
          <span class="sellado__tile-l">Sellados</span>
        </li>
        <li>
          <span class="sellado__tile-n">{resumen.legal_hold}</span>
          <span class="sellado__tile-l">Con retención legal</span>
        </li>
      </ul>
      {#if resumen.oldest_pending_at}
        <p class="sellado__nota">
          El sello pendiente más antiguo espera desde {fmt(resumen.oldest_pending_at)}.
        </p>
      {/if}
    {/if}

    <!-- Peticiones ------------------------------------------------------------ -->
    <div class="sellado__cabecera">
      <h3 class="sellado__subtitulo">Peticiones sin registrar</h3>
      <label class="sellado__check">
        <input type="checkbox" checked={soloAgotadas} on:change={alternarAgotadas} />
        Solo agotadas
      </label>
    </div>
    <div aria-live="polite">
      {#if peticiones.cargando}
        <Loader />
      {:else if peticiones.error}
        <EmptyState
          icon="fas fa-exclamation-triangle"
          title="No se pudieron cargar las peticiones"
          description={mensajeError(peticiones.error, "Intente recargar la página.")}
        />
      {:else if peticiones.filas.length === 0}
        <EmptyState
          icon="fas fa-circle-check"
          title="Sin peticiones pendientes"
          description={soloAgotadas
            ? "Ninguna petición de sello ha agotado sus reintentos."
            : "Todos los actos firmados registraron su sello."}
        />
      {:else}
        <!-- svelte-ignore a11y-no-noninteractive-tabindex -->
        <div class="op-table-scroll" role="region" aria-label="Peticiones de sello" tabindex="0">
          <table class="table is-fullwidth is-hoverable">
            <caption class="is-sr-only">Peticiones de sello que aún no se registraron</caption>
            <thead>
              <tr>
                <th scope="col">Hecho</th>
                <th scope="col">De</th>
                <th scope="col">Estado</th>
                <th scope="col">Intentos</th>
                <th scope="col">Último error</th>
                <th scope="col"><span class="is-sr-only">Acciones</span></th>
              </tr>
            </thead>
            <tbody>
              {#each peticiones.filas as p (`${p.event}:${p.request_id}`)}
                <tr>
                  <td>{EVENTO_LABELS[p.event] ?? p.event}</td>
                  <td class:sellado__reservado={p.reserved}>{textoDueno(p)}</td>
                  <td>
                    {#if p.exhausted}
                      <StatusChip status="error" label="Agotada: requiere intervención" dot />
                    {:else}
                      <StatusChip status="warning" label="En espera" dot />
                      {#if p.next_attempt_at}
                        <span class="sellado__sub">Próximo intento {fmt(p.next_attempt_at)}</span>
                      {/if}
                    {/if}
                  </td>
                  <td>{p.attempts}</td>
                  <td class="sellado__truncar" title={p.last_error ?? ""}>{p.last_error ?? "—"}</td>
                  <td>
                    <Button
                      variant="secondary"
                      size="sm"
                      disabled={!!reintentando[`p:${p.event}:${p.request_id}`]}
                      on:click={() => reintentarPeticion(p)}
                    >
                      {#if reintentando[`p:${p.event}:${p.request_id}`]}
                        <i class="fas fa-spinner fa-spin" aria-hidden="true"></i>
                      {/if}
                      Reintentar
                    </Button>
                  </td>
                </tr>
              {/each}
            </tbody>
          </table>
        </div>
        <nav class="sellado__pag" aria-label="Paginación de peticiones">
          <Button
            variant="ghost"
            size="sm"
            disabled={peticiones.pagina <= 1}
            on:click={() => ((peticiones.pagina -= 1), recargarPeticiones())}>Anterior</Button
          >
          <span>
            Página {peticiones.pagina}{#if peticiones.total != null}
              de {paginas(peticiones)}{/if}
          </span>
          <Button
            variant="ghost"
            size="sm"
            disabled={!hayMas(peticiones)}
            on:click={() => ((peticiones.pagina += 1), recargarPeticiones())}>Siguiente</Button
          >
        </nav>
      {/if}
    </div>

    <!-- Sellos ---------------------------------------------------------------- -->
    <div class="sellado__cabecera">
      <h3 class="sellado__subtitulo">Sellos</h3>
      <div class="sellado__filtros" role="group" aria-label="Filtrar sellos por estado">
        {#each FILTROS_SELLO as f (f.id)}
          <Button
            variant={filtroSello === f.id ? "primary" : "ghost"}
            size="sm"
            aria-pressed={filtroSello === f.id}
            on:click={() => filtrarSellos(f.id)}>{f.label}</Button
          >
        {/each}
      </div>
    </div>
    <div aria-live="polite">
      {#if sellos.cargando}
        <Loader />
      {:else if sellos.error}
        <EmptyState
          icon="fas fa-exclamation-triangle"
          title="No se pudieron cargar los sellos"
          description={mensajeError(sellos.error, "Intente recargar la página.")}
        />
      {:else if sellos.filas.length === 0}
        <EmptyState
          icon="fas fa-circle-check"
          title={filtroSello === "pending" ? "Sin sellos pendientes" : "Sin sellos"}
          description={filtroSello === "pending"
            ? "Todo lo registrado ya está bajo retención en la nube."
            : "Todavía no se ha sellado nada en esta entidad."}
        />
      {:else}
        <!-- svelte-ignore a11y-no-noninteractive-tabindex -->
        <div class="op-table-scroll" role="region" aria-label="Sellos" tabindex="0">
          <table class="table is-fullwidth is-hoverable">
            <caption class="is-sr-only">Sellos del archivo</caption>
            <thead>
              <tr>
                <th scope="col">Hecho</th>
                <th scope="col">De</th>
                <th scope="col">Estado</th>
                <th scope="col">Objetos</th>
                <th scope="col">Retención</th>
                <th scope="col"><span class="is-sr-only">Acciones</span></th>
              </tr>
            </thead>
            <tbody>
              {#each sellos.filas as s (s.id)}
                <tr>
                  <td>
                    {EVENTO_LABELS[s.event] ?? s.event}
                    <span class="sellado__sub">Pedido {fmt(s.created_at)}</span>
                  </td>
                  <td class:sellado__reservado={s.reserved}>{textoDueno(s)}</td>
                  <td>
                    <StatusChip
                      status={s.status === "sealed"
                        ? "success"
                        : s.attempts > 0
                          ? "error"
                          : "warning"}
                      label={ESTADO_SELLO_LABELS[s.status] ?? s.status}
                      dot
                    />
                    {#if s.status === "sealed"}
                      <span class="sellado__sub">{fmt(s.sealed_at)}</span>
                    {:else if s.attempts > 0}
                      <span class="sellado__sub" title={s.last_error ?? ""}>
                        {s.attempts}
                        {s.attempts === 1 ? "intento fallido" : "intentos fallidos"} · próximo {fmt(
                          s.next_attempt_at,
                        )}
                      </span>
                    {/if}
                  </td>
                  <td>{s.objects_sealed} de {s.objects_total}</td>
                  <td>
                    {textoRetencion(s, fmt)}
                    {#if s.legal_hold}
                      <span class="sellado__sub">Con retención legal</span>
                    {/if}
                  </td>
                  <td>
                    {#if s.status === "pending"}
                      <Button
                        variant="secondary"
                        size="sm"
                        disabled={!!reintentando[`s:${s.id}`]}
                        on:click={() => reintentarSello(s)}
                      >
                        {#if reintentando[`s:${s.id}`]}
                          <i class="fas fa-spinner fa-spin" aria-hidden="true"></i>
                        {/if}
                        Reintentar ahora
                      </Button>
                    {/if}
                  </td>
                </tr>
              {/each}
            </tbody>
          </table>
        </div>
        <nav class="sellado__pag" aria-label="Paginación de sellos">
          <Button
            variant="ghost"
            size="sm"
            disabled={sellos.pagina <= 1}
            on:click={() => ((sellos.pagina -= 1), recargarSellos())}>Anterior</Button
          >
          <span>
            Página {sellos.pagina}{#if sellos.total != null}
              de {paginas(sellos)} ({sellos.total} sello{sellos.total === 1 ? "" : "s"}){/if}
          </span>
          <Button
            variant="ghost"
            size="sm"
            disabled={!hayMas(sellos)}
            on:click={() => ((sellos.pagina += 1), recargarSellos())}>Siguiente</Button
          >
        </nav>
      {/if}
    </div>
  {/if}
</section>

<style lang="scss">
  .sellado {
    display: flex;
    flex-direction: column;
    gap: var(--op-space-3);

    &__nota {
      color: var(--op-text-secondary);
      font-size: var(--op-font-sm);
    }
    &__error {
      color: var(--op-error);
    }
    &__resumen {
      list-style: none;
      margin: 0;
      padding: 0;
      display: grid;
      grid-template-columns: repeat(auto-fit, minmax(150px, 1fr));
      gap: var(--op-space-3);

      li {
        display: flex;
        flex-direction: column;
        gap: var(--op-space-1);
        padding: var(--op-space-3);
        background: var(--op-surface);
        border: 1px solid var(--op-border);
        border-radius: var(--op-radius);
      }
    }
    &__tile--alerta {
      background: var(--op-warning-bg) !important;
      color: var(--op-warning-fg);
    }
    &__tile-n {
      font-size: var(--op-font-lg);
      font-weight: var(--op-weight-bold);
    }
    &__tile-l {
      font-size: var(--op-font-sm);
    }
    &__cabecera {
      display: flex;
      align-items: center;
      justify-content: space-between;
      flex-wrap: wrap;
      gap: var(--op-space-2);
      margin-top: var(--op-space-3);
    }
    &__subtitulo {
      font-weight: var(--op-weight-bold);
    }
    &__check {
      display: flex;
      align-items: center;
      gap: var(--op-space-2);
      min-height: 44px;
      font-size: var(--op-font-sm);
    }
    &__filtros {
      display: flex;
      gap: var(--op-space-1);
    }
    &__sub {
      display: block;
      font-size: var(--op-font-sm);
      color: var(--op-text-secondary);
    }
    &__reservado {
      font-style: italic;
      color: var(--op-text-secondary);
    }
    &__truncar {
      max-width: 260px;
      overflow: hidden;
      text-overflow: ellipsis;
      white-space: nowrap;
    }
    &__pag {
      display: flex;
      align-items: center;
      gap: var(--op-space-3);
      justify-content: flex-end;
    }
  }
</style>
