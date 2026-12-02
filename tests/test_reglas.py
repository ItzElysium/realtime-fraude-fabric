import pathlib
import sys
from datetime import datetime, timezone

import pandas as pd
import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "simulador"))
from reglas import alertas  # noqa: E402
from simulador import Simulador  # noqa: E402

PATRONES = ["VELOCIDAD", "MONTO_ATIPICO", "VIAJE_IMPOSIBLE", "CARD_TESTING", "DISPOSITIVO_NUEVO"]


@pytest.fixture(scope="module")
def datos():
    sim = Simulador(n_clientes=30000, semilla=7)
    ev = sim.lote(datetime(2026, 12, 1, 12, tzinfo=timezone.utc), segundos=3600, tps=8, tasa_ataque=0.01)
    df = pd.DataFrame(ev)
    return df, alertas(df)


def test_hay_todos_los_patrones(datos):
    df, _ = datos
    assert set(PATRONES) <= set(df.patron_simulado)


@pytest.mark.parametrize("patron", PATRONES)
def test_cada_patron_es_detectado_por_su_regla(datos, patron):
    df, al = datos
    # un ataque se considera detectado si al menos una de sus transacciones dispara la regla homónima
    inyectados = df[df.patron_simulado == patron]
    clientes = set(inyectados.id_cliente)
    detectados = set(al[(al.regla == patron) & (al.patron_simulado == patron)].id_cliente)
    recall = len(detectados & clientes) / len(clientes)
    assert recall >= 0.95, f"{patron}: recall {recall:.2%}"


def test_pocos_falsos_positivos_en_trafico_normal(datos):
    df, al = datos
    normales = df[df.patron_simulado == "NORMAL"]
    fp = al[al.patron_simulado == "NORMAL"].id_transaccion.nunique()
    tasa = fp / len(normales)
    assert tasa < 0.002, f"falsos positivos {tasa:.3%}"
