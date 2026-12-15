#!/usr/bin/env python3
"""
Paper trading de COPIA en Polymarket ($100 de mentira por trader).

Traders elegidos con el escaneo de 2.748 wallets (perfil copiable: compran como taker,
mantienen días, ganan parejo y no viven de premios):
  - JumpingLemon  -> elecciones y política (sin deportes ni precios cripto)
  - 0x65f7226a    -> mercados de clima
  - Albert 1953   -> en observación (casi pasó el filtro; muy concentrado)

Reglas:
  - Cuando el trader compra un resultado por primera vez, "compramos" un monto fijo al precio
    REAL del libro (mejor oferta de venta), solo si no subió más de 3¢ sobre lo que pagó él.
  - Si él vende, vendemos la misma proporción al mejor precio de compra del libro.
  - Lo demás se mantiene hasta la resolución ($1 si gana, $0 si pierde).
  - Comisión taker estimada: COMISION * min(p, 1-p) por acción.

Nunca opera de verdad: solo lee datos públicos.
Uso:  python3 polymarket_copia.py --una-vez   |   --reporte   |   --reset
"""
import argparse, gzip, json, math, os, re, time, urllib.request, urllib.error
from datetime import datetime, timezone

TRADERS = [
    {"id": "jumpinglemon", "nombre": "JumpingLemon", "modo": "copia",
     "wallet": "0xb5e83a636f2d77c0c25e2d2abaca753ea204a5f9", "capital": 100.0, "monto": 5.0,
     "estrategia": "Copia a JumpingLemon en elecciones y política (taker, mantiene ~12 días)",
     "incluir": None,
     "excluir": r" vs\.? | vs |win on 20|Spread|O/U|Map \d|Game \d|Bitcoin|Ethereum|Solana|XRP|price of|dip to|Up or Down"},
    {"id": "clima", "nombre": "0x65f7226a (clima)", "modo": "copia",
     "wallet": "0x65f7226a82e093e5115e47ec2f4f7e733cd28b98", "capital": 100.0, "monto": 2.0,
     "estrategia": "Copia a un trader de mercados de clima (temperaturas por ciudad)",
     "incluir": r"temperature|rain|snow|precipitation|weather|°", "excluir": None},
    {"id": "albert", "nombre": "Albert 1953 (observación)", "modo": "observacion",
     "wallet": "0x777fae71d2ff9ec48a1213d48ba1d9d91024a1bb", "capital": 100.0, "monto": 5.0,
     "estrategia": "Observación: casi pasó el filtro, pero su ganancia depende de pocas apuestas",
     "incluir": None, "excluir": None},
]
MAX_SOBREPRECIO = 0.03
MAX_ATRASO_SEG = 30 * 60   # si el bot no corrió a tiempo, no copiar trades viejos (no sería una copia real)
PRECIO_MAX = 0.99
COMISION = 0.02           # estimación conservadora de la comisión taker
RESOLVER_CADA_SEG = 1800

DATA = "https://data-api.polymarket.com/v2"
CLOB = "https://clob.polymarket.com"
AQUI = os.path.dirname(os.path.abspath(__file__))
ESTADO = os.path.join(AQUI, "copia_estado.json")
LOG = os.path.join(AQUI, "copia_trades.csv")
UA = {"User-Agent": "polymarket-copia-paper/1.0 (read-only; github.com/WhiteJLA/paper)",
      "Accept": "application/json", "Accept-Encoding": "gzip"}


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
                raise RuntimeError(f"HTTP {e.code} en {url.split('?')[0]}")
        except Exception:
            if i == intentos - 1:
                raise
            time.sleep(1 + i)
    return None


def ahora():
    return int(time.time())


def cargar():
    e = json.load(open(ESTADO)) if os.path.exists(ESTADO) else {"inicio": ahora(), "traders": {}}
    for t in TRADERS:
        e["traders"].setdefault(t["id"], {"cash": t["capital"], "pos": {}, "seguido": {}, "visto_hasta": ahora(),
                                          "copiadas": 0, "saltadas": 0, "ventas": 0, "ganadas": 0, "perdidas": 0,
                                          "realizado": 0.0, "motivos": {}})
    return e


