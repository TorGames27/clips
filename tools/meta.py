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
                "hashtags": tags}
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


def description(clip):
    """Full description for TikTok and YouTube: title, what it is, where to watch live, hashtags."""
    game = clip.get("game") or "directo"
    tags = list(dict.fromkeys(clip.get("hashtags", []) + ["#fyp", "#parati"]))
    lines = [clip["title"], ""]
    lines.append(f"Momentazo de mi directo de {game} 🎮" if game != "directo" else "Momentazo de mi directo 🎮")
    lines += ["", "🔴 Directos en twitch.tv/TorGames27", "", " ".join(tags)]
    return "\n".join(lines)
