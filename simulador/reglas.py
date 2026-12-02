"""Implementación de referencia en pandas de las reglas KQL de kql/03_funciones_alertas.kql.

Sirve para probar (pytest) que las reglas detectan los patrones inyectados por el simulador
y medir falsos positivos sobre el tráfico normal, sin necesitar un Eventhouse.
Cada regla replica la misma lógica que su versión KQL (mismos umbrales).
"""
import numpy as np
import pandas as pd

UMBRALES = {
    "velocidad_n": 6, "velocidad_ventana": pd.Timedelta(minutes=10),
    "atipico_factor": 10.0, "atipico_min_pen": 500.0, "atipico_min_hist": 2,
    "viaje_kmh": 900.0, "viaje_km_min": 300.0,
    "testing_monto_max": 5.0, "testing_n": 5, "testing_ventana": pd.Timedelta(minutes=10),
    "dispositivo_monto_min": 1500.0,
}


def _haversine_km(lat1, lon1, lat2, lon2):
    r = 6371.0088
    p1, p2 = np.radians(lat1), np.radians(lat2)
    dp, dl = p2 - p1, np.radians(lon2 - lon1)
    a = np.sin(dp / 2) ** 2 + np.cos(p1) * np.cos(p2) * np.sin(dl / 2) ** 2
    return 2 * r * np.arcsin(np.sqrt(a))


def alertas(df: pd.DataFrame, u=UMBRALES) -> pd.DataFrame:
    d = df.copy()
    d["ts"] = pd.to_datetime(d["ts"], utc=True)
    d = d.sort_values(["id_cliente", "ts"]).reset_index(drop=True)
    g = d.groupby("id_cliente", sort=False)
    out = []

    # R1 VELOCIDAD: la transacción actual y las 5 anteriores del cliente caben en 10 minutos
    k = u["velocidad_n"] - 1
    ts_k = g["ts"].shift(k)
    m = ts_k.notna() & ((d["ts"] - ts_k) <= u["velocidad_ventana"])
    out.append(d[m].assign(regla="VELOCIDAD", severidad="MEDIA"))

    # R2 MONTO_ATIPICO: monto >= 10x el promedio de las transacciones ANTERIORES del cliente
    n_prev = g.cumcount()
    suma_prev = g["monto_pen"].cumsum() - d["monto_pen"]
    prom_prev = suma_prev / n_prev.replace(0, np.nan)
    m = (n_prev >= u["atipico_min_hist"]) & (d["monto_pen"] >= u["atipico_factor"] * prom_prev) \
        & (d["monto_pen"] >= u["atipico_min_pen"])
    out.append(d[m].assign(regla="MONTO_ATIPICO", severidad="ALTA"))

    # R3 VIAJE_IMPOSIBLE: velocidad implícita entre dos transacciones seguidas > 900 km/h
    km = _haversine_km(g["lat"].shift(1), g["lon"].shift(1), d["lat"], d["lon"])
    horas = (d["ts"] - g["ts"].shift(1)).dt.total_seconds() / 3600
    m = (horas > 0) & (km > u["viaje_km_min"]) & ((km / horas) > u["viaje_kmh"])
    out.append(d[m].assign(regla="VIAJE_IMPOSIBLE", severidad="ALTA"))

    # R4 CARD_TESTING: 5 montos <= S/ 5 de la misma tarjeta en 10 minutos
    t = d[d["monto_pen"] <= u["testing_monto_max"]].sort_values(["id_tarjeta", "ts"])
    ts_k = t.groupby("id_tarjeta")["ts"].shift(u["testing_n"] - 1)
    m = ts_k.notna() & ((t["ts"] - ts_k) <= u["testing_ventana"])
    out.append(t[m].assign(regla="CARD_TESTING", severidad="ALTA"))

    # R5 DISPOSITIVO_NUEVO: dispositivo nunca visto + monto alto
    m = d["es_dispositivo_nuevo"].astype(bool) & (d["monto_pen"] >= u["dispositivo_monto_min"])
    out.append(d[m].assign(regla="DISPOSITIVO_NUEVO", severidad="MEDIA"))

    return pd.concat(out, ignore_index=True)
