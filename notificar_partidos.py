#!/usr/bin/env python3
"""
Avisa por WhatsApp (CallMeBot) cada vez que termina un partido de chess.com
entre los jugadores de la ronda. Pensado para correr en GitHub Actions cada 5 min.
Solo usa la librería estándar de Python (no hay que instalar nada).

Variables de entorno (secrets de GitHub):
  CALLMEBOT_PHONE   tu número con + y código de país, ej. +5493810000000
  CALLMEBOT_APIKEY  la clave que te manda el bot de CallMeBot
"""
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone

# ----------------------------- CONFIGURACIÓN -----------------------------
JUGADORES = {  # usuario de chess.com -> alias
    "MSLawliet": "EMA",
    "Santiagotoledo7": "SAT",
    "oldrich14": "MAX",
    "Leojoel91": "JOE",
    "Josehernanpe": "JOS",
    "Ottoian": "OTT",
    "pabloroldan": "PED",
    "xabibakaikoa": "XAB",
}
ART = timezone(timedelta(hours=-3))                       # hora de Argentina
DESDE = datetime(2026, 11, 27, 0, 0, tzinfo=ART)
HASTA = datetime(2026, 12, 10, 21, 0, tzinfo=ART)
GRACIA = timedelta(minutes=30)                            # sigue revisando un rato después del cierre
ARCHIVO_ESTADO = "estado.json"
# --------------------------------------------------------------------------

ALIAS = {u.lower(): a for u, a in JUGADORES.items()}
EMPATES = {"agreed", "stalemate", "repetition", "insufficient", "50move", "timevsinsufficient"}
MOTIVOS = {
    "checkmated": "jaque mate", "resigned": "abandono", "timeout": "tiempo",
    "abandoned": "abandonó la partida", "agreed": "acuerdo", "stalemate": "ahogado",
    "repetition": "repetición", "insufficient": "material insuficiente",
    "50move": "regla de 50 jugadas", "timevsinsufficient": "tiempo vs material insuf.",
}
UA = {"User-Agent": "ronda-ajedrez-notificador/1.0 (uso personal)"}


def http_json(url):
    req = urllib.request.Request(url, headers=UA)
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return json.load(r)
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return None
        raise


def meses(desde, hasta):
    y, m = desde.astimezone(timezone.utc).year, desde.astimezone(timezone.utc).month
    yf, mf = hasta.astimezone(timezone.utc).year, hasta.astimezone(timezone.utc).month
    while (y, m) <= (yf, mf):
        yield y, m
        m += 1
        if m == 13:
            y, m = y + 1, 1


def cantidad_jugadas(pgn):
    cuerpo = re.sub(r"\{[^}]*\}", "", "\n\n".join(pgn.split("\n\n")[1:]))
    nums = [int(n) for n in re.findall(r"(\d+)\.(?!\.)", cuerpo)]
    return max(nums) if nums else 0


def obtener_partidos(hasta_efectivo):
    vistos, out = {}, []
    errores = 0
    for usuario in JUGADORES:
        for y, m in meses(DESDE, hasta_efectivo):
            url = f"https://api.chess.com/pub/player/{usuario.lower()}/games/{y}/{m:02d}"
            try:
                data = http_json(url)
            except Exception as e:  # red caída, límite de peticiones, etc.
                print(f"Aviso: no pude leer {url}: {e}", file=sys.stderr)
                errores += 1
                continue
            for g in (data or {}).get("games", []):
                if g["url"] in vistos:
                    continue
                w, b = g["white"]["username"].lower(), g["black"]["username"].lower()
                if w not in ALIAS or b not in ALIAS or w == b:
                    continue
                fin = datetime.fromtimestamp(g["end_time"], tz=timezone.utc)
                if not (DESDE <= fin <= HASTA):
                    continue
                rb, rn = g["white"]["result"], g["black"]["result"]
                if rb == "win":
                    res, motivo = "1-0", rn
                elif rn == "win":
                    res, motivo = "0-1", rb
                elif rb in EMPATES or rn in EMPATES:
                    res, motivo = "1/2", rb
                else:
                    res, motivo = "?", rb
                vistos[g["url"]] = True
                out.append({
                    "url": g["url"], "fin": fin, "w": w, "b": b, "res": res,
                    "motivo": MOTIVOS.get(motivo, motivo),
                    "elo_w": g["white"].get("rating"), "elo_b": g["black"].get("rating"),
                    "ritmo": g.get("time_class", "?"), "control": g.get("time_control", "?"),
                    "jugadas": cantidad_jugadas(g.get("pgn", "")),
                })
    out.sort(key=lambda x: x["fin"])
    return out, errores


