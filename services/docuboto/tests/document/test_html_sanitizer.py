# Docuboto — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
# Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
# Contacto: aurigadl@gmail.com
#
# Software libre: este archivo se distribuye bajo la Licencia Pública General
# Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
# conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
# SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.

"""El cuerpo rico de una Salida/Interno se sanea en la app, no en una pantalla (T-12b).

Antes lo saneaba solo el proxy de `/radicar`: `POST /api/v1/documents` por la API,
el MCP o `/documents/{id}/respuesta` guardaba el HTML tal cual llegaba.
"""

from __future__ import annotations

import pytest

from document.core.html_sanitizer import sanitize_html
from document.schemas.document import DocumentCreate


class TestFormatoPermitido:
    def test_conserva_el_formato_del_editor(self) -> None:
        cuerpo = (
            "<h2>Título</h2><p>Hola <strong>mundo</strong> y <em>texto</em></p>"
            "<ul><li>uno</li><li>dos</li></ul><blockquote>cita</blockquote>"
            "<pre><code>x</code></pre><p>a<br>b</p><hr>"
        )
        assert sanitize_html(cuerpo) == cuerpo

    def test_un_enlace_valido_sale_con_target_y_rel_fijos(self) -> None:
        salida = sanitize_html(
            '<p><a href="https://orpyca.com" target="_self" rel="opener">sitio</a></p>'
        )
        assert salida == (
            '<p><a href="https://orpyca.com" target="_blank" '
            'rel="noopener noreferrer nofollow">sitio</a></p>'
        )

    @pytest.mark.parametrize("href", ["mailto:a@b.co", "/bandeja", "#seccion"])
    def test_mailto_y_relativas_pasan(self, href: str) -> None:
        assert f'href="{href}"' in sanitize_html(f'<a href="{href}">ir</a>')

    def test_el_parrafo_vacio_del_editor_no_es_un_cuerpo(self) -> None:
        assert sanitize_html("<p></p>") == ""

    def test_sanear_dos_veces_no_cambia_nada(self) -> None:
        una = sanitize_html('<p>2 &lt; 3 &amp; <a href="/x">y</a></p>')
        assert sanitize_html(una) == una


class TestVectores:
    @pytest.mark.parametrize(
        "entrada",
        [
            "<script>alert(1)</script>",
            "<p>hola</p><script>alert(1)</script>",
            "<p>x</p><script>alert(1)",
            "<scr<script>ipt>alert(1)",
            '<img src=x onerror="alert(1)">',
            '<p onclick="alert(1)" onmouseover="alert(2)">x</p>',
            '<iframe src="https://evil"></iframe>',
            '<svg onload="alert(1)"><circle/></svg>',
            '<a href="javascript:alert(1)">x</a>',
            '<a href="JAVASCRIPT:alert(1)">x</a>',
            '<a href="java\tscript:alert(1)">x</a>',
            '<a href="javascript&colon;alert(1)">x</a>',
            '<a href="vbscript:msgbox(1)">x</a>',
            '<a href="data:text/html,<script>alert(1)</script>">x</a>',
            '<p style="background:url(javascript:alert(1))">x</p>',
            "<!--[if IE]><script>alert(1)</script><![endif]-->",
            "<object data='evil'></object><embed src='evil'>",
            '<form><input onfocus="alert(1)"></form>',
            '<meta http-equiv="refresh" content="0;url=https://evil">',
        ],
    )
    def test_no_sobrevive_nada_ejecutable(self, entrada: str) -> None:
        salida = sanitize_html(entrada).lower()
        for prohibido in (
            "<script",
            "<iframe",
            "<object",
            "<embed",
            "<svg",
            "<img",
            "<form",
            "<input",
            "<meta",
            "onerror",
            "onclick",
            "onload",
            "onfocus",
            "javascript:",
            "vbscript:",
            "style=",
        ):
            assert prohibido not in salida, (entrada, salida)

    def test_una_etiqueta_ajena_se_va_y_su_texto_queda(self) -> None:
        assert sanitize_html("<div>contenido</div>") == "contenido"
        assert sanitize_html('<p>ok<iframe src="x">dentro</iframe></p>') == "<p>ok</p>"

    def test_los_menor_y_mayor_sueltos_se_escapan(self) -> None:
        assert sanitize_html("<p>2 < 3 y 5 > 4</p>") == "<p>2 &lt; 3 y 5 &gt; 4</p>"

    def test_un_href_inseguro_deja_el_ancla_sin_destino(self) -> None:
        assert sanitize_html('<a href="javascript:alert(1)">click</a>') == "<a>click</a>"

    @pytest.mark.parametrize("href", ["//evil.example/x", "\\\\evil.example/x", "/\\evil.example"])
    def test_una_url_sin_esquema_no_sale_del_sitio(self, href: str) -> None:
        assert "evil.example" not in sanitize_html(f'<a href="{href}">ir</a>')

    def test_los_atributos_de_una_etiqueta_permitida_se_descartan(self) -> None:
        assert sanitize_html('<p class="x" id="y" style="color:red">t</p>') == "<p>t</p>"


def _alta(doc_type: str, observations: str | None) -> DocumentCreate:
    return DocumentCreate(
        doc_type=doc_type,
        subject="Asunto",
        doc_class="Petición",
        origin_dept_code=3,
        dest_dept_code=3,
        observations=observations,
    )


class TestDocumentCreate:
    @pytest.mark.parametrize("doc_type", ["S", "I"])
    def test_salida_e_interno_guardan_el_cuerpo_saneado(self, doc_type: str) -> None:
        alta = _alta(doc_type, '<p onclick="x()">Hola</p><script>alert(1)</script>')
        assert alta.observations == "<p>Hola</p>"

    def test_un_cuerpo_que_queda_vacio_es_none(self) -> None:
        assert _alta("S", "<p></p>").observations is None
        assert _alta("S", "<script>alert(1)</script>").observations is None

    def test_la_entrada_es_texto_plano_y_no_se_toca(self) -> None:
        texto = "El ciudadano pide 2 < 3 copias <urgente>"
        assert _alta("E", texto).observations == texto
