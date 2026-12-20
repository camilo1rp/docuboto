# OrpycaMCP — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
# Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
# Contacto: aurigadl@gmail.com
#
# Software libre: este archivo se distribuye bajo la Licencia Pública General
# Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
# conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
# SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.

"""El protocolo del adaptador IMAP: nombres de carpeta, LIST y mover.

Tres defectos que solo destapó un servidor de verdad (Dovecot), y que aquí quedan
fijados sin red. La batería contra el servidor real es
`tests/document/integration/test_imap_real_integration.py`.

1. **Mover borraba correos ajenos.** El respaldo sin MOVE hacía un EXPUNGE a secas,
   que borra todo lo marcado `\\Deleted` en la carpeta, no solo lo nuestro. Y MOVE
   no se usaba nunca: se buscaba `b"MOVE"` en capacidades que imaplib guarda como
   `str`, y además leídas antes del login.
2. **LIST solo entendía servidores que citan todos los nombres.** Con Dovecot salía
   `'." Radicados'`.
3. **Un nombre no ASCII no se podía abrir.** `Radicación` reventaba con un
   `UnicodeEncodeError` crudo: faltaba el UTF-7 modificado (RFC 3501 §5.1.3).
"""

from __future__ import annotations

import pytest

from document.clients import imap_adaptador as A
from document.clients.imap_adaptador import Conexion, ErrorDeCorreo, ImapAdaptador

# ── UTF-7 modificado (RFC 3501 §5.1.3) ───────────────────────────────────────


@pytest.mark.parametrize(
    ("legible", "codificado"),
    [
        # El ejemplo de la propia RFC.
        ("~peter/mail/台北/日本語", "~peter/mail/&U,BTFw-/&ZeVnLIqe-"),
        ("Radicación", "Radicaci&APM-n"),
        ("Peticiones & quejas", "Peticiones &- quejas"),
        ('Con "comillas"', 'Con "comillas"'),
        ("INBOX", "INBOX"),
        ("ñ&ñ", "&APE-&-&APE-"),
        ("", ""),
    ],
)
def test_utf7_modificado_va_y_vuelve(legible: str, codificado: str) -> None:
    assert A.codificar_utf7(legible) == codificado
    assert A.decodificar_utf7(codificado) == legible


def test_lo_codificado_es_ascii() -> None:
    """imaplib solo manda ASCII: lo que sale de aquí no puede romperlo."""
    A.codificar_utf7("Correspondencia recibida — Señalización 📨").encode("ascii")


def test_un_nombre_irrepresentable_es_carpeta_invalida_no_unicode_error() -> None:
    with pytest.raises(ErrorDeCorreo) as exc:
        A.codificar_utf7("roto\udcff")
    assert exc.value.codigo == "carpeta_invalida"


def test_un_tramo_mal_formado_es_carpeta_invalida() -> None:
    with pytest.raises(ErrorDeCorreo) as exc:
        A.decodificar_utf7("Radicaci&A*M-n")
    assert exc.value.codigo == "carpeta_invalida"


def test_citar_codifica_y_escapa() -> None:
    assert A._citar("Radicación") == '"Radicaci&APM-n"'
    assert A._citar('Con "comillas"') == '"Con \\"comillas\\""'
    assert A._citar("a\\b") == '"a\\\\b"'


@pytest.mark.parametrize("nombre", ["INBOX\r\nA1 DELETE INBOX", "x\ny", "x\rý"])
def test_citar_rechaza_saltos_de_linea(nombre: str) -> None:
    with pytest.raises(ErrorDeCorreo) as exc:
        A._citar(nombre)
    assert exc.value.codigo == "carpeta_invalida"


# ── LIST ─────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("linea", "nombre"),
    [
        # Dovecot: átomo sin citar.
        (b'(\\HasNoChildren) "." Radicados', "Radicados"),
        (b'(\\HasNoChildren) "." INBOX', "INBOX"),
        # Gmail: todo citado.
        (b'(\\HasNoChildren) "/" "INBOX/Radicar"', "INBOX/Radicar"),
        (b'(\\HasChildren \\Noselect) "/" "[Gmail]"', "[Gmail]"),
        # Comillas y barras escapadas dentro de la cita.
        (b'(\\HasNoChildren) "." "Con \\"comillas\\""', 'Con "comillas"'),
        (b'(\\HasNoChildren) "/" "a\\\\b"', "a\\b"),
        # UTF-7 modificado, citado o no.
        (b'(\\HasNoChildren) "." Radicaci&APM-n', "Radicación"),
        (b'(\\HasNoChildren) "/" "Peticiones &- quejas"', "Peticiones & quejas"),
        # Sin jerarquía: delimitador NIL.
        (b"(\\Noinferiors) NIL INBOX", "INBOX"),
        # Literal: imaplib entrega `(cabecera, nombre)`.
        ((b'(\\HasNoChildren) "/" {6}', b'a"b\\c!'), 'a"b\\c!'),
    ],
)
def test_nombre_de_list(linea: bytes | tuple[bytes, bytes], nombre: str) -> None:
    assert A.nombre_de_list(linea) == nombre


@pytest.mark.parametrize("linea", [b"", b")", b"basura", b'(\\X) "/" "sin cerrar', None])
def test_lo_que_no_es_una_linea_de_list_se_ignora(linea) -> None:
    assert A.nombre_de_list(linea) is None


