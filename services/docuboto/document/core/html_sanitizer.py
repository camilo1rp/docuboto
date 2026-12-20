# Docuboto — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
# Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
# Contacto: aurigadl@gmail.com
#
# Software libre: este archivo se distribuye bajo la Licencia Pública General
# Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
# conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
# SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.

"""Saneamiento del cuerpo rico (HTML del editor) de un radicado de Salida/Interno.

Vivía solo en el proxy de radicación del frontend (`sanitizeHtml.js`): quien
llamaba a `POST /api/v1/documents` sin pasar por esa pantalla —la API, el MCP,
`POST /documents/{id}/respuesta`— guardaba el HTML tal cual llegaba. Un control
que vive en el cliente no es un control; aquí lo aplica la app a todo alta.

Allowlist estricta sobre el conjunto CERRADO que produce TipTap StarterKit +
Link. Es el único saneador: el del frontend desapareció cuando las plantillas,
lo último que saneaba, pasaron a sanearse aquí (ADR-056). Además de en las
altas, `DocumentResponse.observations_html` y `PlantillaResponse.cuerpo` sanean
al leer, así que un cuerpo escrito por cualquier otra vía tampoco llega a
pintarse sin sanear:

- Una etiqueta fuera de la lista se descarta y su texto se conserva, escapado.
- Ningún atributo sobrevive salvo un `href` validado en `<a>` (http, https,
  mailto o relativo; nunca `javascript:`, `data:`, `vbscript:`, `file:` ni una
  URL sin esquema que salga del sitio, `//host` o `\\\\host`).
- Los bloques peligrosos (script, style, iframe, svg…) se eliminan con su
  contenido; los comentarios y declaraciones, también.

Usa el tokenizador de la biblioteca estándar en vez de expresiones regulares:
decide qué es etiqueta igual que un navegador, que es justo donde un saneador
de regex se queda corto.
"""

from __future__ import annotations

import html
import re
from html.parser import HTMLParser

_ALLOWED = frozenset(
    {
        "p",
        "br",
        "strong",
        "em",
        "s",
        "u",
        "code",
        "pre",
        "h1",
        "h2",
        "h3",
        "h4",
        "h5",
        "h6",
        "ul",
        "ol",
        "li",
        "blockquote",
        "a",
        "hr",
    }
)
_VOID = frozenset({"br", "hr"})
_DANGEROUS = frozenset(
    {
        "script",
        "style",
        "title",
        "textarea",
        "noscript",
        "iframe",
        "object",
        "embed",
        "template",
        "xml",
        "svg",
        "math",
    }
)

#: Espacios y caracteres de control: `java\x00script:` los usa para esquivar la
#: detección del esquema, así que se quitan antes de comparar.
_INVISIBLES = re.compile(r"[\x00-\x20\x7f]+")
_SCHEME = re.compile(r"^[a-z][a-z0-9+.-]*:")


def _safe_href(raw: str | None) -> str | None:
    href = (raw or "").strip()
    if not href:
        return None
    probe = _INVISIBLES.sub("", href).lower()
    if probe.startswith(("javascript:", "data:", "vbscript:", "file:")):
        return None
    # `\\host` lo normaliza el navegador igual que `//host`: se cierran las dos.
    if re.match(r"^[/\\]{2}", probe):
        return None
    if _SCHEME.match(probe) and not probe.startswith(("http:", "https:", "mailto:")):
        return None
    return html.escape(href, quote=True)


class _Sanitizer(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._out: list[str] = []
        self._inside_dangerous = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in _DANGEROUS:
            self._inside_dangerous += 1
            return
        if self._inside_dangerous or tag not in _ALLOWED:
            return
        if tag == "a":
            href = _safe_href(dict(attrs).get("href"))
            self._out.append(
                f'<a href="{href}" target="_blank" rel="noopener noreferrer nofollow">'
                if href
                else "<a>"
            )
        else:
            self._out.append(f"<{tag}>")

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        # `<svg/>` no abre bloque: no hay contenido que descartar.
        if tag in _DANGEROUS:
            return
        self.handle_starttag(tag, attrs)
        if tag in _ALLOWED and tag not in _VOID and not self._inside_dangerous:
            self._out.append(f"</{tag}>")

    def handle_endtag(self, tag: str) -> None:
        if tag in _DANGEROUS:
            self._inside_dangerous = max(0, self._inside_dangerous - 1)
            return
        if self._inside_dangerous or tag not in _ALLOWED or tag in _VOID:
            return
        self._out.append(f"</{tag}>")

    def handle_data(self, data: str) -> None:
        if not self._inside_dangerous:
            self._out.append(html.escape(data, quote=False))

    # Comentarios, `<!DOCTYPE>`, `<?…>` y `<![CDATA[…]]>`: fuera, sin rastro.
    def handle_comment(self, data: str) -> None:
        return

    def handle_decl(self, decl: str) -> None:
        return

    def handle_pi(self, data: str) -> None:
        return

    def unknown_decl(self, data: str) -> None:
        return

    def result(self) -> str:
        return "".join(self._out)


def sanitize_html(value: str) -> str:
    """HTML de `value` reducido a la allowlist. `""` si no queda contenido."""
    if not value:
        return ""
    parser = _Sanitizer()
    parser.feed(value)
    parser.close()
    out = parser.result()
    # El editor vacío produce un único párrafo vacío: eso no es un cuerpo.
    return "" if out == "<p></p>" else out
