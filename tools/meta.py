"""Title, caption and hashtags for each clip. Uses Claude if ANTHROPIC_API_KEY is set, else a template."""
import json, os, re, urllib.request

MODEL = os.environ.get("CLAUDE_MODEL", "claude-haiku-5-5")
EDITOR_MODEL = os.environ.get("CLAUDE_EDITOR_MODEL", "claude-sonnet-5-6")  # chooses and reviews the clips
TITLE_V = 2  # bump to rewrite the titles of clips not yet published
LINE_V = 2  # bump to rewrite the description line of clips not yet published
LINE_RULES = ("LÍNEA: una sola frase en primera persona, como si la escribiera TorGames27, máx 12 palabras, sobria, sin emojis, "
              "que diga solo lo que pasa claramente en el clip. Nada de \"el streamer\", \"se le ve\", \"le matan\". "
              "Si no queda claro qué pasa, deja la línea vacía.")
TITLE_RULES = 'TÍTULO: corto y seco, de 2 a 5 palabras, en minúsculas, español de España, sin emojis, sin signos de exclamación, sin contar la historia ni narrar, sin el nombre del juego ni del streamer. Como lo pondría un streamer adulto que no se esfuerza. Buenos: "10.000 puntos tirados", "el bot", "sin balas", "la bombona", "desde el árbol". Malos: "Me mata un infinito y me levanto a por él", "¡Kill de manual!".'


def _tag(s):
    s = re.sub(r"[^0-9A-Za-zÁÉÍÓÚÜÑáéíóúüñ]", "", s)
    return f"#{s}" if s else ""


HOOKS = ["en directo"]

EVENT_HOOKS = {  # only for events read on screen with confidence
    "kill": ["eliminación"],
    "derribo": ["derribo"],
    "victoria": ["victoria magistral"],
}


