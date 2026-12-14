#!/usr/bin/env python3
"""
Paper trading "lotería" en Polymarket con $200 de mentira.

Regla (sacada del backtest de 90 días):
- En mercados de política, geopolítica, IA, tecnología y economía (sin deportes, cripto, clima
  ni precios de acciones), deja órdenes de compra a 0,5¢ en el lado "Sí" cuando hoy vale 5¢ o menos.
- $0,50 por orden (100 acciones). Las órdenes "reservan" plata, como en Polymarket.
- Una orden se llena solo si alguien vende POR DEBAJO de 0,5¢ (y no es un trade raro aislado).
- Cancela las órdenes 24 h antes de la fecha de cierre.
- Apenas se llena, deja una orden de venta por la MITAD a 5¢ (toma de ganancia).
  La otra mitad se mantiene hasta la resolución: paga $1 por acción si gana, $0 si pierde.
- Los makers no pagan comisión en Polymarket.

Nunca opera de verdad: no usa cuentas, keys ni wallets. Solo lee datos públicos.

Uso:
  python3 polymarket_loteria.py            -> corre (Ctrl+C para parar; retoma donde quedó)
  python3 polymarket_loteria.py --reporte  -> solo muestra cómo va
  python3 polymarket_loteria.py --reset    -> borra todo y parte de cero
  python3 polymarket_loteria.py --una-vez  -> un ciclo y termina (lo usa GitHub Actions)
"""
import argparse, csv, gzip, json, os, statistics, time, urllib.request, urllib.error
from datetime import datetime, timezone

CAPITAL = 200.0
PRECIO_ORDEN = 0.005          # 0,5¢
ACCIONES = 100                # $0,50 por orden
PRECIO_MAX_CANDIDATO = 0.05   # solo poner órdenes en resultados que hoy valen <= 5¢
CANCELAR_ANTES_SEG = 86400    # 24 h antes del cierre
VOLUMEN_MIN = 2000
MAX_DIAS_CIERRE = 120          # solo mercados que cierran en <= 120 días (prioriza los más próximos)
VENTA_PRECIO = 0.05           # toma de ganancia a 5¢
VENTA_FRACCION = 0.5          # vende la mitad; la otra mitad queda como lotería
SOLO_SI = True                # solo el primer resultado ("Sí"): en el backtest "No" dio 0 de 60
TAGS = ["politics", "geopolitics", "tech", "ai", "economy", "world", "science", "elections",
        "business", "middle-east", "ukraine", "trump"]
EXCLUIR = ["Up or Down", " vs", "O/U", "Spread", "temperature", "win on 20", "Map ", "Game ",
           "(HIGH)", "(LOW)", "close above", "close below", "finish above", "finish below"]  # precios de acciones: 0 de 79
ESCANEO_SEG = 3600            # buscar mercados nuevos cada hora
LLENADO_SEG = 600             # revisar si se llenaron órdenes cada 10 min

GAMMA = "https://gamma-api.polymarket.com"
DATA = "https://data-api.polymarket.com/v2"
CLOB = "https://clob.polymarket.com"
AQUI = os.path.dirname(os.path.abspath(__file__))
ESTADO = os.path.join(AQUI, "loteria_estado.json")
LOG = os.path.join(AQUI, "loteria_trades.csv")
UA = {"User-Agent": "polymarket-loteria-paper/1.0 (read-only; github.com/WhiteJLA/paper)", "Accept": "application/json", "Accept-Encoding": "gzip"}


def get(url, intentos=4):
    for i in range(intentos):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=30) as r:
                datos = r.read()
                if r.headers.get("Content-Encoding", "").lower() == "gzip" or datos[:2] == b"\x1f\x8b":
                    datos = gzip.decompress(datos)
                return json.loads(datos.decode())
        except urllib.error.HTTPError as e:
            if e.code == 429:
                time.sleep(2 * (i + 1)); continue
            if e.code == 404:
                return None
            if i == intentos - 1:
                try:
                    cuerpo = e.read()[:200].decode(errors="replace")
                except Exception:
                    cuerpo = ""
                raise RuntimeError(f"HTTP {e.code} en {url.split('?')[0]}: {cuerpo}")
        except Exception:
            if i == intentos - 1:
                raise
            time.sleep(1 + i)
    return None


def ahora():
    return int(time.time())


def iso_a_ts(s):
    try:
        return int(datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp())
    except Exception:
        return None


