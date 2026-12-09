"""Title, caption and hashtags for each clip. Uses Claude if ANTHROPIC_API_KEY is set, else a template."""
import json, os, re, urllib.request

MODEL = os.environ.get("CLAUDE_MODEL", "claude-haiku-5-5")


def _tag(s):
    s = re.sub(r"[^0-9A-Za-zÁÉÍÓÚÜÑáéíóúüñ]", "", s)
    return f"#{s}" if s else ""


HOOKS = ["No me esperaba esto 😱", "Esto pasó en directo 🔥", "La jugada del día", "Casi me da algo 😂",
         "¿Qué acaba de pasar? 💀", "Momentazo en directo", "No te lo vas a creer", "Así acabó la partida 😅",
         "Esto no estaba en el plan", "El chat no se lo creía", "Cuando todo sale mal 😂", "Jugada de manual 🎯"]


EVENT_HOOKS = {
    "kill": ["Kill de manual 🎯", "Lo he reventado 💥", "No le dio tiempo ni a verme", "Eliminado 🔫", "Qué kill más limpia"],
    "feed": ["Así se juega en equipo 🔥", "Caen como moscas 💥", "Kill del equipo 🎯"],
    "derribo": ["Derribado en un segundo 🔫", "Abajo 💥", "Ni lo vio venir"],
    "muerte": ["Así me mataron 💀", "No me lo esperaba 😭", "Muerte más tonta imposible 😂", "Se acabó la partida 💀"],
    "victoria": ["¡VICTORIA MAGISTRAL! 👑", "Top 1 en directo 🏆", "Ganamos la partida 👑"],
    "risa": ["No puedo con esto 😂", "Me muero de risa 🤣", "El momento más tonto del directo 😂"],
}


def _fallback(game, base_tags, n, seed="", event="", transcript=""):
    if not event and re.search(r"ja(ja)+|je(je)+|xd", transcript or "", re.I):
        event = "risa"
    pool = EVENT_HOOKS.get(event) or HOOKS
    hook = pool[sum(map(ord, seed + str(n))) % len(pool)]
    title = f"{hook} | {game}" if game else hook
    tags = [t for t in [_tag(game)] + base_tags if t][:6]
    return {"title": title[:95], "caption": f"Clip del directo en Twitch (TorGames27) {' '.join(tags)}",
            "hashtags": tags}


