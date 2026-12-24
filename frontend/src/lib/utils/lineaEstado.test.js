// Docuboto — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
// Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
// Contacto: aurigadl@gmail.com
//
// Software libre: este archivo se distribuye bajo la Licencia Pública General
// Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
// conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
// SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.

import { describe, it, expect, vi, afterEach } from "vitest";
import { lineaEstado, leerCircuito, leerBorradorDeRespuesta } from "./lineaEstado.js";

/** @param {ReturnType<typeof lineaEstado>} l @param {string} clave */
const paso = (l, clave) => l.pasos.find((p) => p.clave === clave);
const b = (/** @type {string} */ estado) => ({ id: "b1", estado });
const turno = (/** @type {string} */ rol, estado = "pendiente") => ({ rol, estado });

describe("lineaEstado", () => {
  it("en redacción, sigue terminar el borrador", () => {
    const l = lineaEstado({ borrador: b("borrador"), circuito: null });
    expect(l.pasos.map((p) => p.titulo)).toEqual(["Borrador", "Visto bueno", "Firma", "Envío"]);
    expect(paso(l, "borrador")?.estado).toBe("actual");
    expect(paso(l, "envio")?.detalle).toBe("Después de radicar");
    expect(l.siguiente?.href).toBe("/borradores?id=b1");
  });

  it("con turnos abiertos cuenta los vistos buenos y lleva a Firmas", () => {
    const items = [turno("visto_bueno", "aprobado"), turno("visto_bueno"), turno("firma")];
    const l = lineaEstado({ borrador: b("aprobado"), circuito: { items } });
    expect(paso(l, "visto_bueno")).toMatchObject({ estado: "actual", detalle: "1 de 2" });
    expect(paso(l, "firma")?.estado).toBe("pendiente");
    expect(l.siguiente).toMatchObject({ texto: "Dar el visto bueno", href: "/firmas" });
  });

  it("dados los vistos buenos, toca firmar", () => {
    const items = [turno("visto_bueno", "aprobado"), turno("firma")];
    const l = lineaEstado({ borrador: b("aprobado"), circuito: { items } });
    expect(paso(l, "firma")?.estado).toBe("actual");
    expect(l.siguiente?.texto).toBe("Firmar");
  });

  it("aprobado sin circuito NO afirma que esté firmado; sigue radicar", () => {
    const l = lineaEstado({ borrador: b("aprobado"), circuito: null });
    expect(paso(l, "firma")).toMatchObject({ estado: "sin_dato", detalle: "Sin firma pendiente" });
    expect(l.siguiente?.texto).toBe("Radicar la respuesta");
  });

  it("si no se pudo consultar, lo dice", () => {
    const l = lineaEstado({ borrador: b("radicado"), circuito: undefined, envios: undefined });
    for (const c of ["visto_bueno", "firma", "envio"])
      expect(paso(l, c)?.detalle).toBe("No se pudo consultar");
    expect(l.siguiente).toBeNull();
  });

  it("radicada: por enviar, enviada, entregada y devuelta", () => {
    const con = (/** @type {{ estado: string }[]} */ envios) =>
      lineaEstado({ borrador: b("radicado"), circuito: null, envios });
    expect(con([]).siguiente?.href).toBe("/envios");
    expect(paso(con([{ estado: "en_transito" }]), "envio")?.detalle).toBe("Enviado");
    expect(con([{ estado: "en_transito" }]).siguiente).toBeNull();
    expect(paso(con([{ estado: "entregado" }]), "envio")?.detalle).toBe("Entregado");
    expect(paso(con([{ estado: "devuelto" }]), "envio")?.estado).toBe("actual");
    expect(con([{ estado: "devuelto" }]).siguiente?.href).toBe("/envios");
  });

  it("una salida sin borrador no se inventa el visto bueno; con constancia, está firmada", () => {
    const l = lineaEstado({ circuito: null, envios: [], firmas: [{}] });
    expect(paso(l, "visto_bueno")?.detalle).toBe("Sin registro");
    expect(paso(l, "firma")?.detalle).toBe("Firmado");
  });

  it("un interno no lleva envío", () => {
    const l = lineaEstado({ borrador: b("radicado"), tipo: "I", circuito: null, envios: [] });
    expect(paso(l, "envio")).toBeUndefined();
    expect(l.siguiente).toBeNull();
  });
});

describe("lecturas", () => {
  afterEach(() => vi.unstubAllGlobals());

  it("404 es «no hay» y 500 es «no se sabe»", async () => {
    vi.stubGlobal("fetch", async () => new Response("{}", { status: 404 }));
    expect(await leerCircuito("borrador", "b1")).toBeNull();
    vi.stubGlobal("fetch", async () => new Response("{}", { status: 500 }));
    expect(await leerCircuito("borrador", "b1")).toBeUndefined();
  });

  it("busca el borrador vivo de ese radicado, sin pedir los ya radicados", async () => {
    const f = vi.fn(async (/** @type {string} */ u) =>
      Response.json(
        u.endsWith("=aprobado")
          ? [{ id: "x", radicado_padre_id: "p1" }]
          : [{ id: "y", radicado_padre_id: "p2" }],
      ),
    );
    vi.stubGlobal("fetch", f);
    expect((await leerBorradorDeRespuesta("p1"))?.id).toBe("x");
    expect(await leerBorradorDeRespuesta("p3")).toBeNull();
    expect(f.mock.calls.some(([u]) => u.includes("radicado"))).toBe(false);
  });
});