def guardar(e):
    tmp = ESTADO + ".tmp"
    with open(tmp, "w") as f:
        json.dump(e, f)
    os.replace(tmp, ESTADO)


def log(*fila):
    nuevo = not os.path.exists(LOG)
    with open(LOG, "a") as f:
        if nuevo:
            f.write("fecha,trader,accion,mercado,lado,acciones,precio,monto,nota\n")
        f.write(",".join('"' + str(x).replace('"', "'") + '"' for x in [datetime.now(timezone.utc).isoformat(timespec="seconds"), *fila]) + "\n")


def libro(token):
    b = get(f"{CLOB}/book?token_id={token}") or {}
    asks = [float(a["price"]) for a in b.get("asks") or []]
    bids = [float(x["price"]) for x in b.get("bids") or []]
    return (min(asks) if asks else None), (max(bids) if bids else None), float(b.get("min_order_size") or 5)


def comision(p, acciones):
    return COMISION * min(p, 1 - p) * acciones


def pasa_filtro(t, titulo):
    if t["incluir"] and not re.search(t["incluir"], titulo, re.I):
        return False
    if t["excluir"] and re.search(t["excluir"], titulo, re.I):
        return False
    return True


def saltar(s, motivo):
    s["saltadas"] += 1
    s["motivos"][motivo] = s["motivos"].get(motivo, 0) + 1


def revisar_trader(t, s):
    filas, cur = [], None
    while True:
        url = f"{DATA}/trades?user={t['wallet']}&limit=1000&taker_only=false&start={s['visto_hasta'] + 1}"
        d = get(url + (f"&cursor={cur}" if cur else "")) or {}
        filas += d.get("data", [])
        cur = (d.get("pagination") or {}).get("next_cursor")
        if not (d.get("pagination") or {}).get("has_more") or len(filas) > 5000:
            break
    for tr in sorted(filas, key=lambda x: int(x["timestamp"])):
        s["visto_hasta"] = max(s["visto_hasta"], int(tr["timestamp"]))
        tok, lado, titulo = tr["token_id"], str(tr.get("side", "")).upper(), (tr.get("title") or "")[:90]
        sz, p_el = float(tr["size"]), float(tr["price"])
        if lado == "BUY":
            ya = tok in s["seguido"]
            s["seguido"][tok] = s["seguido"].get(tok, 0.0) + sz
            if ya or tok in s["pos"]:
                continue
            if not pasa_filtro(t, titulo):
                saltar(s, "fuera de su especialidad"); continue
            if ahora() - int(tr["timestamp"]) > MAX_ATRASO_SEG:
                saltar(s, "bot no corrió a tiempo"); continue
            try:
                ask, bid, minimo = libro(tok)
            except Exception:
                saltar(s, "sin libro"); continue
            if ask is None:
                saltar(s, "sin vendedores"); continue
            if ask > PRECIO_MAX or ask > p_el + MAX_SOBREPRECIO:
                saltar(s, "precio ya subió"); continue
            acciones = max(minimo, math.ceil(t["monto"] / ask))
            costo = acciones * ask + comision(ask, acciones)
            if costo > s["cash"]:
                saltar(s, "sin caja"); continue
            s["cash"] -= costo
            s["copiadas"] += 1
            s["pos"][tok] = {"cid": tr["condition_id"], "titulo": titulo, "lado": tr.get("outcome"),
                             "acciones": acciones, "costo": costo, "valor": acciones * ask, "ts": ahora()}
            log(t["id"], "COMPRA", titulo, tr.get("outcome"), acciones, ask, round(costo, 4), f"él pagó {p_el:.3f}")
        elif lado == "SELL" and tok in s["pos"]:
            seguido = s["seguido"].get(tok, 0.0)
            if seguido <= 0:
                continue
            frac = min(1.0, sz / seguido)
            s["seguido"][tok] = max(0.0, seguido - sz)
            try:
                ask, bid, _ = libro(tok)
            except Exception:
                bid = None
            if not bid:
                continue
            pos = s["pos"][tok]
            vender = pos["acciones"] if frac >= 0.95 else pos["acciones"] * frac
            unit = pos["costo"] / pos["acciones"]
            caja = vender * bid - comision(bid, vender)
            s["cash"] += caja
            s["realizado"] += caja - vender * unit
            s["ventas"] += 1
            pos["acciones"] -= vender
            pos["costo"] -= vender * unit
            pos["valor"] = pos["acciones"] * bid
            log(t["id"], "VENTA", pos["titulo"], pos["lado"], round(vender, 2), bid, round(caja, 4),
                f"resultado {caja - vender * unit:+.2f}")
            if pos["acciones"] <= 1e-6:
                del s["pos"][tok]


