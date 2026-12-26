// Docuboto — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
// Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
// Contacto: aurigadl@gmail.com
//
// Software libre: este archivo se distribuye bajo la Licencia Pública General
// Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
// conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
// SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.

/**
 * El inicio de quien firma (CR-001 UI-49): el titular sale de datos, no del asistente, así
 * que con la capa apagada no falta nada ni queda un hueco.
 */
import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { render, screen } from "@testing-library/svelte";
import { clearSession, initSession } from "$lib/stores/auth.js";
import DashboardPage from "./+page.svelte";

const vacio = { items: [], total: 0, error: null };
const datos = (porDecidir) => ({
  porDecidir,
  pendientes: vacio,
  alertas: { items: [], error: null },
  recientes: { items: [], error: null },
  summary: null,
  summaryError: null,
});
const jefe = {
  dependencia: { codigo: 902, nombre: "Oficina Jurídica" },
  firmas: {
    items: [
      { solicitud_id: "s1", rol: "firma", titulo: "Oficio", created_at: "2026-12-20T15:00:00Z" },
    ],
    total: 1,
    error: null,
  },
  vencidos: vacio,
  porVencer: 2,
};

beforeEach(() => {
  initSession({
    sub: "u-1",
    email: "jefe@demo.local",
    name: "Jefe",
    preferred_username: "jefe",
    roles: [],
    tenant_slug: "demo",
    permissions: ["PERM_FIRMA"],
    asistente_habilitado: false,
  });
});
afterEach(clearSession);

describe("/dashboard — quien firma, con el asistente apagado", () => {
  it("titular con datos y «Por decidir» antes que los demás módulos", () => {
    render(DashboardPage, { props: { data: datos(jefe) } });
    expect(screen.getByText("Tiene 2 por vencer en Oficina Jurídica.")).toBeInTheDocument();
    const titulos = screen.getAllByRole("heading", { level: 2 }).map((h) => h.textContent.trim());
    expect(titulos[0]).toBe("Por decidir");
    const bloque = screen.getByRole("heading", { name: "Por decidir" });
    const pagina = screen.getByRole("heading", { level: 1 });
    expect(pagina.compareDocumentPosition(bloque)).toBe(Node.DOCUMENT_POSITION_FOLLOWING);
  });

  it("sin nada por decidir no queda ningún bloque vacío", () => {
    render(DashboardPage, {
      props: { data: datos({ ...jefe, firmas: vacio, porVencer: 0 }) },
    });
    expect(screen.getByText("Nada vencido ni por vencer en Oficina Jurídica.")).toBeTruthy();
    expect(screen.queryByText("Por decidir")).toBeNull();
    for (const seccion of document.querySelectorAll("section")) {
      expect(seccion.textContent.trim()).not.toBe("");
    }
  });

  it("a quien no firma el panel le queda igual", () => {
    render(DashboardPage, { props: { data: datos(null) } });
    expect(screen.queryByText("Por decidir")).toBeNull();
    expect(document.querySelector(".dashboard__titular")).toBeNull();
  });
});
