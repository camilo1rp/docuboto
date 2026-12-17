# OrpycaMCP — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
# Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
# Contacto: aurigadl@gmail.com
#
# Software libre: este archivo se distribuye bajo la Licencia Pública General
# Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
# conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
# SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.

"""El adaptador IMAP contra un servidor IMAP REAL (Dovecot).

Un doble de pruebas solo devuelve la forma que uno supone. Los tres defectos que
fija esta batería los destapó un Dovecot al primer intento:

1. Mover sin MOVE hacía un EXPUNGE a secas y **borraba los correos que otra
   persona había marcado `\\Deleted`** en la misma carpeta. Y MOVE no se usaba
   nunca, aunque el servidor lo anunciara.
2. LIST devolvía `'." Radicados'` con servidores que no citan los nombres.
3. `Radicación` no se podía abrir: faltaba el UTF-7 modificado.

Los nombres de carpeta que se crean «por fuera» van ya en UTF-7 modificado y
escritos a mano: el oráculo no puede ser el mismo codificador que se prueba.

CÓMO SE USA
-----------
Doble gate, como la batería del sellado: `RUN_INTEGRATION=1` (el del tier) **y**
`RUN_IMAP_REAL=1`. Exige el Dovecot de `tests/document/imap_real/` en pie, en
`IMAP_PRUEBAS_HOST:IMAP_PRUEBAS_PUERTO` (por omisión `localhost:1143`). En CI lo
corre el job `document-imap-real`; en local, `./scripts/ci-local.sh imap` (construye
la imagen, la levanta y la borra al terminar). `test-integration` la excluye.

Cada prueba usa un buzón propio (el Dovecot de pruebas acepta cualquier usuario
con la misma contraseña), así que no se pisan entre sí ni hace falta limpiar.
"""

from __future__ import annotations

import imaplib
import os
import re
import time
import uuid
from datetime import UTC, datetime

import pytest

from document.clients.imap_adaptador import Conexion, ErrorDeCorreo, ImapAdaptador

pytestmark = pytest.mark.asyncio

HOST = os.environ.get("IMAP_PRUEBAS_HOST", "localhost")
PUERTO = int(os.environ.get("IMAP_PRUEBAS_PUERTO", "1143"))
CLAVE = "pruebas-imap"  # tests/document/imap_real/dovecot.conf
TOKEN = "tok-imap-pruebas"  # tests/document/imap_real/introspeccion.cgi
USUARIO_OAUTH = "oauth@pruebas.test"

# Esta batería crea carpetas y borra correos: solo contra un servidor desechable.
_HOSTS_PERMITIDOS = frozenset({"imap", "localhost", "127.0.0.1"})


@pytest.fixture(scope="module")
def gate() -> None:
    if os.environ.get("RUN_IMAP_REAL") != "1":
        if os.environ.get("RUN_INTEGRATION") == "1" and os.environ.get("CI"):
            # En CI no puede saltarse en silencio: la corre `document-imap-real`, y
            # `test-integration` la excluye con `--ignore`.
            pytest.fail("CI con RUN_INTEGRATION=1 pero sin RUN_IMAP_REAL=1 (job `document-imap-real`)")
        pytest.skip("exige RUN_IMAP_REAL=1 y el Dovecot de tests/document/imap_real (ver el docstring)")
    if HOST not in _HOSTS_PERMITIDOS:
        raise RuntimeError(
            f"IMAP_PRUEBAS_HOST={HOST!r} fuera de {sorted(_HOSTS_PERMITIDOS)}: esta batería "
            "crea carpetas y borra correos, solo contra el servidor de pruebas."
        )


@pytest.fixture
def usuario(gate) -> str:
    return f"u{uuid.uuid4().hex[:12]}@pruebas.test"


def _conexion(usuario: str, *, auth_tipo: str = "password", secreto: str = CLAVE) -> Conexion:
    return Conexion(
        host=HOST, puerto=PUERTO, usa_ssl=False, direccion=usuario, auth_tipo=auth_tipo, secreto=secreto
    )


def _crudo(usuario: str) -> imaplib.IMAP4:
    """Otra persona con el mismo buzón abierto en su gestor de correo."""
    c = imaplib.IMAP4(HOST, PUERTO, timeout=10)
    c.login(usuario, CLAVE)
    return c


def _mensaje(n: int) -> bytes:
    return (
        f"From: ciudadano{n}@ejemplo.test\r\nTo: ventanilla@entidad.test\r\n"
        f"Subject: Derecho de peticion {n}\r\nMessage-ID: <m{n}-{uuid.uuid4().hex}@ejemplo.test>\r\n"
        f"\r\nCuerpo {n}\r\n"
    ).encode()


