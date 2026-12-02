# Detección de fraude en tiempo real — Microsoft Fabric Real-Time Intelligence

**Transacciones con tarjeta que llegan por streaming a un Eventstream, se guardan en un Eventhouse (KQL) y se evalúan con 5 reglas de fraude en segundos. Un dashboard en vivo prioriza a los clientes en riesgo y Activator alerta por Teams o correo cuando hay que bloquear.**

![Microsoft Fabric](https://img.shields.io/badge/Microsoft%20Fabric-Real--Time%20Intelligence-117865?logo=microsoftfabric&logoColor=white)
![KQL](https://img.shields.io/badge/KQL-Eventhouse-0078D4)
![Python](https://img.shields.io/badge/Python-simulador%20+%20pytest-3776AB?logo=python&logoColor=white)
![Event Hubs](https://img.shields.io/badge/Eventstream-Event%20Hubs%20protocol-0089D6?logo=microsoftazure&logoColor=white)

Complementa a [RiskStream](https://github.com/ItzElysium/riskstream-lakehouse-antifraude): ese proyecto analiza el fraude en lote (horas o días después); este lo detecta mientras ocurre.

---

## 1. Arquitectura

```
 simulador.py ──(protocolo Event Hubs)──▶ Eventstream es_transacciones
 (5 patrones de fraude inyectados)              │
                                                ▼
                                   Eventhouse eh_fraude · KQL DB kqldb_fraude
                                     ├─ tabla Transacciones (retención 30 d, caché 7 d)
                                     ├─ mv_perfil_cliente, mv_volumen_minuto (vistas materializadas)
                                     └─ funciones fn_regla_* → fn_alertas → fn_clientes_en_riesgo
                                                │
                     ┌──────────────────────────┼─────────────────────────────┐
                     ▼                          ▼                             ▼
          Real-Time Dashboard           Activator (Reflex)             OneLake (disponibilidad)
          "Fraude en vivo", 30 s        BLOQUEAR → Teams/correo        → Lakehouse / Power BI
```

## 2. Reglas de detección

| Regla | Lógica | Severidad |
|---|---|---|
| **VELOCIDAD** | La transacción actual y las 5 anteriores del cliente ocurren en 10 minutos o menos | Media |
| **MONTO_ATIPICO** | Monto ≥ S/ 500 y ≥ 10 veces el promedio de las transacciones **anteriores** del cliente (sin mirar al futuro) | Alta |
| **VIAJE_IMPOSIBLE** | Velocidad implícita entre dos transacciones seguidas > 900 km/h y distancia > 300 km (`geo_distance_2points`) | Alta |
| **CARD_TESTING** | 5 montos ≤ S/ 5 con la misma tarjeta en 10 minutos (prueba de tarjetas robadas) | Alta |
| **DISPOSITIVO_NUEVO** | Dispositivo nunca visto y monto ≥ S/ 1,500 | Media |

`fn_clientes_en_riesgo` agrupa por cliente y sugiere una acción: **BLOQUEAR** (dos o más reglas, alguna de severidad alta), **LLAMAR AL CLIENTE** (una regla alta) u **OTP ADICIONAL**.

### Cómo se probaron las reglas

Las reglas KQL tienen una implementación de referencia en pandas ([`simulador/reglas.py`](simulador/reglas.py)) con los mismos umbrales. Las pruebas en [`tests/`](tests) generan una hora de tráfico (unas 29,000 transacciones de 30,000 clientes) con ataques inyectados y verifican:

- **Recall ≥ 95 % por patrón:** cada patrón inyectado es detectado por su regla.
- **Falsos positivos < 0.2 %** sobre el tráfico normal. Con 3 semillas distintas se obtuvo alrededor de 0.1 %; casi todos son la transacción siguiente a un ataque (por ejemplo, el "regreso" después de un viaje imposible).

En Fabric, `fn_recall_por_patron()` mide lo mismo sobre los datos que llegan en vivo.

---

## 3. Implementación paso a paso en Fabric

1. **Workspace** `ws-fraude-rt` con capacidad Trial (o F2 o superior).
2. **Eventhouse:** *New item → Eventhouse* → `eh_fraude` (crea la base KQL `kqldb_fraude`).
3. **Tablas, vistas y funciones:** *New item → KQL Queryset* sobre `kqldb_fraude` → ejecutar [`kql/01_tablas.kql`](kql/01_tablas.kql) y luego [`kql/02_funciones_alertas.kql`](kql/02_funciones_alertas.kql).
4. **Eventstream:** *New item → Eventstream* → `es_transacciones`
   - Origen: **Custom endpoint** → copiar la *Connection string* (pestaña Event Hub, con `EntityPath`).
   - Destino: **Eventhouse** → `kqldb_fraude` → tabla existente `Transacciones` → formato JSON (mapeo `map_transacciones`).
5. **Enviar datos:**
   ```bash
   pip install -r requirements.txt
   export EVENTSTREAM_CONNECTION_STRING="Endpoint=sb://...;EntityPath=..."   # en PowerShell: $env:EVENTSTREAM_CONNECTION_STRING="..."
   python simulador/simulador.py --tps 15 --minutos 30
   ```
6. **Disponibilidad en OneLake:** en la base KQL, activar **OneLake availability** para que la tabla también se pueda leer desde un Lakehouse o desde Power BI sin copiar datos.
7. **Real-Time Dashboard:** *New item → Real-Time Dashboard* → `Fraude en vivo` → parámetro `_ventana` (timespan, 1h) → un mosaico por consulta de [`kql/03_dashboard.kql`](kql/03_dashboard.kql) → actualización automática cada 30 s.
8. **Activator:** en el mosaico "Clientes en riesgo" → **Set alert** → condición: aparece una fila con `accion == "BLOQUEAR"` → acción: mensaje de **Teams** o **correo** con `id_cliente`, `reglas` y `monto_en_riesgo`.
9. **Evidencias para el portafolio:** el Eventstream con eventos entrando, el dashboard en vivo, la tabla de recall por patrón y una alerta de Activator recibida.

### Costo y apagado
Una capacidad Trial alcanza. Al terminar, detén el simulador y, si usas una capacidad pagada, **pausa la capacidad** en Azure para no consumir.

---

## 4. Probar en local (sin Fabric)

```bash
pip install -r requirements-dev.txt
pytest -q tests                                                     # 7 pruebas: recall por patrón y falsos positivos
python simulador/simulador.py --archivo eventos.jsonl --minutos 60 --acelerado   # genera un JSONL para inspeccionar
```

## 5. Estructura

```
├── simulador/
│   ├── simulador.py        genera tráfico con 5 patrones de fraude y lo envía al Eventstream
│   └── reglas.py           implementación de referencia de las reglas (pandas)
├── kql/
│   ├── 01_tablas.kql       tabla, mapeo JSON, retención/caché y vistas materializadas
│   ├── 02_funciones_alertas.kql   5 reglas + alertas unificadas + clientes en riesgo + recall
│   └── 03_dashboard.kql    consultas de los mosaicos y de Activator
└── tests/test_reglas.py    recall ≥ 95 % por patrón y falsos positivos < 0.2 %
```

---

**Autor:** Roy Tomas Coronado — Data Engineer · [LinkedIn](https://www.linkedin.com/in/roy-tomas-coronado-526892327/). Datos 100 % sintéticos.
