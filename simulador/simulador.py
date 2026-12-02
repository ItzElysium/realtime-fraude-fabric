"""Simulador de transacciones con patrones de fraude inyectados.

Envía eventos JSON a un Eventstream de Microsoft Fabric (endpoint personalizado,
compatible con Event Hubs) o los escribe en un archivo JSONL para probar en local.

    # enviar a Fabric (cadena de conexión del "Custom endpoint" del Eventstream)
    export EVENTSTREAM_CONNECTION_STRING="Endpoint=sb://...;EntityPath=..."
    python simulador.py --tps 20 --minutos 30

    # local
    python simulador.py --archivo eventos.jsonl --minutos 60 --acelerado

Patrones inyectados (columna patron_simulado, solo para medir la detección):
    NORMAL, VELOCIDAD, MONTO_ATIPICO, VIAJE_IMPOSIBLE, CARD_TESTING, DISPOSITIVO_NUEVO
"""
from __future__ import annotations

import argparse
import json
import os
import random
import time
import uuid
from datetime import datetime, timedelta, timezone

CIUDADES = {  # (lat, lon)
    "LIMA": (-12.0464, -77.0428), "AREQUIPA": (-16.4090, -71.5375), "TRUJILLO": (-8.1116, -79.0288),
    "CUSCO": (-13.5320, -71.9675), "PIURA": (-5.1945, -80.6328), "IQUITOS": (-3.7437, -73.2516),
    "MIAMI": (25.7617, -80.1918), "MADRID": (40.4168, -3.7038),
}
CANALES = ["APP_MOVIL", "WEB", "POS", "ATM", "AGENTE"]
MCC = ["5411", "5812", "5541", "4121", "5999", "4814", "5732", "6011"]