def _fallback(game, base_tags, n, seed="", event="", transcript=""):
    if not event and re.search(r"ja(ja)+|je(je)+|xd", transcript or "", re.I):
        event = "risa"
    pool = EVENT_HOOKS.get(event) or HOOKS
    hook = pool[sum(map(ord, seed + str(n))) % len(pool)]
    title = hook.lower()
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
        + TITLE_RULES + " " + LINE_RULES +
        " Devuelve SOLO un JSON con: title (según esas reglas), line (ver LÍNEA), "
        "caption (igual que line) y hashtags (3 a 5 hashtags del juego y del momento, con #). "
        "No inventes nada que no esté en la transcripción. Si no pasa nada claro, título neutro."
    )
    body = json.dumps({"model": MODEL, "max_tokens": 2000,
                       "messages": [{"role": "user", "content": prompt}]}).encode()
    req = urllib.request.Request("https://api.anthropic.com/v1/messages", body, headers={
        "x-api-key": key, "anthropic-version": "2023-06-01", "content-type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            text = "".join(b.get("text", "") for b in json.load(r)["content"] if b.get("type") == "text")
        data = json.loads(re.search(r"\{.*\}", text, re.S).group(0))
        tags = [t if t.startswith("#") else "#" + t for t in data.get("hashtags", [])]
        tags = list(dict.fromkeys(tags + base_tags))[:8]
        return {"title": data["title"][:95], "caption": f"{data.get('caption', '')} {' '.join(tags)}".strip(),
                "hashtags": tags, "ai": True, "line": data.get("line") or data.get("caption", "")}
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


DESC_V = 6  # bump when the description format changes: scheduled posts get rewritten

CTAS = ["Directos en twitch.tv/TorGames27"]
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
    """Plain description that never claims what may not be in the clip.
    With ANTHROPIC_API_KEY, Claude's own line about the clip goes in (it has read what is said)."""
    seed = clip.get("file", "")
    game = clip.get("game") or ""
    gt = next((v for k, v in GAME_TAGS.items() if k in game.lower()), [])
    base = [t for t in clip.get("hashtags", []) if t.lower() not in ("#clips",)]
    extra = sorted(EXTRA_TAGS + gt, key=lambda t: _h(seed + t))[:4]
    tags = list(dict.fromkeys(base[:3] + extra + ["#TorGames27"]))
    if clip.get("ai"):
        txt = clip.get("line", "")
    else:
        txt = f"Clip de mi directo de {game}." if game else "Clip de mi directo."
    parts = [clip["title"], ""] + ([txt, ""] if txt else []) + [CTAS[0], "", " ".join(tags)]
    return "\n".join(parts)


def review(transcript, game):
    """Claude decides if a clip is worth publishing and writes its title. None if Claude is not available."""
    key = os.environ.get("ANTHROPIC_API_KEY", "").strip()
    if not key:
        return None
    prompt = (
        "Eres el editor de clips de TorGames27, streamer español. Este es lo que se dice en un clip de su directo de "
        f"{game or 'videojuegos'}:\n<<<\n{transcript[:2500]}\n>>>\n"
        "¿Merece publicarse en TikTok/Shorts? Solo si hay una jugada (kill, muerte, victoria, susto) con su reacción, "
        "o algo dicho que tenga gracia. Charla de relleno, menús o hablar de otras cosas: no.\n"
        "Responde SOLO un JSON: {\"keep\": true/false, \"motivo\": \"...\", \"title\": \"...\", \"line\": \"...\"}. "
        + TITLE_RULES + " " + LINE_RULES
    )
    body = json.dumps({"model": MODEL, "max_tokens": 2000, "messages": [{"role": "user", "content": prompt}]}).encode()
    req = urllib.request.Request("https://api.anthropic.com/v1/messages", body, headers={
        "x-api-key": key, "anthropic-version": "2023-06-01", "content-type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            text = "".join(b.get("text", "") for b in json.load(r)["content"] if b.get("type") == "text")
        return json.loads(re.search(r"\{.*\}", text, re.S).group(0))
    except Exception as e:
        print("Claude no disponible para revisar:", e)
        return None


def edit(words, game, event="", before="", why=""):
    """Claude reads the exact words of a cut clip BEFORE it is rendered: decides if it is worth publishing, fixes
    the words Whisper misheard (same number of words, so the timing stays) and writes title and line.
    Returns (verdict, words); verdict is None if Claude is not available."""
    key = os.environ.get("ANTHROPIC_API_KEY", "").strip()
    if not key or not words:
        return None, words
    numbered = " ".join(f"{i}:{w}" for i, (_, _, w) in enumerate(words))
    prompt = (
        f"Eres el editor de clips de TorGames27, streamer español. Juego: {game or 'desconocido'}. "
        f"Leído en la pantalla del juego: {event or 'nada claro'}. Justo antes del clip se dice (transcripción "
        f"rápida, puede tener fallos): {before[-500:] or '-'}\n"
        f"Por qué se eligió este momento: {why or '-'}\n"
        f"Palabras del clip, numeradas (reconocimiento automático, hablan varios amigos a la vez y a veces se cuela "
        f"la voz del propio juego):\n<<<\n{numbered}\n>>>\n"
        "1) KEEP: true si pasa algo que se pueda seguir y tenga algo de gracia, tensión o reacción (jugada, caza, "
        "muerte, fallo, susto, risas, pique, vacile, queja graciosa), aunque hablen atropellado, se pierda alguna "
        "frase o salgan palabras del juego: el espectador además ve la imagen. false solo si es relleno de verdad: "
        "menús, tienda, esperas, logística sin reacción, cosas personales (trabajo, dinero, salud), casi todo "
        "ininteligible, o si el momento por el que se eligió no está en el clip.\n"
        "2) FIXES: corrige solo las palabras claramente mal oídas, cuando el contexto deje claro cuál era "
        "(ortografía, tildes, nombres, términos del juego). Una palabra por número, sin añadir, unir ni reordenar. "
        "Usa \"\" solo para borrar una palabra que sea ruido repetido. No suavices los tacos ni inventes.\n"
        "Responde SOLO un JSON: {\"keep\": true/false, \"motivo\": \"...\", \"title\": \"...\", \"line\": \"...\", "
        "\"fixes\": {\"12\": \"palabra\"}}. " + TITLE_RULES + " " + LINE_RULES
    )
    try:
        data = json.loads(re.search(r"\{.*\}", ask(prompt, 6000), re.S).group(0))
        if not isinstance(data.get("keep"), bool) or (data["keep"] and not str(data.get("title") or "").strip()):
            raise ValueError("respuesta incompleta")
    except Exception as e:
        print("    Claude no disponible para revisar el clip:", e)
        return None, words
    return data, apply_fixes(words, data.get("fixes"))


def apply_fixes(words, fixes):
    """Put the corrected words in place. If Claude wants to change too much, it is rewriting: keep the original."""
    ok = {}
    for k, v in (fixes.items() if isinstance(fixes, dict) else []):
        if str(k).isdigit() and int(k) < len(words) and isinstance(v, str) and len(v.split()) <= 1:
            ok[int(k)] = v.strip()
    if len(ok) > max(3, 0.35 * len(words)):
        print(f"    demasiadas correcciones ({len(ok)} de {len(words)}): se deja el texto original")
        return words
    return [(s, e, ok.get(i, w)) for i, (s, e, w) in enumerate(words) if ok.get(i, w)]


def ask(prompt, max_tokens=6000, timeout=180):
    """Text answer of Claude: the good model first, the cheap one if it fails."""
    key = os.environ.get("ANTHROPIC_API_KEY", "").strip()
    err = None
    for model in dict.fromkeys([EDITOR_MODEL, MODEL]):
        body = json.dumps({"model": model, "max_tokens": max_tokens,
                           "messages": [{"role": "user", "content": prompt}]}).encode()
        req = urllib.request.Request("https://api.anthropic.com/v1/messages", body, headers={
            "x-api-key": key, "anthropic-version": "2023-06-01", "content-type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                text = "".join(b.get("text", "") for b in json.load(r)["content"] if b.get("type") == "text")
            if text.strip():
                return text
            err = ValueError("respuesta vacía")
        except Exception as e:
            err = e
        print(f"    {model}: {err}")
    raise err


def line(transcript, title, game):
    """A first-person description line for a clip, or '' if nothing clear happens. None if Claude is not available."""
    key = os.environ.get("ANTHROPIC_API_KEY", "").strip()
    if not key or not transcript:
        return None
    prompt = (f"Clip del directo de {game or 'videojuegos'} de TorGames27, titulado «{title}». Lo que se dice:\n<<<\n"
              f"{transcript[:2500]}\n>>>\n{LINE_RULES}\nResponde SOLO un JSON: {{\"line\": \"...\"}}")
    body = json.dumps({"model": MODEL, "max_tokens": 2000, "messages": [{"role": "user", "content": prompt}]}).encode()
    req = urllib.request.Request("https://api.anthropic.com/v1/messages", body, headers={
        "x-api-key": key, "anthropic-version": "2023-06-01", "content-type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            text = "".join(b.get("text", "") for b in json.load(r)["content"] if b.get("type") == "text")
        return (json.loads(re.search(r"\{.*\}", text, re.S).group(0)).get("line") or "").strip()
    except Exception as e:
        print("Claude no disponible para la descripción:", e)
        return None
