#!/usr/bin/env python3
"""Arma docs/data.json y docs/historial.json para el dashboard (GitHub Pages) a partir del estado de los bots."""
import json, os, time

AQUI = os.path.dirname(os.path.abspath(__file__))
DOCS = os.path.join(AQUI, "docs")
DIAS_MIN_DECISION = 28


def leer(nombre):
    ruta = os.path.join(AQUI, nombre)
    return json.load(open(ruta)) if os.path.exists(ruta) else None


def estado_de(ret, dias, modo):
    if dias < 14:
        return "temprano", "Muy temprano para juzgar"
    if ret >= 5:
        return "verde", "Prometedor"
    if ret <= -10 and dias >= 21:
        return "rojo", "Descartar"
    return "neutro", "Sin ventaja clara todavía"


def main():
    ahora = int(time.time())
    bots = []

    lot = leer("loteria_estado.json")
    if lot:
        abiertas = sum(p.get("valor", 0) for p in lot.get("pos", {}).values())
        valor = lot["cash"] + abiertas
        llen = lot.get("llenadas", 0)
        bots.append({
            "id": "loteria", "nombre": "Lotería 0,5¢", "modo": "propia", "capital": 200.0,
            "estrategia": "Órdenes propias a 0,5¢ en resultados 'Sí' de política/IA/economía; vende la mitad a 5¢ y deja la otra mitad hasta el final",
            "inicio": lot["inicio"], "valor": round(valor, 2), "realizado": round(lot.get("realizado", 0), 2),
            "abiertas": len(lot.get("pos", {})),
            "detalle": [["Órdenes puestas", len(lot.get("ordenes", {}))], ["Fichas compradas", llen],
                        ["Vendidas a 5¢", lot.get("vendidas", 0)], ["Ganadas / perdidas", f"{lot.get('ganadas', 0)} / {lot.get('perdidas', 0)}"],
                        ["Métrica clave (vendidas a 5¢)", f"{round(100 * lot.get('vendidas', 0) / llen) if llen else 0}% (backtest ~50%)"]],
        })

    cop = leer("copia_estado.json")
    if cop:
        import importlib.util
        spec = importlib.util.spec_from_file_location("copia", os.path.join(AQUI, "polymarket_copia.py"))
        copia = importlib.util.module_from_spec(spec); spec.loader.exec_module(copia)
        for r in copia.resumen(cop):
            motivos = ", ".join(f"{k}: {v}" for k, v in sorted(r["motivos"].items(), key=lambda kv: -kv[1])[:3]) or "—"
            bots.append({
                "id": r["id"], "nombre": r["nombre"], "modo": r["modo"], "capital": r["capital"],
                "estrategia": r["estrategia"], "inicio": cop["inicio"], "valor": r["valor"],
                "realizado": r["realizado"], "abiertas": r["abiertas"],
                "perfil": f"https://polymarket.com/profile/{r['wallet']}",
                "detalle": [["Trades copiados", r["copiadas"]], ["No copiados", f"{r['saltadas']} ({motivos})"],
                            ["Ventas siguiendo al trader", r["ventas"]], ["Ganadas / perdidas", f"{r['ganadas']} / {r['perdidas']}"]],
            })

    for b in bots:
        b["dias"] = round((ahora - b["inicio"]) / 86400, 1)
        b["resultado"] = round(b["valor"] - b["capital"], 2)
        b["retorno"] = round(100 * b["resultado"] / b["capital"], 1)
        b["estado"], b["estado_texto"] = estado_de(b["retorno"], b["dias"], b["modo"])

    candidatos = [b for b in bots if b["modo"] != "observacion"]
    dias_max = min([b["dias"] for b in candidatos], default=0)  # todos deben tener el mínimo
    lider = max(candidatos, key=lambda b: b["retorno"], default=None)
    if dias_max < DIAS_MIN_DECISION:
        decision = {"tipo": "espera", "titulo": f"Todavía no hay decisión: faltan {round(DIAS_MIN_DECISION - dias_max)} días",
                    "texto": (f"Se decide con mínimo {DIAS_MIN_DECISION} días de datos. "
                              + (f"Por ahora va adelante: {lider['nombre']} ({lider['retorno']:+.1f}%)." if lider else ""))}
    else:
        buenos = [b for b in candidatos if b["estado"] == "verde"]
        if buenos:
            g = max(buenos, key=lambda b: b["retorno"])
            decision = {"tipo": "ganador", "titulo": f"Nos quedamos con: {g['nombre']}",
                        "texto": f"{g['retorno']:+.1f}% en {g['dias']:.0f} días. Siguiente paso: probarla con plata real chica ($20–50) y seguir midiendo."}
        else:
            decision = {"tipo": "ninguna", "titulo": "Ninguna estrategia demostró ventaja",
                        "texto": "Después de 4 semanas ninguna supera +5%. No conviene meter plata real."}

    data = {"actualizado": ahora, "bots": bots, "decision": decision,
            "total": {"capital": sum(b["capital"] for b in candidatos), "valor": round(sum(b["valor"] for b in candidatos), 2)}}
    os.makedirs(DOCS, exist_ok=True)
    json.dump(data, open(os.path.join(DOCS, "data.json"), "w"), ensure_ascii=False)

    ruta_h = os.path.join(DOCS, "historial.json")
    hist = json.load(open(ruta_h)) if os.path.exists(ruta_h) else []
    if not hist or ahora - hist[-1]["t"] >= 55 * 60:
        hist.append({"t": ahora, "v": {b["id"]: b["valor"] for b in bots}})
        hist = hist[-2000:]
        json.dump(hist, open(ruta_h, "w"))
    print(f"dashboard: {len(bots)} bots | decisión: {decision['titulo']}")


if __name__ == "__main__":
    main()
