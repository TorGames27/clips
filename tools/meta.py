"""Title, caption and hashtags for each clip. Uses Claude if ANTHROPIC_API_KEY is set, else a template."""
import json, os, re, urllib.request

MODEL = os.environ.get("CLAUDE_MODEL", "claude-haiku-5-5")


def _tag(s):
    s = re.sub(r"[^0-9A-Za-zÁÉÍÓÚÜÑáéíóúüñ]", "", s)
    return f"#{s}" if s else ""


HOOKS = ["No me esperaba esto 😱", "Esto pasó en directo 🔥", "La jugada del día", "Casi me da algo 😂",
         "¿Qué acaba de pasar? 💀", "Momentazo en directo", "No te lo vas a creer", "Así acabó la partida 😅",
         "Esto no estaba en el plan", "El chat no se lo creía", "Cuando todo sale mal 😂", "Jugada de manual 🎯"]


def _fallback(game, base_tags, n, seed=""):
    hook = HOOKS[sum(map(ord, seed + str(n))) % len(HOOKS)]
    title = f"{hook} | {game}" if game else hook
    tags = [t for t in [_tag(game)] + base_tags if t][:6]
    return {"title": title[:95], "caption": f"Clip del directo en Twitch (TorGames27) {' '.join(tags)}",
            "hashtags": tags}


def make(transcript, game, base_tags, n=1, seed=""):
    key = os.environ.get("ANTHROPIC_API_KEY")
    if not key or not transcript.strip():
        return _fallback(game, base_tags, n, seed)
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
        return _fallback(game, base_tags, n, seed)