def cargar():
    if os.path.exists(ESTADO):
        with open(ESTADO) as f:
            return json.load(f)
    return {"inicio": ahora(), "cash": CAPITAL, "ordenes": {}, "pos": {}, "realizado": 0.0,
            "ganadas": 0, "perdidas": 0, "llenadas": 0, "canceladas": 0, "vendidas": 0}


def guardar(e):
    tmp = ESTADO + ".tmp"
    with open(tmp, "w") as f:
        json.dump(e, f)
    os.replace(tmp, ESTADO)


def log(*fila):
    nuevo = not os.path.exists(LOG)
    with open(LOG, "a", newline="") as f:
        w = csv.writer(f)
        if nuevo:
            w.writerow(["fecha", "accion", "mercado", "lado", "acciones", "precio", "monto", "nota"])
        w.writerow([datetime.now().isoformat(timespec="seconds"), *fila])


def reservado(e):
    return sum(o["acciones"] * PRECIO_ORDEN for o in e["ordenes"].values())


def escanear(e):
    """Busca mercados abiertos y pone órdenes a 0,5¢ en resultados baratos."""
    vistos, nuevas, candidatos = set(), 0, []
    e["errores_escaneo"] = 0
    fin_min = datetime.fromtimestamp(ahora() + CANCELAR_ANTES_SEG + 3600, timezone.utc).strftime("%Y-%m-%d")
    for tag in TAGS:
        off = 0
        while off < 2000:
            try:
                evs = get(f"{GAMMA}/events?tag_slug={tag}&closed=false&active=true&end_date_min={fin_min}&limit=100&offset={off}") or []
            except Exception as ex:
                print(f"  gamma {tag}: {ex}"); e["errores_escaneo"] += 1; break
            if not evs:
                break
            off += len(evs)
            for ev in evs:
                for m in ev.get("markets") or []:
                    cid = m.get("conditionId")
                    if not cid or cid in vistos or not m.get("acceptingOrders", True) or m.get("closed"):
                        continue
                    vistos.add(cid)
                    q = m.get("question") or ""
                    if any(x.lower() in q.lower() for x in EXCLUIR):
                        continue
                    if float(m.get("volumeNum") or m.get("volume") or 0) < VOLUMEN_MIN:
                        continue
                    fin = iso_a_ts(m.get("endDate") or ev.get("endDate") or "")
                    if not fin or fin - ahora() < CANCELAR_ANTES_SEG + 3600:
                        continue
                    try:
                        toks = json.loads(m["clobTokenIds"]); precios = [float(x) for x in json.loads(m["outcomePrices"])]
                        outs = json.loads(m["outcomes"])
                    except Exception:
                        continue
                    if fin - ahora() > MAX_DIAS_CIERRE * 86400:
                        continue
                    for idx, (tok, p, lado) in enumerate(zip(toks, precios, outs)):
                        if SOLO_SI and idx != 0:
                            continue
                        if p <= PRECIO_MAX_CANDIDATO and tok not in e["ordenes"] and tok not in e["pos"]:
                            candidatos.append((fin, tok, cid, q[:80], lado, p))
            time.sleep(0.2)
    candidatos.sort()  # los que cierran antes primero
    for fin, tok, cid, q, lado, p in candidatos:
        if e["cash"] - reservado(e) < ACCIONES * PRECIO_ORDEN:
            break
        e["ordenes"][tok] = {"cid": cid, "titulo": q, "lado": lado, "acciones": ACCIONES,
                             "desde": ahora(), "fin": fin, "precio_al_poner": p}
        nuevas += 1
    return nuevas


def trades_desde(cid, desde):
    filas, cur = [], None
    while True:
        url = f"{DATA}/trades?condition={cid}&limit=1000&taker_only=false&start={desde}"
        d = get(url + (f"&cursor={cur}" if cur else "")) or {}
        filas += d.get("data", [])
        cur = (d.get("pagination") or {}).get("next_cursor")
        if not (d.get("pagination") or {}).get("has_more") or len(filas) > 5000:
            return filas


def vol_genuino(tt, desde, cond_precio, cond_mediana):
    """Suma el volumen de trades que cumplen cond_precio, solo si la mediana de precios
    de ese resultado en las 6 h cercanas cumple cond_mediana (descarta trades raros aislados)."""
    v = 0.0
    for ts, p, sz in tt:
        if ts < desde or not cond_precio(p):
            continue
        cerca = [y[1] for y in tt if abs(y[0] - ts) < 6 * 3600]
        if cerca and cond_mediana(statistics.median(cerca)):
            v += sz
    return v


