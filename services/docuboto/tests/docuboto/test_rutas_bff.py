# OrpycaMCP — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
# Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
# Contacto: aurigadl@gmail.com
#
# Software libre: este archivo se distribuye bajo la Licencia Pública General
# Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
# conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
# SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.

"""La lista blanca del BFF está al día con el OpenAPI (ADR-056 §2)."""

from __future__ import annotations

from docuboto import rutas_bff


def test_la_tabla_del_frontend_esta_al_dia() -> None:
    assert rutas_bff.main(["--check"]) == 0, "ejecuta `npm run rutas:bff` y commitea la tabla"


def test_las_rutas_que_entregan_tokens_no_pasan_por_el_bff() -> None:
    openapi = {
        "paths": {
            "/api/v1/auth/login": {"post": {}},
            "/api/v1/auth/refresh": {"post": {}},
            "/api/v1/auth/logout": {"post": {}},
            "/api/v1/auth/me": {"get": {}},
            "/api/v1/public/postal/callback/{tenant_slug}": {"post": {}},
            "/api/v1/public/oai/{tenant}": {"get": {}},
            "/api/v1/public/{tenant}/ventanilla": {"post": {}},
            "/api/v1/public/{tenant}/pqrs": {"post": {}},
            "/ppi/v1/{slug}/content": {"post": {}},
        }
    }

    filas = rutas_bff.rutas(openapi)

    assert filas == [
        {"metodo": "GET", "ruta": "/api/v1/auth/me", "publica": False},
        {"metodo": "POST", "ruta": "/api/v1/public/{tenant}/ventanilla", "publica": True},
    ]
