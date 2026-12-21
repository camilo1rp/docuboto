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
  Quién manda o recibe el documento en Radicar (CR-001 UI-20): el remitente de
  una Entrada o los destinatarios de una Salida, del directorio, y su nombre y
  entidad. Un Interno no tiene actores externos, y eso es correcto.
-->
<script>
  import ActorPicker from "$lib/components/features/terceros/ActorPicker.svelte";
  import FormField from "$lib/components/ui/FormField.svelte";

  /** @type {ReturnType<typeof import('$lib/stores/radicarForm.js').crearFormularioRadicar>} */
  export let form;
  /** @type {Record<string, any>} */
  export let errores = {};
  /** @type {Set<string>} */
  export let marcados = new Set();
  /** @type {(clave: string) => void} */
  export let desmarcar = () => {};
  /** En ventanilla: buscador sin explicación, y nombre y entidad solo si no se eligió ficha. */
  export let compacto = false;

  const chip = (/** @type {string} */ clave) => (marcados.has(clave) ? "IA" : "");

  /**
   * El actor PRINCIPAL alimenta `sender_name`/`sender_entity`.
   *
   * No es un apaño: son las columnas que leen la búsqueda, los reportes, la
   * exportación y el índice electrónico —cuarenta y tres archivos—, y dejarlas
   * vacías rompería todo eso el día que alguien radique con el modelo nuevo.
   *
   * Los actores NO las sustituyen, las explican: dicen a QUIÉN del catálogo
   * corresponde ese nombre y con qué contacto se le atendió. Viajan en el
   * cuerpo del POST y el backend los congela dentro de la MISMA transacción que
   * crea el radicado.
   *
   * (Hasta 2026-09 este comentario afirmaba que los destinatarios adicionales
   * «viven en su propia tabla, cada uno con su contacto congelado». Era falso:
   * nadie llamaba a `/terceros/radicado/{id}/actores` y la tabla estaba vacía
   * sobre 182 radicados. Los destinatarios a partir del segundo se perdían en
   * silencio, contra la regla de negocio que dice que una Salida puede tener
   * varios.)
   *
   * @param {any[]} actores
   */
  function sincronizarPrincipal(actores) {
    const principal = actores[0];
    if (!principal) return;
    $form.senderName = principal.nombre ?? "";
    $form.senderEntity = principal.entidad ?? "";
  }
</script>

{#if $form.docType === "S"}
  <div class="radicar-step__field radicar-step__field--full">
    <ActorPicker
      bind:destinatarios={$form.destinatarios}
      rol="destinatario"
      on:cambio={() => sincronizarPrincipal($form.destinatarios)}
    />
  </div>
{:else if $form.docType === "E"}
  <div class="radicar-step__field radicar-step__field--full">
    <ActorPicker
      bind:destinatarios={$form.remitentes}
      rol="remitente"
      max={1}
      {compacto}
      on:elegido
      on:cambio={() => sincronizarPrincipal($form.remitentes)}
    />
  </div>
{/if}

<!-- Remitente / entidad (solo E y S) -->
{#if ($form.docType === "E" || $form.docType === "S") && !(compacto && $form.remitentes.length)}
  <div class="radicar-step__field" on:input={() => desmarcar("sender_name")}>
    <FormField
      id="sender_name"
      label={$form.docType === "E" ? "Nombre del remitente" : "Nombre del destinatario"}
      type="text"
      bind:value={$form.senderName}
      required={$form.docType === "E"}
      placeholder="Nombre completo"
      error={errores.senderName ?? ""}
      chip={chip("sender_name")}
      onEdit={() => desmarcar("sender_name")}
    />
  </div>
  <div class="radicar-step__field" on:input={() => desmarcar("sender_entity")}>
    <FormField
      id="sender_entity"
      label={$form.docType === "E" ? "Entidad del remitente" : "Entidad del destinatario"}
      type="text"
      bind:value={$form.senderEntity}
      placeholder="Empresa u organismo"
      chip={chip("sender_entity")}
      onEdit={() => desmarcar("sender_entity")}
    />
  </div>
{/if}
