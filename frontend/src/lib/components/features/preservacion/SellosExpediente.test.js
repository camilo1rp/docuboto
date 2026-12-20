// Docuboto — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
// Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
// Contacto: aurigadl@gmail.com
//
// Software libre: este archivo se distribuye bajo la Licencia Pública General
// Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
// conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
// SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.

/**
 * SellosExpediente.test.js — los sellos de un expediente (ADR-050): un error no
 * se dice «sin sellos»; retención diferida y objetos pendientes se nombran.
 */
import { describe, it, expect } from "vitest";
import { render, screen } from "@testing-library/svelte";

import SellosExpediente from "./SellosExpediente.svelte";

const SELLO = {
  id: "s-1",
  event: "expediente_closed",
  status: "pending",
  retain_until: null,
  deferred_reason: "valoracion_pendiente",
  legal_hold: true,
  manifest_sha256: null,
  sealed_at: null,
  created_at: "2026-12-10T00:00:00Z",
  last_error: "S3Error: sin credenciales",
  objects: [
    { role: "index", name: "indice.xml", sha256: "a".repeat(64), size: 10, sealed_at: null },
  ],
};

describe("SellosExpediente", () => {
  it("un sello pendiente con retención diferida y su último error", () => {
    render(SellosExpediente, {
      props: { estado: { status: "loaded", items: [SELLO], errorMsg: null } },
    });
    expect(screen.getByText("Cierre del expediente")).toBeInTheDocument();
    expect(screen.getByText("Pendiente")).toBeInTheDocument();
    expect(screen.getByText("Retención legal")).toBeInTheDocument();
    expect(screen.getByText("Diferida: espera la valoración")).toBeInTheDocument();
    expect(screen.getByText("S3Error: sin credenciales")).toBeInTheDocument();
    expect(screen.getByText("Índice electrónico: indice.xml")).toBeInTheDocument();
  });

  it("un sellado enseña la huella del manifiesto y no el error", () => {
    render(SellosExpediente, {
      props: {
        estado: {
          status: "loaded",
          items: [
            {
              ...SELLO,
              status: "sealed",
              deferred_reason: null,
              retain_until: "2036-12-01T00:00:00Z",
              manifest_sha256: "b".repeat(64),
              sealed_at: "2026-12-11T00:00:00Z",
            },
          ],
          errorMsg: null,
        },
      },
    });
    expect(screen.getByText("Sellado", { selector: "dt" })).toBeInTheDocument();
    expect(screen.getByText(`${"b".repeat(16)}…`)).toBeInTheDocument();
    expect(screen.queryByText(/S3Error/)).not.toBeInTheDocument();
  });

  it("error: «no se pudieron cargar», nunca «Sin sellos»", () => {
    render(SellosExpediente, {
      props: { estado: { status: "error", items: [], errorMsg: "Servicio caído" } },
    });
    expect(screen.getByText("No se pudieron cargar los sellos")).toBeInTheDocument();
    expect(screen.queryByText("Sin sellos")).not.toBeInTheDocument();
  });

  it("vacío de verdad: explica cuándo se sella", () => {
    render(SellosExpediente, { props: { estado: { status: "empty", items: [], errorMsg: null } } });
    expect(screen.getByText("Sin sellos")).toBeInTheDocument();
  });
});