# ── Un servidor de mentira, solo para ver qué se le manda ────────────────────


class _Conn:
    """Registra las órdenes; responde lo justo para que el adaptador siga."""

    def __init__(self, capacidades_tras_login: str, capacidades_al_conectar=("IMAP4REV1",)) -> None:
        self.capabilities = tuple(capacidades_al_conectar)
        self._tras_login = capacidades_tras_login
        self.ordenes: list[tuple] = []
        self.lista: list = []

    def capability(self):
        self.ordenes.append(("CAPABILITY",))
        return "OK", [self._tras_login.encode()]

    def select(self, carpeta, readonly=False):
        self.ordenes.append(("EXAMINE" if readonly else "SELECT", carpeta))
        return "OK", [b"3"]

    def response(self, codigo):
        return codigo, [b"42"]

    def create(self, carpeta):
        self.ordenes.append(("CREATE", carpeta))
        return "NO", [b"[ALREADYEXISTS] Mailbox already exists"]

    def uid(self, orden, *args):
        self.ordenes.append(("UID", orden, *args))
        return "OK", [None]

    def expunge(self):
        self.ordenes.append(("EXPUNGE",))
        return "OK", [None]

    def list(self):
        self.ordenes.append(("LIST",))
        return "OK", self.lista

    def logout(self):
        return "BYE", [b""]


def _adaptador(monkeypatch: pytest.MonkeyPatch, conn: _Conn) -> ImapAdaptador:
    ad = ImapAdaptador(
        Conexion(host="h", puerto=993, usa_ssl=True, direccion="a@b.co", auth_tipo="password", secreto="x")
    )
    monkeypatch.setattr(ad, "_abrir", lambda: conn)
    return ad


def _uid(conn: _Conn) -> list[tuple]:
    return [o for o in conn.ordenes if o[0] in ("UID", "EXPUNGE")]


async def test_mover_usa_move_si_se_anuncia_tras_el_login(monkeypatch) -> None:
    """Dovecot no anuncia MOVE antes de autenticarse: hay que preguntar después."""
    conn = _Conn("IMAP4rev1 UIDPLUS MOVE", capacidades_al_conectar=("IMAP4REV1", "AUTH=PLAIN"))
    await _adaptador(monkeypatch, conn).mover("Radicación", 7, "Radicados", uidvalidity_esperado=42)
    assert _uid(conn) == [("UID", "MOVE", "7", '"Radicados"')]
    assert ("SELECT", '"Radicaci&APM-n"') in conn.ordenes


async def test_mover_sin_move_con_uidplus_borra_solo_su_uid(monkeypatch) -> None:
    conn = _Conn("IMAP4rev1 UIDPLUS")
    await _adaptador(monkeypatch, conn).mover("INBOX", 7, "Radicación", uidvalidity_esperado=42)
    assert _uid(conn) == [
        ("UID", "COPY", "7", '"Radicaci&APM-n"'),
        ("UID", "STORE", "7", "+FLAGS", "(\\Deleted)"),
        ("UID", "EXPUNGE", "7"),
    ]
    assert ("EXPUNGE",) not in conn.ordenes


async def test_mover_sin_move_ni_uidplus_no_purga_nada(monkeypatch) -> None:
    """Sin UIDPLUS no hay forma de borrar solo el nuestro: se deja marcado."""
    conn = _Conn("IMAP4rev1")
    await _adaptador(monkeypatch, conn).mover("INBOX", 7, "Radicados", uidvalidity_esperado=42)
    assert _uid(conn) == [
        ("UID", "COPY", "7", '"Radicados"'),
        ("UID", "STORE", "7", "+FLAGS", "(\\Deleted)"),
    ]


def test_ningun_camino_de_mover_hace_un_expunge_a_secas() -> None:
    """Guardián: `conn.expunge()` borra lo marcado por otros. No debe volver."""
    import inspect

    assert ".expunge(" not in inspect.getsource(ImapAdaptador)


async def test_mover_crea_el_destino_codificado(monkeypatch) -> None:
    conn = _Conn("IMAP4rev1 MOVE")
    await _adaptador(monkeypatch, conn).mover("INBOX", 1, "Radicación", uidvalidity_esperado=42)
    assert ("CREATE", '"Radicaci&APM-n"') in conn.ordenes


async def test_abrir_una_carpeta_no_ascii_la_codifica(monkeypatch) -> None:
    conn = _Conn("IMAP4rev1")
    assert await _adaptador(monkeypatch, conn).listar_uids("Radicación") == (42, [])
    assert ("EXAMINE", '"Radicaci&APM-n"') in conn.ordenes


async def test_listar_carpetas_decodifica_y_salta_lo_ilegible(monkeypatch) -> None:
    conn = _Conn("IMAP4rev1")
    conn.lista = [
        b'(\\HasNoChildren) "." Radicados',
        b'(\\HasNoChildren) "." "Con \\"comillas\\""',
        b'(\\HasNoChildren) "." Radicaci&APM-n',
        b'(\\HasNoChildren) "." Mal&A*M-',  # UTF-7 roto: no se ofrece
        b"(\\HasNoChildren) NIL INBOX",
    ]
    assert await _adaptador(monkeypatch, conn).listar_carpetas() == [
        "Radicados",
        'Con "comillas"',
        "Radicación",
        "INBOX",
    ]
