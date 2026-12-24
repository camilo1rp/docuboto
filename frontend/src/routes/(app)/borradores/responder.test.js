// Docuboto — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
// Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
// Contacto: aurigadl@gmail.com
//
// Software libre: este archivo se distribuye bajo la Licencia Pública General
// Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
// conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
// SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.

/**
 * Responder una entrada abre un borrador ligado a ella (CR-001 UI-44): asunto y
 * destinatario puestos, y el vínculo viaja al crearlo.
 */
import { describe, it, expect, beforeEach, afterEach, vi } from "vitest";
import { render, screen, fireEvent, waitFor } from "@testing-library/svelte";
import { initSession, clearSession } from "$lib/stores/auth.js";

const nav = vi.hoisted(() => ({ page: { url: new URL("http://x/borradores") }, goto: vi.fn() }));
vi.mock("$app/state", () => ({ page: nav.page }));
vi.mock("$app/navigation", () => ({ goto: nav.goto }));

import Pagina from "./+page.svelte";

const ENTRADA = {
  id: "p1",
  tracking_number: "2026-E-1",
  subject: "Bache en la vía",
  doc_type: "E",
  origin_dept_code: null,
};
const borrador = (/** @type {object} */ extra = {}) => ({
  id: "b1",
  doc_type: "S",
  subject: "Respuesta a Bache en la vía",
  dest_dept: "Ana Ruiz",
  dest_dept_code: null,
  cuerpo: null,
  plantilla_id: null,
  radicado_padre_id: "p1",
  estado: "borrador",
  radicado_id: null,
  creado_por: "u1",
  created_at: "2026-12-01T10:00:00Z",
  updated_at: "2026-12-01T10:00:00Z",
  ...extra,
});
const datos = (/** @type {any[]} */ borradores = []) => ({
  borradores,
  plantillas: [],
  dependencias: [{ codigo: 20, nombre: "Jurídica", sigla: "JUR" }],
  dependenciasError: null,
  tiposDocumentales: [],
  tiposError: null,
  loadError: null,
  initialEstado: "",
});

/** @param {{ entrada?: object, actores?: object[], docStatus?: number }} [o] */
function simular({ entrada = ENTRADA, actores, docStatus = 200 } = {}) {
  const f = vi.fn(async (/** @type {any} */ url, /** @type {any} */ init) => {
    const u = String(url);
    if (init?.method === "POST" && u === "/api/v1/borradores")
      return Response.json(borrador(), { status: 201 });
    if (init?.method === "PATCH") return Response.json(borrador());
    if (u === "/api/v1/documents/p1") return Response.json(entrada, { status: docStatus });
    if (u.endsWith("/actores"))
      return Response.json(
        actores ?? [
          { rol: "remitente", nombre: "Otro", principal: false },
          { rol: "remitente", nombre: "Ana Ruiz", principal: true },
        ],
      );
    if (u === "/api/v1/borradores/b1") return Response.json(borrador());
    if (u.includes("pickable")) return Response.json([]);
    return Response.json({}, { status: 404 });
  });
  vi.stubGlobal("fetch", f);
  return f;
}
const abrir = (/** @type {string} */ query, /** @type {any[]} */ lista = []) => {
  nav.page.url = new URL(`http://x/borradores${query}`);
  return render(Pagina, { props: { data: /** @type {any} */ (datos(lista)) } });
};
const valor = (/** @type {RegExp} */ l) =>
  /** @type {HTMLInputElement} */ (screen.getByLabelText(l)).value;

describe("borradores — responder una entrada", () => {
  beforeEach(() => {
    nav.goto.mockClear();
    clearSession();
    initSession(
      /** @type {any} */ ({
        sub: "s",
        user_id: "u1",
        email: "a@b.co",
        name: "A",
        roles: [],
        tenant_slug: "demo",
        permissions: ["PERM_RADI"],
      }),
    );
  });
  afterEach(() => vi.unstubAllGlobals());

  it("precarga asunto y remitente principal, y crea el borrador ligado", async () => {
    const f = simular();
    abrir("?nuevo=1&padre=p1");
    await screen.findByText("2026-E-1");
    expect(valor(/Asunto/)).toBe("Respuesta a Bache en la vía");
    expect(valor(/Destinatario/)).toBe("Ana Ruiz");
    await fireEvent.click(screen.getByRole("button", { name: /Crear borrador/ }));
    await waitFor(() => expect(nav.goto).toHaveBeenCalled());
    const post = f.mock.calls.find(([, i]) => i?.method === "POST");
    expect(JSON.parse(post?.[1].body)).toMatchObject({
      radicado_padre_id: "p1",
      dest_dept: "Ana Ruiz",
      dest_dept_code: null,
    });
    // Queda en el mismo borrador, con su línea de estado, y no en «nuevo».
    expect(nav.goto.mock.calls[0][0]).toBe("/borradores?id=b1");
    expect(await screen.findByRole("list", { name: "Estado de la respuesta" })).toBeTruthy();
  });

  it("sin remitente externo, va a la dependencia de origen por su código", async () => {
    simular({ entrada: { ...ENTRADA, origin_dept_code: 20 }, actores: [] });
    abrir("?nuevo=1&padre=p1");
    await screen.findByText("2026-E-1");
    expect(screen.queryByLabelText(/Destinatario/)).toBeNull();
    expect(valor(/Dependencia destino/)).toBe("20");
  });

  it("avisa si el radicado ya tiene una respuesta en borrador", async () => {
    simular();
    abrir("?nuevo=1&padre=p1", [borrador()]);
    expect(await screen.findByText(/ya tiene una respuesta en borrador/)).toBeTruthy();
  });

  it("si el radicado no se alcanza, no abre un formulario suelto", async () => {
    simular({ docStatus: 404 });
    abrir("?nuevo=1&padre=p1");
    await new Promise((r) => setTimeout(r, 20));
    expect(screen.queryByRole("button", { name: /Crear borrador/ })).toBeNull();
  });

  it("un borrador nuevo después de responder no hereda el vínculo", async () => {
    const f = simular();
    abrir("?nuevo=1&padre=p1");
    await screen.findByText("2026-E-1");
    await fireEvent.click(screen.getByRole("button", { name: /Nuevo borrador/ }));
    await fireEvent.input(screen.getByLabelText(/Asunto/), { target: { value: "Otro" } });
    await fireEvent.click(screen.getByRole("button", { name: /Crear borrador/ }));
    await waitFor(() => expect(f.mock.calls.some(([, i]) => i?.method === "POST")).toBe(true));
    const post = f.mock.calls.find(([, i]) => i?.method === "POST");
    expect(JSON.parse(post?.[1].body).radicado_padre_id).toBeNull();
  });

  it("?id= abre ese borrador; cambiar el destinatario lo guarda", async () => {
    const f = simular();
    abrir("?id=b1");
    await waitFor(() => expect(valor(/Destinatario/)).toBe("Ana Ruiz"));
    await fireEvent.input(screen.getByLabelText(/Destinatario/), { target: { value: "Luis" } });
    await fireEvent.click(screen.getByRole("button", { name: /Guardar cambios/ }));
    await waitFor(() => expect(f.mock.calls.some(([, i]) => i?.method === "PATCH")).toBe(true));
    const patch = f.mock.calls.find(([, i]) => i?.method === "PATCH");
    expect(JSON.parse(patch?.[1].body).dest_dept).toBe("Luis");
  });
});
