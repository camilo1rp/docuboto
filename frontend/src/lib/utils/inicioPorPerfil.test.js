// Docuboto — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
// Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
// Contacto: aurigadl@gmail.com
//
// Software libre: este archivo se distribuye bajo la Licencia Pública General
// Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
// conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
// SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.

import { describe, it, expect, vi } from "vitest";
import { esVentanilla, inicioPorPerfil } from "./inicioPorPerfil.js";
import { NAV_GRUPOS, NAV_ITEMS, agruparNavItems, filterVisibleNavItems } from "./navItems.js";
import { pantallaDeInicio } from "$lib/services/inicio.server.js";

const VENTANILLA = ["PERM_RADI", "PERM_RADI_ENTRADA", "PERM_RADI_SALIDA", "PERM_RADI_INTERNO"];
const visibles = (/** @type {string[]} */ p) =>
  filterVisibleNavItems(NAV_ITEMS, p, []).map((i) => i.label);

describe("pantalla de inicio por perfil (CR-001 UI-62)", () => {
  it.each([
    ["ventanilla", VENTANILLA, "/radicar"],
    ["funcionario", ["PERM_RADI", "PERM_TRAMITAR"], "/bandeja"],
    ["funcionario que también radica", [...VENTANILLA, "PERM_TRAMITAR"], "/bandeja"],
    ["quien firma", ["PERM_RADI", "PERM_TRAMITAR", "PERM_FIRMA"], "/dashboard"],
    ["ventanilla que firma", [...VENTANILLA, "PERM_FIRMA"], "/dashboard"],
    ["quien no puede abrir la bandeja", ["USUA_PERM_EXPEDIENTE"], "/dashboard"],
  ])("%s", (_, permisos, destino) => expect(inicioPorPerfil(permisos)).toBe(destino));

  it("si no se leyeron los permisos, al panel", () =>
    expect(inicioPorPerfil(null)).toBe("/dashboard"));

  it("quien administra no es ventanilla", () =>
    expect(esVentanilla([...VENTANILLA, "USUA_PERM_ADMIN"])).toBe(false));
});

describe("pantallaDeInicio lee los permisos de /auth/me", () => {
  const token = `x.${btoa(JSON.stringify({ tenant_slug: "demo" }))}.y`;

  it("con la entidad y el token de la persona", async () => {
    const f = vi.fn(async () => Response.json({ permissions: VENTANILLA }));
    expect(await pantallaDeInicio(/** @type {any} */ (f), token)).toBe("/radicar");
    const [url, opciones] = /** @type {any[]} */ (f.mock.calls[0]);
    expect(url).toMatch(/\/auth\/me$/);
    expect(opciones.headers).toEqual({
      Authorization: `Bearer ${token}`,
      "X-Tenant-Slug": "demo",
    });
  });

  it("un fallo no impide entrar", async () => {
    const cae = async () => {
      throw new Error("red");
    };
    expect(await pantallaDeInicio(/** @type {any} */ (cae), token)).toBe("/dashboard");
    const no = async () => new Response("{}", { status: 503 });
    expect(await pantallaDeInicio(/** @type {any} */ (no), token)).toBe("/dashboard");
  });
});

describe("menú por grupos (CR-001 UI-61, UI-66)", () => {
  it("la ventanilla ve cinco destinos", () =>
    expect(visibles(VENTANILLA)).toEqual(["Bandeja", "Radicar", "Búsqueda", "Correo", "Envíos"]));

  it("todo destino tiene un grupo que existe", () => {
    const ids = NAV_GRUPOS.map((g) => g.id);
    for (const i of NAV_ITEMS) expect(ids, i.label).toContain(i.group);
  });

  it("Administración solo sale a quien administra, y un grupo vacío no sale", () => {
    const grupos = (/** @type {string[]} */ p) =>
      agruparNavItems(filterVisibleNavItems(NAV_ITEMS, p, [])).map((g) => g.id);
    const todosMenosAdmin = [
      ...new Set(
        NAV_ITEMS.flatMap((i) => [i.permission, ...(i.permissions ?? [])]).filter(
          (p) => p && p !== "USUA_PERM_ADMIN",
        ),
      ),
    ];
    expect(grupos(/** @type {string[]} */ (todosMenosAdmin))).toEqual(["trabajo", "archivo"]);
    expect(grupos(["USUA_PERM_ADMIN"])).toContain("administracion");
    expect(grupos(VENTANILLA)).toEqual(["trabajo"]);
  });
});