def revisar_llenados(e):
    """Órdenes de compra: se llenan si alguien vendió bajo 0,5¢.
    Órdenes de venta (toma de ganancia): se llenan si alguien compró sobre 5¢."""
    por_cid = {}
    for tok, o in list(e["ordenes"].items()):
        if ahora() > o["fin"] - CANCELAR_ANTES_SEG:
            del e["ordenes"][tok]; e["canceladas"] += 1
            continue
        por_cid.setdefault(o["cid"], {"compra": [], "venta": []})["compra"].append(tok)
    for tok, p in e["pos"].items():
        if p.get("por_vender", 0) > 0:
            por_cid.setdefault(p["cid"], {"compra": [], "venta": []})["venta"].append(tok)
    for cid, grupos in por_cid.items():
        desdes = [e["ordenes"][t].get("revisado", e["ordenes"][t]["desde"]) for t in grupos["compra"]]
        desdes += [e["pos"][t].get("revisado", e["pos"][t]["ts"]) for t in grupos["venta"]]
        desde = min(desdes) - 6 * 3600  # margen para la mediana de contexto
        try:
            filas = trades_desde(cid, max(desde, 0))
        except Exception:
            continue
        def serie(tok):
            return [(int(z["timestamp"]), float(z["price"]), float(z["size"])) for z in filas if z.get("token_id") == tok]
        for tok in grupos["compra"]:
            o = e["ordenes"][tok]
            v = vol_genuino(serie(tok), o.get("revisado", o["desde"]),
                            lambda p: p < PRECIO_ORDEN - 1e-9, lambda m: m < 5 * PRECIO_ORDEN)
            o["revisado"] = ahora()
            if v <= 0:
                continue
            acc = min(o["acciones"], v)
            costo = acc * PRECIO_ORDEN
            e["cash"] -= costo
            e["llenadas"] += 1
            e["pos"][tok] = {"cid": cid, "titulo": o["titulo"], "lado": o["lado"], "acciones": acc, "costo": costo,
                             "valor": costo, "ts": ahora(), "revisado": ahora(), "por_vender": acc * VENTA_FRACCION}
            del e["ordenes"][tok]
            log("LLENADA", o["titulo"], o["lado"], round(acc, 1), PRECIO_ORDEN, round(costo, 4), "")
            print(f"  llenada: {acc:.0f} acciones de '{o['lado']}' a 0,5¢ | {o['titulo'][:60]}")
        for tok in grupos["venta"]:
            p = e["pos"][tok]
            v = vol_genuino(serie(tok), p.get("revisado", p["ts"]),
                            lambda x: x > VENTA_PRECIO + 1e-9, lambda m: m >= VENTA_PRECIO / 2)
            p["revisado"] = ahora()
            if v <= 0:
                continue
            s_ = min(p["por_vender"], v)
            unit = p["costo"] / p["acciones"]
            e["cash"] += s_ * VENTA_PRECIO
            e["realizado"] += s_ * (VENTA_PRECIO - unit)
            e["vendidas"] = e.get("vendidas", 0) + 1
            p["costo"] -= s_ * unit
            p["acciones"] -= s_
            p["por_vender"] -= s_
            p["valor"] = p["acciones"] * VENTA_PRECIO
            log("VENTA", p["titulo"], p["lado"], round(s_, 1), VENTA_PRECIO, round(s_ * VENTA_PRECIO, 4),
                f"ganancia {s_ * (VENTA_PRECIO - unit):+.2f}")
            print(f"  vendida la mitad a 5¢: +${s_ * (VENTA_PRECIO - unit):.2f} | {p['titulo'][:60]}")
            if p["acciones"] <= 1e-9:
                del e["pos"][tok]
        time.sleep(0.15)


def resolver(e):
    cids = {}
    for tok, p in e["pos"].items():
        cids.setdefault(p["cid"], []).append(tok)
    for cid, toks in cids.items():
        try:
            m = get(f"{CLOB}/markets/{cid}")
        except Exception:
            continue
        if not m:
            continue
        info = {k["token_id"]: k for k in m.get("tokens", [])}
        listo = m.get("closed") and any(k.get("winner") for k in info.values())
        for tok in toks:
            p, k = e["pos"][tok], info.get(tok, {})
            if listo:
                pago = p["acciones"] * (1.0 if k.get("winner") else 0.0)
                e["cash"] += pago
                e["realizado"] += pago - p["costo"]
                e["ganadas" if pago else "perdidas"] += 1
                log("GANA" if pago else "PIERDE", p["titulo"], p["lado"], round(p["acciones"], 1), 1.0 if pago else 0.0,
                    round(pago, 2), f"resultado {pago - p['costo']:+.2f}")
                if pago:
                    print(f"  *** GANÓ: +${pago - p['costo']:.2f} | {p['titulo'][:60]}")
                del e["pos"][tok]
            elif k.get("price") is not None:
                p["valor"] = p["acciones"] * float(k["price"])
        time.sleep(0.15)


