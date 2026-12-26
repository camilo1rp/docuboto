// Docuboto — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
// Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
// Contacto: aurigadl@gmail.com
//
// Software libre: este archivo se distribuye bajo la Licencia Pública General
// Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
// conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
// SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.

/**
 * Un paso creado sin fecha pierde el plazo del radicado: ni semáforo ni aviso de
 * vencidos. Trasladar y Asignar la traen escrita.
 */
import { afterEach, describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen, waitFor } from "@testing-library/svelte";
import AsignarModal from "./AsignarModal.svelte";
import TrasladarModal from "./TrasladarModal.svelte";

const VENCE = "2027-01-08";
const FIN_DEL_DIA = new Date(`${VENCE}T23:59:59`).toISOString();
const step = {
  id: "p-1",
  radicado_id: "r-1",
  tracking_number: "2026-DEMO-E-000001",
  to_dept: "Jurídica",
  to_dept_code: 7,
  doc_type: "E",
  status: "pending",
  due_at: null,
};
const dependencias = [{ value: "12", label: "Archivo" }];

const original = globalThis.fetch;
afterEach(() => {
  globalThis.fetch = original;
});

const json = (cuerpo, status = 200) => new Response(JSON.stringify(cuerpo), { status });

/** @param {() => Response|Promise<Response>} radicado */
function servidor(radicado = () => json({ id: "r-1", due_date: VENCE })) {
  globalThis.fetch = vi.fn(async (url) => {
    if (String(url).includes("/users/pickable")) return json([]);
    if (String(url).includes("/documents/")) return radicado();
    return json({ id: "p-2" });
  });
}
const enviado = (ruta) => {
  const llamada = globalThis.fetch.mock.calls.find(([u]) => String(u).endsWith(ruta));
  return llamada ? JSON.parse(llamada[1].body) : null;
};
const consultoRadicado = () =>
  globalThis.fetch.mock.calls.some(([u]) => String(u).includes("/documents/"));
const fecha = () => screen.getByLabelText(/fecha límite/i);
const elegirDestino = () =>
  fireEvent.change(screen.getByLabelText(/dependencia destino/i), { target: { value: "12" } });

describe("Trasladar", () => {
  it("desde el detalle trae la fecha del radicado, sin consultarla, y la envía", async () => {
    servidor();
    render(TrasladarModal, { props: { open: true, step, dependencias, vence: VENCE } });
    expect(fecha()).toHaveValue(VENCE);
    expect(screen.getByText("Es la fecha en que vence el radicado.")).toBeInTheDocument();
    await elegirDestino();
    await fireEvent.click(screen.getByRole("button", { name: "Trasladar" }));
    await waitFor(() => expect(enviado("/transfer")?.due_at).toBe(FIN_DEL_DIA));
    expect(consultoRadicado()).toBe(false);
  });

  it("desde el Tablero la consulta: el paso no la trae", async () => {
    servidor();
    render(TrasladarModal, { props: { open: true, step, dependencias } });
    await waitFor(() => expect(fecha()).toHaveValue(VENCE));
  });

  it("si se envía antes de que llegue la fecha, la espera", async () => {
    /** @type {(r: Response) => void} */
    let responder = () => {};
    servidor(() => new Promise((ok) => (responder = ok)));
    render(TrasladarModal, { props: { open: true, step, dependencias } });
    await elegirDestino();
    await fireEvent.click(screen.getByRole("button", { name: "Trasladar" }));
    expect(enviado("/transfer")).toBeNull();
    responder(json({ id: "r-1", due_date: VENCE }));
    await waitFor(() => expect(enviado("/transfer")?.due_at).toBe(FIN_DEL_DIA));
  });

  it("no pisa la fecha que la persona ya escribió", async () => {
    /** @type {(r: Response) => void} */
    let responder = () => {};
    servidor(() => new Promise((ok) => (responder = ok)));
    render(TrasladarModal, { props: { open: true, step, dependencias } });
    await fireEvent.input(fecha(), { target: { value: "2027-01-04" } });
    responder(json({ id: "r-1", due_date: VENCE }));
    await screen.findByText("El radicado vence el 8 ene 2027.");
    expect(fecha()).toHaveValue("2027-01-04");
  });

  it("si no se puede consultar lo dice, y deja trasladar", async () => {
    servidor(() => json({ error: "x" }, 500));
    render(TrasladarModal, { props: { open: true, step, dependencias } });
    await screen.findByText(/no se pudo consultar cuándo vence el radicado/i);
    await elegirDestino();
    await fireEvent.click(screen.getByRole("button", { name: "Trasladar" }));
    await waitFor(() => expect(enviado("/transfer")).toBeTruthy());
  });

  it("borrar la fecha avisa de lo que se pierde", async () => {
    servidor();
    render(TrasladarModal, { props: { open: true, step, dependencias, vence: VENCE } });
    await fireEvent.input(fecha(), { target: { value: "" } });
    expect(screen.getByText(/queda sin semáforo ni aviso de vencimiento/i)).toBeInTheDocument();
  });

  it("un radicado sin plazo no inventa ninguno", async () => {
    servidor();
    render(TrasladarModal, { props: { open: true, step, dependencias, vence: null } });
    expect(fecha()).toHaveValue("");
    expect(consultoRadicado()).toBe(false);
  });
});

describe("Asignar", () => {
  it("trae la fecha del radicado y la envía", async () => {
    servidor();
    const radicado = { id: "r-1", tracking_number: "2026-DEMO-E-000001", due_date: VENCE };
    render(AsignarModal, { props: { open: true, radicado, dependencias } });
    expect(fecha()).toHaveValue(VENCE);
    await elegirDestino();
    await fireEvent.click(screen.getByRole("button", { name: "Asignar" }));
    await waitFor(() => expect(enviado("/assign")?.due_at).toBe(FIN_DEL_DIA));
  });
});