def marcador(partido, todos):
    a, b = sorted([partido["w"], partido["b"]])
    ga = gb = e = 0
    for p in todos:
        if sorted([p["w"], p["b"]]) != [a, b]:
            continue
        if p["res"] == "1/2":
            e += 1
        elif (p["res"] == "1-0") == (p["w"] == a):
            ga += 1
        elif p["res"] in ("1-0", "0-1"):
            gb += 1
    return f"{ALIAS[a]} {ga} - {gb} {ALIAS[b]}" + (f" ({e} empates)" if e else "")


def armar_mensaje(p, todos):
    w, b = ALIAS[p["w"]], ALIAS[p["b"]]
    if p["res"] == "1-0":
        titulo = f"♟️ {w} le ganó a {b}"
    elif p["res"] == "0-1":
        titulo = f"♟️ {b} le ganó a {w}"
    elif p["res"] == "1/2":
        titulo = f"♟️ {w} y {b} empataron"
    else:
        titulo = f"♟️ {w} vs {b} (resultado desconocido)"
    hora = p["fin"].astimezone(ART).strftime("%d/%m %H:%M")
    return "\n".join([
        titulo,
        f"Blancas {w} ({p['elo_w']}) · Negras {b} ({p['elo_b']})",
        f"{p['ritmo']} {p['control']} · {p['jugadas']} jugadas · {p['motivo']}",
        f"Cruce: {marcador(p, todos)}",
        f"Terminó {hora} (AR)",
        p["url"],
    ])


def enviar_whatsapp(texto):
    telefono = os.environ["CALLMEBOT_PHONE"].strip()
    clave = os.environ["CALLMEBOT_APIKEY"].strip()
    url = "https://api.callmebot.com/whatsapp.php?" + urllib.parse.urlencode(
        {"phone": telefono, "text": texto, "apikey": clave})
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=60) as r:
            cuerpo = r.read().decode("utf-8", "replace")
            ok = r.status == 200
    except urllib.error.HTTPError as e:
        cuerpo, ok = e.read().decode("utf-8", "replace"), False
    except Exception as e:
        cuerpo, ok = str(e), False
    if not ok:
        print(f"Error enviando WhatsApp: {cuerpo[:300]}", file=sys.stderr)
    return ok


def cargar_estado():
    if not os.path.exists(ARCHIVO_ESTADO):
        return None
    with open(ARCHIVO_ESTADO, encoding="utf-8") as f:
        return set(json.load(f).get("notificados", []))


def guardar_estado(notificados):
    with open(ARCHIVO_ESTADO, "w", encoding="utf-8") as f:
        json.dump({"notificados": sorted(notificados)}, f, indent=1)


def main():
    for var in ("CALLMEBOT_PHONE", "CALLMEBOT_APIKEY"):
        if not os.environ.get(var):
            sys.exit(f"Falta el secret {var}.")

    ahora = datetime.now(timezone.utc)
    if ahora > HASTA + GRACIA:
        print("La ronda ya terminó; no hay nada que revisar.")
        return
    hasta_efectivo = min(ahora, HASTA)

    partidos, errores = obtener_partidos(hasta_efectivo)
    print(f"{len(partidos)} partidos del periodo encontrados ({errores} consultas con error).")

    notificados = cargar_estado()
    if notificados is None:
        # Primera ejecución: no avisamos los partidos viejos, solo mandamos un mensaje de prueba.
        texto = (f"✅ Notificador de la ronda activado. Ya hay {len(partidos)} partidos jugados "
                 f"entre ustedes; de ahora en más te aviso cada partido nuevo.")
        if not enviar_whatsapp(texto):
            sys.exit(1)  # sin estado guardado: se reintenta la próxima vez
        guardar_estado({p["url"] for p in partidos})
        return

    pendientes = [p for p in partidos if p["url"] not in notificados]
    print(f"{len(pendientes)} partidos nuevos para avisar.")
    falló = False
    for p in pendientes:
        if enviar_whatsapp(armar_mensaje(p, partidos)):
            notificados.add(p["url"])
            time.sleep(5)  # no saturar a CallMeBot
        else:
            falló = True
            break  # se reintenta en la próxima ejecución
    guardar_estado(notificados)
    if falló:
        sys.exit(1)


if __name__ == "__main__":
    main()