def make(transcript, game, base_tags, n=1, seed="", event=""):
    key = os.environ.get("ANTHROPIC_API_KEY")
    if not key or not transcript.strip():
        return _fallback(game, base_tags, n, seed, event, transcript)
    prompt = (
        "Eres el community manager de TorGames27, streamer español de videojuegos. "
        f"Juego: {game or 'desconocido'}. Transcripción de un clip de su directo:\n<<<\n{transcript[:2500]}\n>>>\n"
        "Devuelve SOLO un JSON con: title (máx 70 caracteres, gancho en español, 1 emoji como mucho, sin comillas), "
        "caption (1 frase corta en español) y hashtags (lista de 3 a 5 hashtags relevantes del juego y el momento, "
        "con #). No inventes cosas que no estén en la transcripción."
    )
    body = json.dumps({"model": MODEL, "max_tokens": 300,
                       "messages": [{"role": "user", "content": prompt}]}).encode()
    req = urllib.request.Request("https://api.anthropic.com/v1/messages", body, headers={
        "x-api-key": key, "anthropic-version": "2023-06-01", "content-type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            text = json.load(r)["content"][0]["text"]
        data = json.loads(re.search(r"\{.*\}", text, re.S).group(0))
        tags = [t if t.startswith("#") else "#" + t for t in data.get("hashtags", [])]
        tags = list(dict.fromkeys(tags + base_tags))[:8]
        return {"title": data["title"][:95], "caption": f"{data.get('caption', '')} {' '.join(tags)}".strip(),
                "hashtags": tags, "ai": True}
    except Exception as e:
        print("Claude no disponible, uso plantilla:", e)
        return _fallback(game, base_tags, n, seed, event, transcript)


def _quote(transcript):
    """A short line you actually said in the clip, to hook people in the description."""
    import moments
    best, score = "", -1
    for sent in re.split(r"(?<=[.!?…])\s+", transcript or ""):
        w = sent.split()
        if not 4 <= len(w) <= 16:
            continue
        t = moments._norm(sent)
        sc = sent.count("!") * 2 + sent.count("?") + sum(
            wt for wt, keys in moments.KEYWORDS.items() for k in keys if k in t)
        if sc > score:
            best, score = sent.strip(), sc
    return best


DESC_V = 2  # bump when the description format changes: scheduled posts get rewritten

LINES = {
    "kill": ["Otra más para la saca 🎯", "Cuando entra todo a la primera 🔥", "No tuvo nada que hacer 😎",
             "Así se cierra una pelea 💥", "Limpio y sin despeinarme", "Esta kill me la guardo 🫡"],
    "feed": ["El equipo no perdona 🔥", "Jugando en equipo así da gusto 🤝", "Cayendo uno detrás de otro 💥"],
    "derribo": ["Abajo en un segundo 🔫", "Ni lo vio venir 👀", "Derribo de los buenos 💥"],
    "muerte": ["Esto no estaba en el guion 💀", "Me la liaron bien 😭", "Cuando todo sale mal 🙃",
               "Ni yo me lo creo 😂", "Lección aprendida (o no) 💀", "Así no se juega, niños 😅"],
    "victoria": ["¡Partida ganada! 👑", "Top 1 y a dormir 🏆", "Ganar en directo sabe mejor 👑"],
    "risa": ["No podía parar de reírme 😂", "El chat y yo llorando de risa 🤣", "Esto solo pasa en mis directos 😂",
             "Momento absurdo del día 🤡"],
    "": ["Momentazo del directo 🎮", "Esto pasó en directo 👀", "Así son mis directos 😅", "Un clip que tenía que salir 🔥",
         "Lo que pasa en directo se queda en TikTok 🎮", "Directo de los buenos 🔥"],
}
QUESTIONS = ["¿Tú qué habrías hecho? 👇", "¿La habrías ganado tú? 👇", "Puntúalo del 1 al 10 👇", "¿Os ha pasado alguna vez? 👇",
             "¿Lo repetimos en el próximo directo? 👇", "Etiqueta a tu compi de partidas 👇", ""]
CTAS = ["🔴 Directos en twitch.tv/TorGames27", "📺 En directo en Twitch: TorGames27",
        "🎮 Más así en mis directos → twitch.tv/TorGames27", "Sígueme para más clips 👊 Twitch: TorGames27",
        "Te espero en el próximo directo 🔴 twitch.tv/TorGames27"]
GAME_TAGS = {
    "fortnite": ["#fortniteclips", "#fortnitebattleroyale", "#fortnitees", "#fortnitememes", "#fortnitefunny"],
    "minecraft": ["#minecraftclips", "#minecraftmemes", "#minecraftespañol", "#minecraftbuilds"],
    "rocket league": ["#rocketleagueclips", "#rocketleaguegoals", "#rl"],
    "pokemon": ["#pokemonclips", "#pokemonesp", "#pokemongo"],
    "resident evil": ["#residentevil", "#survivalhorror", "#residentevilclips"],
}
EXTRA_TAGS = ["#fyp", "#parati", "#viral", "#gamer", "#gamingclips", "#streamer", "#twitchclips", "#gamingespañol",
              "#momentosgraciosos", "#clipsgaming", "#foryou", "#humor"]


def _h(x):
    import hashlib
    return int(hashlib.md5(x.encode()).hexdigest(), 16)


def _pick(pool, seed, salt):
    return pool[_h(f"{seed}{salt}") % len(pool)] if pool else ""


def description(clip):
    """Varied description: title, a line about what happens, sometimes a question, where to watch live, hashtags."""
    seed = clip.get("file", "")
    game = clip.get("game") or ""
    ev = clip.get("event", "")
    if not ev and re.search(r"ja(ja)+|je(je)+|xd", clip.get("transcript", ""), re.I):
        ev = "risa"
    line = _pick(LINES.get(ev) or LINES[""], seed, "l")
    if game and _h(seed) % 2:
        line += f" · {game}"
    q = _pick(QUESTIONS, seed, "q")
    cta = _pick(CTAS, seed, "c")
    gt = next((v for k, v in GAME_TAGS.items() if k in game.lower()), [])
    base = [t for t in clip.get("hashtags", []) if t.lower() not in ("#clips",)]
    extra = sorted(EXTRA_TAGS + gt, key=lambda t: _h(seed + t))[:4]
    tags = list(dict.fromkeys(base[:3] + extra + ["#TorGames27"]))
    lines = [clip["title"], "", line]
    if q:
        lines.append(q)
    lines += ["", cta, "", " ".join(tags)]
    return "\n".join(lines)