class Simulador:
    def __init__(self, n_clientes=50000, semilla=42):
        self.r = random.Random(semilla)
        self.clientes = []
        for i in range(n_clientes):
            ciudad = self.r.choices(list(CIUDADES)[:6], weights=[60, 10, 8, 8, 8, 6])[0]
            self.clientes.append({
                "id_cliente": f"C{i:06d}", "id_tarjeta": f"T{i:06d}", "ciudad": ciudad,
                "ticket": round(self.r.lognormvariate(4.0, 0.6), 2),          # ~S/ 55 de ticket típico
                "device": uuid.UUID(int=self.r.getrandbits(128)).hex[:16],
            })

    def _evento(self, c, ts, monto=None, ciudad=None, device=None, nuevo=False, patron="NORMAL",
                comercio=None, canal=None):
        lat, lon = CIUDADES[ciudad or c["ciudad"]]
        return {
            "id_transaccion": uuid.UUID(int=self.r.getrandbits(128)).hex,
            "ts": ts.isoformat(timespec="milliseconds").replace("+00:00", "Z"),
            "id_cliente": c["id_cliente"], "id_tarjeta": c["id_tarjeta"],
            "monto_pen": round(monto if monto is not None else max(1.0, self.r.gauss(c["ticket"], c["ticket"] * 0.35)), 2),
            "canal": canal or self.r.choices(CANALES, weights=[45, 15, 25, 10, 5])[0],
            "mcc": self.r.choice(MCC),
            "id_comercio": comercio or f"M{self.r.randint(1, 800):04d}",
            "pais": "PER" if (ciudad or c["ciudad"]) not in ("MIAMI", "MADRID") else "EXT",
            "lat": round(lat + self.r.uniform(-0.03, 0.03), 5), "lon": round(lon + self.r.uniform(-0.03, 0.03), 5),
            "device_id": device or c["device"], "es_dispositivo_nuevo": nuevo,
            "patron_simulado": patron,
        }

    def normal(self, ts):
        return [self._evento(self.r.choice(self.clientes), ts)]

    def ataque(self, ts):
        """Devuelve una ráfaga de eventos de un patrón de fraude (timestamps desde ts)."""
        c = self.r.choice(self.clientes)
        p = self.r.choice(["VELOCIDAD", "MONTO_ATIPICO", "VIAJE_IMPOSIBLE", "CARD_TESTING", "DISPOSITIVO_NUEVO"])
        if p == "VELOCIDAD":          # 6-9 compras en < 8 minutos
            return [self._evento(c, ts + timedelta(seconds=40 * k + self.r.randint(0, 20)), patron=p)
                    for k in range(self.r.randint(6, 9))]
        if p == "MONTO_ATIPICO":      # 2 normales para fijar perfil + 1 de 18x a 30x el ticket
            ev = [self._evento(c, ts - timedelta(minutes=30 + 5 * k)) for k in range(2)]
            return ev + [self._evento(c, ts, monto=max(800.0, c["ticket"] * self.r.uniform(18, 30)), patron=p)]
        if p == "VIAJE_IMPOSIBLE":    # Lima y 20-40 min después en Miami o Madrid
            destino = self.r.choice(["MIAMI", "MADRID"])
            return [self._evento(c, ts, ciudad="LIMA"),
                    self._evento(c, ts + timedelta(minutes=self.r.randint(20, 40)), ciudad=destino, patron=p, canal="WEB")]
        if p == "CARD_TESTING":       # 7-10 montos de S/ 1-5 en 6 minutos, comercios distintos
            return [self._evento(c, ts + timedelta(seconds=35 * k), monto=self.r.uniform(1, 5), patron=p,
                                 canal="WEB", comercio=f"M{9000 + k:04d}") for k in range(self.r.randint(7, 10))]
        # DISPOSITIVO_NUEVO: dispositivo nunca visto + monto alto
        return [self._evento(c, ts, monto=self.r.uniform(1800, 4500), device=uuid.uuid4().hex[:16],
                             nuevo=True, patron=p, canal="APP_MOVIL")]

    def lote(self, inicio: datetime, segundos: int, tps: float, tasa_ataque=0.004):
        eventos = []
        for s in range(segundos):
            ts = inicio + timedelta(seconds=s)
            for _ in range(int(tps) + (1 if self.r.random() < tps % 1 else 0)):
                eventos += self.ataque(ts) if self.r.random() < tasa_ataque else self.normal(ts)
        return sorted(eventos, key=lambda e: e["ts"])


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--tps", type=float, default=10, help="transacciones por segundo")
    ap.add_argument("--minutos", type=int, default=10)
    ap.add_argument("--archivo", help="escribir JSONL en lugar de enviar a Fabric")
    ap.add_argument("--acelerado", action="store_true", help="no esperar en tiempo real (solo con --archivo)")
    ap.add_argument("--semilla", type=int, default=42)
    a = ap.parse_args()

    sim = Simulador(semilla=a.semilla)
    if a.archivo:
        inicio = datetime.now(timezone.utc) - (timedelta(minutes=a.minutos) if a.acelerado else timedelta())
        ev = sim.lote(inicio, a.minutos * 60, a.tps)
        with open(a.archivo, "w", encoding="utf-8") as f:
            for e in ev:
                f.write(json.dumps(e, ensure_ascii=False) + "\n")
        print(f"{len(ev):,} eventos escritos en {a.archivo}")
        return

    from azure.eventhub import EventData, EventHubProducerClient   # pip install azure-eventhub
    conn = os.environ["EVENTSTREAM_CONNECTION_STRING"]
    prod = EventHubProducerClient.from_connection_string(conn)
    fin = time.time() + a.minutos * 60
    enviados = 0
    with prod:
        while time.time() < fin:
            t0 = time.time()
            ev = sim.lote(datetime.now(timezone.utc), 1, a.tps)
            lote = prod.create_batch()
            for e in ev:
                lote.add(EventData(json.dumps(e, ensure_ascii=False)))
            prod.send_batch(lote)
            enviados += len(ev)
            if enviados % 500 < len(ev):
                print(f"{datetime.now():%H:%M:%S}  enviados={enviados:,}")
            time.sleep(max(0.0, 1 - (time.time() - t0)))
    print(f"Fin: {enviados:,} eventos enviados")


if __name__ == "__main__":
    main()