def _sembrar(c: imaplib.IMAP4, carpeta_utf7: str, n: int, *, cuando: float | None = None) -> list[int]:
    """Agrega `n` correos a `carpeta_utf7` (ya citada) y devuelve sus UID."""
    for i in range(n):
        fecha = imaplib.Time2Internaldate(cuando if cuando is not None else time.time())
        estado, _ = c.append(carpeta_utf7, None, fecha, _mensaje(i))
        assert estado == "OK"
    c.select(carpeta_utf7, readonly=True)
    return _uids(c)


def _uids(c: imaplib.IMAP4, criterio: str = "ALL") -> list[int]:
    estado, datos = c.uid("SEARCH", criterio)
    assert estado == "OK"
    return [int(x) for x in (datos[0] or b"").split()]


def _en(c: imaplib.IMAP4, carpeta_utf7: str, criterio: str = "ALL") -> list[int]:
    estado, _ = c.select(carpeta_utf7, readonly=True)
    assert estado == "OK", carpeta_utf7
    return _uids(c, criterio)


_ORDEN = re.compile(rb"^[A-Z]{4}\d+ (.*?)\r\n$", re.DOTALL)


@pytest.fixture
def ordenes(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Las órdenes IMAP que manda el adaptador, sin etiqueta: `UID MOVE 3 "Radicados"`."""
    enviadas: list[str] = []
    original = imaplib.IMAP4.send

    def send(self: imaplib.IMAP4, data: bytes) -> None:
        m = _ORDEN.match(bytes(data))
        if m:
            enviadas.append(m.group(1).decode("ascii", errors="replace"))
        original(self, data)

    monkeypatch.setattr(imaplib.IMAP4, "send", send)
    return enviadas


def _sin(monkeypatch: pytest.MonkeyPatch, *quitar: str) -> None:
    """Como un servidor que no anuncia esas capacidades."""
    if not quitar:
        return
    original = ImapAdaptador._capacidades
    monkeypatch.setattr(
        ImapAdaptador, "_capacidades", staticmethod(lambda conn: original(conn) - set(quitar))
    )


# ── 1. Mover no borra lo que marcó otra persona ──────────────────────────────


@pytest.mark.parametrize(
    ("camino", "quitar"),
    [("MOVE", ()), ("COPY + UID EXPUNGE", ("MOVE",)), ("COPY sin purgar", ("MOVE", "UIDPLUS"))],
)
async def test_mover_no_borra_otro_correo_ya_marcado_deleted(
    usuario, ordenes, monkeypatch, camino, quitar
) -> None:
    otro = _crudo(usuario)
    try:
        ajeno, nuestro = _sembrar(otro, "INBOX", 2)
        # Alguien lo marcó para borrar desde su gestor y todavía no ha purgado.
        otro.select("INBOX")
        assert otro.uid("STORE", str(ajeno), "+FLAGS", "(\\Deleted)")[0] == "OK"

        _sin(monkeypatch, *quitar)
        ad = ImapAdaptador(_conexion(usuario))
        uidvalidity, _ = await ad.listar_uids("INBOX")
        await ad.mover("INBOX", nuestro, "Radicados", uidvalidity_esperado=uidvalidity)

        assert "EXPUNGE" not in ordenes, f"{camino}: un EXPUNGE a secas borra lo ajeno"
        restantes = _en(otro, "INBOX")
        assert ajeno in restantes, f"{camino}: se borró el correo que otra persona marcó"
        assert _en(otro, '"Radicados"') == [1]
        if camino == "COPY sin purgar":
            # Sin UIDPLUS no se purga: el original queda marcado en la carpeta de trabajo.
            assert nuestro in restantes
            assert nuestro in _en(otro, "INBOX", "DELETED")
        else:
            assert nuestro not in restantes
    finally:
        otro.logout()


async def test_move_se_usa_cuando_el_servidor_lo_anuncia(usuario, ordenes) -> None:
    """Dovecot anuncia MOVE solo tras el login; antes no se usaba nunca."""
    otro = _crudo(usuario)
    try:
        (uid,) = _sembrar(otro, "INBOX", 1)
        assert "MOVE" in otro.capability()[1][-1].decode().upper().split()
        ad = ImapAdaptador(_conexion(usuario))
        uidvalidity, _ = await ad.listar_uids("INBOX")
        await ad.mover("INBOX", uid, "Radicados", uidvalidity_esperado=uidvalidity)
        assert f'UID MOVE {uid} "Radicados"' in ordenes
        assert not [o for o in ordenes if o.startswith(("UID COPY", "UID STORE", "UID EXPUNGE"))]
        assert _en(otro, "INBOX") == []
    finally:
        otro.logout()


# ── 2 y 3. Nombres con tilde, comillas y «&» ─────────────────────────────────


async def test_tilde_y_comillas_se_listan_abren_y_mueven(usuario) -> None:
    otro = _crudo(usuario)
    try:
        # Creadas por fuera, en UTF-7 modificado escrito a mano (RFC 3501 §5.1.3).
        assert otro.create('"Radicaci&APM-n"')[0] == "OK"
        assert otro.create('"Con \\"comillas\\""')[0] == "OK"
        uids = _sembrar(otro, '"Radicaci&APM-n"', 2)

        ad = ImapAdaptador(_conexion(usuario))
        carpetas = await ad.listar_carpetas()
        assert {"INBOX", "Radicación", 'Con "comillas"'} <= set(carpetas), carpetas

        uidvalidity, listados = await ad.listar_uids("Radicación")
        assert listados == uids
        crudo, _ = await ad.traer("Radicación", uids[0], uidvalidity_esperado=uidvalidity)
        assert b"Derecho de peticion 0" in crudo

        await ad.mover("Radicación", uids[0], 'Con "comillas"', uidvalidity_esperado=uidvalidity)
        assert _en(otro, '"Con \\"comillas\\""') == [1]

        # Un destino nuevo con «&» y eñe lo crea el adaptador; el servidor debe
        # guardarlo con su nombre en UTF-7 modificado.
        await ad.mover("Radicación", uids[1], "Peticiones & quejas ñ", uidvalidity_esperado=uidvalidity)
        assert _en(otro, '"Peticiones &- quejas &APE-"') == [1]
        assert _en(otro, '"Radicaci&APM-n"') == []

        uidvalidity2, _ = await ad.listar_uids('Con "comillas"')
        assert uidvalidity2 > 0
        assert "Peticiones & quejas ñ" in await ad.listar_carpetas()
    finally:
        otro.logout()


async def test_una_carpeta_que_no_existe_es_error_de_correo(usuario) -> None:
    ad = ImapAdaptador(_conexion(usuario))
    with pytest.raises(ErrorDeCorreo) as exc:
        await ad.listar_uids("Señalización inexistente")
    assert exc.value.codigo == "carpeta_no_encontrada"


async def test_un_nombre_irrepresentable_es_carpeta_invalida(usuario) -> None:
    ad = ImapAdaptador(_conexion(usuario))
    with pytest.raises(ErrorDeCorreo) as exc:
        await ad.listar_uids("roto\udcff")
    assert exc.value.codigo == "carpeta_invalida"


# ── Lo que ya garantizaba el adaptador, ahora contra el servidor ─────────────


async def test_traer_da_los_bytes_y_el_internaldate_sin_marcar_leido(usuario) -> None:
    otro = _crudo(usuario)
    try:
        recibido = datetime(2026, 3, 2, 13, 0, tzinfo=UTC)
        (uid,) = _sembrar(otro, "INBOX", 1, cuando=recibido.timestamp())
        ad = ImapAdaptador(_conexion(usuario))
        uidvalidity, _ = await ad.listar_uids("INBOX")
        crudo, fecha = await ad.traer("INBOX", uid, uidvalidity_esperado=uidvalidity)
        assert crudo.startswith(b"From: ciudadano0@ejemplo.test\r\n")
        assert fecha == recibido
        assert _en(otro, "INBOX", "UNSEEN") == [uid]

        with pytest.raises(ErrorDeCorreo) as exc:
            await ad.traer("INBOX", uid, uidvalidity_esperado=uidvalidity + 1)
        assert exc.value.codigo == "uidvalidity_cambiado"
    finally:
        otro.logout()


async def test_xoauth2_y_contrasena(usuario) -> None:
    assert await ImapAdaptador(_conexion(usuario)).probar() == usuario
    oauth = _conexion(USUARIO_OAUTH, auth_tipo="oauth2", secreto=TOKEN)
    assert await ImapAdaptador(oauth).probar() == USUARIO_OAUTH
    for malo in (_conexion(USUARIO_OAUTH, auth_tipo="oauth2", secreto="otro"), _conexion(usuario, secreto="x")):
        with pytest.raises(ErrorDeCorreo) as exc:
            await ImapAdaptador(malo).probar()
        assert exc.value.codigo == "credenciales_rechazadas"