def resolver(e):
    cids = {}
    for tid, s in e["traders"].items():
        for tok, p in s["pos"].items():
            cids.setdefault(p["cid"], []).append((tid, tok))
    for cid, refs in cids.items():
        try:
            m = get(f"{CLOB}/markets/{cid}")
        except Exception:
            continue
        if not m:
            continue
        info = {k["token_id"]: k for k in m.get("tokens", [])}
        listo = m.get("closed") and any(k.get("winner") for k in info.values())
        for tid, tok in refs:
            s, p, k = e["traders"][tid], e["traders"][tid]["pos"][tok], info.get(tok, {})
            if listo:
                pago = p["acciones"] * (1.0 if k.get("winner") else 0.0)
                s["cash"] += pago
                s["realizado"] += pago - p["costo"]
                s["ganadas" if pago > 0 else "perdidas"] += 1
                log(tid, "GANA" if pago else "PIERDE", p["titulo"], p["lado"], round(p["acciones"], 2),
                    1.0 if pago else 0.0, round(pago, 4), f"resultado {pago - p['costo']:+.2f}")
                del s["pos"][tok]
            elif k.get("price") is not None:
                p["valor"] = p["acciones"] * float(k["price"])
        time.sleep(0.1)


def resumen(e):
    out = []
    for t in TRADERS:
        s = e["traders"][t["id"]]
        abierto = sum(p["valor"] for p in s["pos"].values())
        out.append({"id": t["id"], "nombre": t["nombre"], "modo": t["modo"], "estrategia": t["estrategia"],
                    "capital": t["capital"], "valor": round(s["cash"] + abierto, 2), "caja": round(s["cash"], 2),
                    "abiertas": len(s["pos"]), "copiadas": s["copiadas"], "saltadas": s["saltadas"],
                    "ventas": s["ventas"], "ganadas": s["ganadas"], "perdidas": s["perdidas"],
                    "realizado": round(s["realizado"], 2), "motivos": s["motivos"], "wallet": t["wallet"]})
    return out


def reporte(e):
    dias = (ahora() - e["inicio"]) / 86400
    print(f"\n=== Copia paper: {dias:.1f} días ===")
    for r in resumen(e):
        print(f"{r['nombre'][:26]:26} valor ${r['valor']:7.2f} ({r['valor'] - r['capital']:+.2f}) | copiadas {r['copiadas']} "
              f"saltadas {r['saltadas']} ventas {r['ventas']} | G/P {r['ganadas']}/{r['perdidas']} | abiertas {r['abiertas']}")


def una_pasada(e):
    for t in TRADERS:
        try:
            revisar_trader(t, e["traders"][t["id"]])
        except Exception as ex:
            print(f"  {t['nombre']}: error {ex}")
        guardar(e)
    if ahora() - e.get("ult_resolver", 0) > RESOLVER_CADA_SEG:
        resolver(e); e["ult_resolver"] = ahora()
    guardar(e)
    reporte(e)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--una-vez", action="store_true")
    ap.add_argument("--reporte", action="store_true")
    ap.add_argument("--reset", action="store_true")
    a = ap.parse_args()
    if a.reset:
        for f in (ESTADO, LOG):
            if os.path.exists(f):
                os.remove(f)
    e = cargar()
    if a.reporte:
        reporte(e); return
    una_pasada(e)


if __name__ == "__main__":
    main()
