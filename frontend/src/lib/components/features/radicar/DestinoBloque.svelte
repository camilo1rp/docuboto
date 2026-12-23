<!--
  Docuboto — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
  Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
  Contacto: aurigadl@gmail.com

  Software libre: este archivo se distribuye bajo la Licencia Pública General
  Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
  conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
  SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.
-->

<!-- De qué dependencia sale y a cuál va el radicado (CR-001 UI-20). -->
<script>
  import FormField from "$lib/components/ui/FormField.svelte";

  /** @type {ReturnType<typeof import('$lib/stores/radicarForm.js').crearFormularioRadicar>} */
  export let form;
  /** @type {Record<string, any>} */
  export let errores = {};
  /** @type {Set<string>} */
  export let marcados = new Set();
  /** @type {(clave: string) => void} */
  export let desmarcar = () => {};
  /** @type {{ value: string, label: string }[]} */
  export let dependenciaOptions = [];

  const chip = (/** @type {string} */ clave) => (marcados.has(clave) ? "IA" : "");
</script>

<!-- Dependencia origen -->
<div class="radicar-step__field" on:change={() => desmarcar("origin_dept_code")}>
  <FormField
    id="origin_dept_code"
    label="Dependencia origen"
    type="select"
    bind:value={$form.originDeptCode}
    required={$form.docType === "S"}
    options={dependenciaOptions}
    error={errores.originDeptCode ?? ""}
    chip={chip("origin_dept_code")}
    onEdit={() => desmarcar("origin_dept_code")}
  />
</div>

<!-- Dependencia destino -->
<div class="radicar-step__field" on:change={() => desmarcar("dest_dept_code")}>
  <FormField
    id="dest_dept_code"
    label="Dependencia destino"
    type="select"
    bind:value={$form.destDeptCode}
    required={$form.docType !== "S"}
    options={dependenciaOptions}
    error={errores.destDeptCode ?? ""}
    chip={chip("dest_dept_code")}
    onEdit={() => desmarcar("dest_dept_code")}
  />
</div>