def texto_reporte(e):
    dias = (ahora() - e["inicio"]) / 86400
    abiertas = sum(p["valor"] for p in e["pos"].values())
    total = e["cash"] + abiertas
    return "\n".join([
        f"=== Lotería paper: {dias:.1f} días | {datetime.now(timezone.utc):%d-%m %H:%M} UTC ===",
        f"Valor total:  ${total:.2f}  ({total - CAPITAL:+.2f} vs $200)",
        f"  caja ${e['cash']:.2f} (reservado en órdenes ${reservado(e):.2f}) | posiciones a precio de hoy ${abiertas:.2f}",
        f"  órdenes puestas: {len(e['ordenes'])} | llenadas: {e['llenadas']} | vendidas a 5¢: {e.get('vendidas', 0)} | canceladas: {e['canceladas']}",
        f"  posiciones abiertas: {len(e['pos'])} | ganadas {e['ganadas']} / perdidas {e['perdidas']} | realizado {e['realizado']:+.2f}",
        "Ojo: sigue siendo lotería. Las ventas a 5¢ suavizan, pero los premios grandes son pocos.",
    ])


def reporte(e):
    print("\n" + texto_reporte(e) + "\n")


def guardar_reporte_md(e):
    llen = max(e["llenadas"], 1)
    md = ["# Lotería Polymarket (paper trading)", "", "```", texto_reporte(e), "```", "",
          f"**Métrica clave:** {e.get('vendidas', 0)} de {e['llenadas']} fichas llenadas se vendieron a 5¢ "
          f"({100 * e.get('vendidas', 0) / llen:.0f}%). En el backtest fue ~50%.", "",
          "Últimos movimientos: ver `loteria_trades.csv`.", ""]
    with open(os.path.join(AQUI, "REPORTE.md"), "w") as f:
        f.write("\n".join(md))


def una_pasada(e):
    """Un ciclo completo y termina (para GitHub Actions / cron)."""
    if ahora() - e.get("ult_escaneo", 0) > ESCANEO_SEG:
        print("Buscando mercados..."); n = escanear(e)
        if e.get("errores_escaneo", 0) < len(TAGS):   # no marcar como hecho si fallaron todas las búsquedas
            e["ult_escaneo"] = ahora()
        print(f"  {n} órdenes nuevas | total puestas {len(e['ordenes'])}")
        guardar(e)
    revisar_llenados(e)
    guardar(e)
    if ahora() - e.get("ult_resolver", 0) > ESCANEO_SEG:
        resolver(e); e["ult_resolver"] = ahora()
    guardar(e)
    guardar_reporte_md(e)
    reporte(e)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--reporte", action="store_true")
    ap.add_argument("--reset", action="store_true")
    ap.add_argument("--una-vez", action="store_true", help="hace un ciclo y termina (para la nube)")
    a = ap.parse_args()
    if a.reset:
        for f in (ESTADO, LOG):
            if os.path.exists(f):
                os.remove(f)
        print("Reiniciado.")
    e = cargar()
    if a.reporte:
        reporte(e); return
    if a.una_vez:
        una_pasada(e); return
    print("Lotería paper corriendo. Ctrl+C para parar (todo queda guardado).")
    ult_esc = ult_res = 0
    try:
        while True:
            if ahora() - ult_esc > ESCANEO_SEG:
                print("Buscando mercados..."); n = escanear(e); ult_esc = ahora()
                print(f"  {n} órdenes nuevas | total puestas {len(e['ordenes'])}")
                guardar(e)
            revisar_llenados(e)
            if ahora() - ult_res > ESCANEO_SEG:
                resolver(e); reporte(e); ult_res = ahora()
            guardar(e)
            time.sleep(LLENADO_SEG)
    except KeyboardInterrupt:
        guardar(e); reporte(e); print("Parado. Para seguir, corre el mismo comando.")


if __name__ == "__main__":
    main()
