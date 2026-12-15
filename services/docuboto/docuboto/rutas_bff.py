# OrpycaMCP — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
# Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
# Contacto: aurigadl@gmail.com
#
# Software libre: este archivo se distribuye bajo la Licencia Pública General
# Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
# conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
# SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.

"""La lista blanca del proxy BFF, generada desde el OpenAPI de la app (ADR-056 §2).

El frontend tiene un solo proxy (`frontend/src/routes/api/[...ruta]/+server.js`)
y reenvía solo lo que está en esta tabla. La tabla no se escribe a mano: sale de
las rutas `/api/v1/*` que la app publica, y cada una lleva si es pública con la
MISMA regla que aplica el middleware de identidad (`usuario._es_publica`). Así una
ruta nueva del API está en el BFF sin crear un archivo, y una ruta marcada pública
por error no puede nacer en el frontend sin nacer antes en la app.

    python -m docuboto.rutas_bff           # reescribe la tabla
    python -m docuboto.rutas_bff --check   # 1 si la tabla no está al día (CI)

Quedan FUERA, aunque la app las publique:

- Las que entregan o revocan tokens (`/auth/login`, `/auth/refresh`, `/auth/logout`):
  el frontend las llama desde su propio servidor y guarda el resultado en cookies
  `httpOnly` (ADR-011). Por el BFF, el token llegaría al JavaScript del navegador.
- Las que llama un tercero, no una persona: la devolución del operador postal y
  las de cosecha (OAI-PMH, CMIS). Entran por el host del API, no por el frontend.
- `POST /public/{tenant}/pqrs`: la radicación heredada sigue siendo API pública
  publicada, pero ninguna pantalla la llama (la del frontend es la ventanilla).
  Quien la use entra por el host del API.
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

from orpycamcp_common.usuario import _es_publica

#: (patrón, motivo). Un patrón es una expresión sobre la ruta del OpenAPI.
EXCLUIDAS: tuple[tuple[str, str], ...] = (
    (r"^/api/v1/auth/(login|refresh|logout)$", "entrega o revoca tokens"),
    (r"^/api/v1/public/postal/callback/", "devolución del operador postal"),
    (r"^/api/v1/public/(archive/)?oai/", "cosecha OAI-PMH"),
    (r"^/api/v1/public/cmis/", "cosecha CMIS"),
    (r"^/api/v1/public/\{tenant\}/pqrs$", "radicación heredada; ninguna pantalla la llama"),
)

_METODOS = ("get", "post", "put", "patch", "delete")

DESTINO = Path(__file__).resolve().parents[3] / "frontend/src/lib/server/rutasBff.generated.js"

_CABECERA = """\
// Docuboto — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
// Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
// Contacto: aurigadl@gmail.com
//
// Software libre: este archivo se distribuye bajo la Licencia Pública General
// Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
// conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
// SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.

// GENERADO por `npm run rutas:bff` (services/docuboto/docuboto/rutas_bff.py)
// desde el OpenAPI de la app. No se edita a mano: CI falla si no está al día.
//
// La lista blanca del proxy BFF (ADR-056). `publica` sale de la misma regla que
// aplica la app (`usuario._es_publica`); una ruta pública por error es una
// exposición sin sesión, y el guardián del frontend fija el conjunto exacto.
"""


def _excluida(ruta: str) -> bool:
    return any(re.search(patron, ruta) for patron, _ in EXCLUIDAS)


def rutas(openapi: dict) -> list[dict]:
    """Las operaciones `/api/v1/*` del OpenAPI que el BFF reenvía, ordenadas."""
    filas = []
    for ruta, operaciones in openapi["paths"].items():
        if not ruta.startswith("/api/v1/") or _excluida(ruta):
            continue
        for metodo in _METODOS:
            if metodo in operaciones:
                filas.append(
                    {
                        "metodo": metodo.upper(),
                        "ruta": ruta,
                        "publica": _es_publica(ruta, openapi_publico=False),
                    }
                )
    return sorted(filas, key=lambda f: (f["ruta"], f["metodo"]))


def render(filas: list[dict]) -> str:
    lineas = [
        "  { "
        + f"metodo: {json.dumps(f['metodo'])}, ruta: {json.dumps(f['ruta'])}, "
        + f"publica: {'true' if f['publica'] else 'false'}"
        + " },"
        for f in filas
    ]
    return (
        _CABECERA
        + "\n/** @type {ReadonlyArray<{metodo: string, ruta: string, publica: boolean}>} */\n"
        + "export const RUTAS = Object.freeze([\n"
        + "\n".join(lineas)
        + "\n]);\n"
    )


def generar() -> str:
    from docuboto.main import create_app

    app = create_app(with_lifespan=False, with_ops=False, rate_limit=False)
    return render(rutas(app.openapi()))


def main(argv: list[str]) -> int:
    contenido = generar()
    if "--check" in argv:
        if not DESTINO.exists() or DESTINO.read_text(encoding="utf-8") != contenido:
            print(
                f"{DESTINO} no está al día con el OpenAPI: ejecuta `npm run rutas:bff`.",
                file=sys.stderr,
            )
            return 1
        return 0
    DESTINO.write_text(contenido, encoding="utf-8")
    print(f"{DESTINO}: {contenido.count('metodo:')} rutas")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
