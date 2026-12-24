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
  Línea de estado de un radicado abierto en la Bandeja: la del borrador que
  responde a una Entrada, o la de la propia Salida. Sin nada que contar, no
  ocupa sitio.
-->
<script>
  import { permissions } from "$lib/stores/auth.js";
  import {
    lineaEstado,
    leerBorrador,
    leerBorradorDeRespuesta,
    leerCircuito,
    leerEnvios,
    leerFirmas,
  } from "$lib/utils/lineaEstado.js";
  import LineaEstado from "./LineaEstado.svelte";

  /** @type {import('$lib/types/api.js').DocumentResponse|null} */
  export let doc = null;

  /** @type {ReturnType<typeof lineaEstado>|null} */
  let linea = null;
  // Una lectura tardía del radicado anterior no pisa la del actual.
  let turno = 0;

  $: puedeVer = $permissions.includes("PERM_RADI");
  $: cargar(puedeVer ? doc?.id : undefined, doc?.doc_type, doc?.status);

  /** @param {string|undefined} id @param {string|undefined} tipo @param {string|undefined} _estado */
  async function cargar(id, tipo, _estado) {
    const mio = ++turno;
    linea = null;
    if (!id || (tipo !== "E" && tipo !== "S")) return;
    const nueva = tipo === "E" ? await deEntrada(id) : await deSalida(id);
    if (mio === turno) linea = nueva;
  }

  /** @param {string} id */
  async function deEntrada(id) {
    const borrador = await leerBorradorDeRespuesta(id);
    if (!borrador) return null;
    const circuito = await leerCircuito("borrador", borrador.id);
    return lineaEstado({ borrador, tipo: borrador.doc_type, circuito });
  }

  /** @param {string} id */
  async function deSalida(id) {
    const origen = /** @type {any} */ (doc?.metadata)?.from_borrador;
    const [borrador, circuito, envios, firmas] = await Promise.all([
      origen ? leerBorrador(origen) : null,
      leerCircuito("radicado", id),
      $permissions.includes("PERM_RADI_SALIDA") ? leerEnvios(id) : undefined,
      $permissions.includes("PERM_FIRMA") ? leerFirmas(id) : undefined,
    ]);
    return lineaEstado({ borrador, tipo: "S", circuito, envios, firmas });
  }
</script>

{#if linea}
  <section class="linea-radicado" aria-labelledby="linea-radicado-titulo">
    <h4 id="linea-radicado-titulo" class="linea-radicado__titulo">
      {doc?.doc_type === "E" ? "Respuesta en curso" : "Estado de la salida"}
    </h4>
    <LineaEstado {...linea} />
  </section>
{/if}

<style lang="scss">
  .linea-radicado {
    display: flex;
    flex-direction: column;
    gap: var(--op-space-2);

    &__titulo {
      margin: 0;
      font-size: var(--op-font-sm);
      font-weight: var(--op-weight-medium);
      color: var(--op-text-secondary);
    }
  }
</style>
