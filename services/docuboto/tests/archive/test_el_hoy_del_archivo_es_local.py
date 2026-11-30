# OrpycaMCP — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
# Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
# Contacto: aurigadl@gmail.com
#
# Software libre: este archivo se distribuye bajo la Licencia Pública General
# Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
# conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
# SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.

"""El «hoy» del archivo es el de Colombia, no el del reloj del servidor.

Los contenedores y las sesiones de PostgreSQL corren en UTC. Con `date.today()`
y `CURRENT_DATE`, desde las 19:00 de Bogotá el archivo ya vivía en el día
siguiente: un préstamo que vence hoy salía `vencido`, un plazo de publicidad
que termina hoy se daba por cumplido y los vencimientos TRD se adelantaban
cinco horas. Todo se decide ahora con `local_today()`, y al SQL llega como
parámetro.

El reloj se congela el 31 de diciembre a las 19:30 de Bogotá: en UTC ya es 1 de
enero del año siguiente, el peor caso.
"""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime
from unittest.mock import AsyncMock
from zoneinfo import ZoneInfo

import pytest
from pydantic import ValidationError

from archive.repositories.archive_repository import ArchiveRepository
from archive.repositories.fisico_repository import FisicoRepository
from archive.schemas.archive import DisposicionDecisionCreate, LotePublicar
from archive.schemas.fisico import PrestamoCreate
from archive.services.fisico_service import FisicoService
from docuboto.core import local_time

#: 31 de diciembre de 2026, 19:30 en Bogotá. En UTC ya es 1 de enero de 2027.
_CIERRE_DE_ANO = datetime(2026, 12, 31, 19, 30, tzinfo=ZoneInfo("America/Bogota"))
_HOY = date(2026, 12, 31)
_MANANA = date(2027, 1, 1)


@pytest.fixture(autouse=True)
def _reloj_congelado(monkeypatch: pytest.MonkeyPatch) -> None:
    class _Reloj(datetime):
        @classmethod
        def now(cls, tz=None):  # type: ignore[override]
            return _CIERRE_DE_ANO.astimezone(tz) if tz else _CIERRE_DE_ANO

    monkeypatch.setattr(local_time, "datetime", _Reloj)


def _conn() -> AsyncMock:
    conn = AsyncMock()
    conn.fetchval.return_value = 0
    conn.fetch.return_value = []
    return conn


def test_el_caso_reproduce_el_defecto_y_hoy_es_el_31() -> None:
    assert _CIERRE_DE_ANO.astimezone(UTC).date() == _MANANA, "el caso no reproduce el defecto"
    assert local_time.local_today() == _HOY


# -- préstamos ----------------------------------------------------------------


def _prestamo(vence: date) -> dict:
    return {
        "id": uuid.uuid4(),
        "unidad_id": uuid.uuid4(),
        "unidad_codigo": "UC-1",
        "unidad_signatura": None,
        "prestatario_tipo": "interno",
        "prestatario_user_id": uuid.uuid4(),
        "prestatario_nombre": None,
        "tercero_documento_tipo": None,
        "tercero_documento_numero": None,
        "tercero_entidad": None,
        "tercero_cargo": None,
        "tercero_correo": None,
        "tercero_telefono": None,
        "prestado_por": uuid.uuid4(),
        "devuelto_recibido_por": None,
        "observaciones": None,
        "fecha_prestamo": _CIERRE_DE_ANO,
        "fecha_devolucion_esperada": vence,
        "fecha_devolucion_real": None,
        "estado": "prestado",
    }


def test_un_prestamo_que_vence_hoy_no_esta_vencido() -> None:
    servicio = FisicoService(_conn(), "demo")
    assert servicio._prestamo_response(_prestamo(_HOY)).vencido is False
    assert servicio._prestamo_response(_prestamo(date(2026, 12, 30))).vencido is True


@pytest.mark.asyncio
async def test_el_filtro_vencido_compara_contra_el_hoy_local() -> None:
    conn = _conn()
    await FisicoRepository(conn, "demo").list_prestamos(estado="vencido", unidad_id=None)
    sql, *params = conn.fetchval.await_args.args
    assert "CURRENT_DATE" not in sql
    assert "fecha_devolucion_esperada < $1::date" in sql
    assert params == [_HOY]


def test_la_devolucion_puede_ser_hoy_aunque_en_utc_ya_sea_manana() -> None:
    prestatario = {"tipo": "interno", "user_id": str(uuid.uuid4())}
    PrestamoCreate(prestatario=prestatario, fecha_devolucion_esperada=_HOY)


# -- TRD: disposición y publicidad ------------------------------------------


@pytest.mark.asyncio
async def test_la_cola_de_vencidos_trd_usa_el_hoy_local() -> None:
    conn = _conn()
    await ArchiveRepository(conn, "demo").list_expedientes_disposicion_vencida(
        offset=0, limit=10, max_clearance=5, fase="central"
    )
    sql, *params = conn.fetchval.await_args.args
    assert "CURRENT_DATE" not in sql
    assert params[1] == _HOY


@pytest.mark.asyncio
async def test_el_recuento_de_vencimientos_usa_el_hoy_local() -> None:
    conn = _conn()
    await ArchiveRepository(conn, "demo").contar_vencimientos_sin_decidir(
        max_clearance=5, dias=0
    )
    sql, *params = conn.fetchval.await_args.args
    assert "CURRENT_DATE" not in sql
    assert params[-1] == _HOY


def test_aplazar_hasta_manana_vale_aunque_en_utc_ya_sea_manana() -> None:
    DisposicionDecisionCreate(
        fase="central",
        decision="aplazada",
        motivo="Pendiente de concepto del comité",
        revisar_de_nuevo_el=_MANANA,
    )


def test_publicar_con_plazo_hasta_hoy_se_rechaza() -> None:
    with pytest.raises(ValidationError):
        LotePublicar(publicado_hasta=_HOY)
    LotePublicar(publicado_hasta=_MANANA)
