"""What you SAY tells us best what happened: a kill, a death, a laugh, a fail.

1. A quick transcription of the whole stream (Whisper 'base', fast) with timestamps.
2. Each second gets points for kill / death / win / laugh / shock words and for bursts of talking.
3. Moments without talking around them are worth less: a clip needs some story.
4. If ANTHROPIC_API_KEY is set, Claude reads the transcript around the best candidates and picks the
   ones that make sense on their own (a kill with its reaction, a joke with its punchline...)."""
import json, os, re, unicodedata, urllib.request
import numpy as np

KEYWORDS = {
    # kills / fights
    4.0: ["lo he matado", "le he matado", "la he matado", "los he matado", "matado", "eliminado", "eliminacion",
          "kill", "le he tumbado", "tumbado", "derribado", "knock", "headshot", "en la cabeza", "le he reventado",
          "reventado", "toma ya", "tomaaa", "a la saca", "fuera", "ahi va", "le he dado", "doble", "triple",
          "victoria", "top 1", "top uno", "he ganado", "hemos ganado", "ganamos", "magistral"],
    # deaths / fails
    3.5: ["me han matado", "me ha matado", "estoy muerto", "me muero", "muerto", "me han tumbado", "me ha tumbado",
          "me han reventado", "me han eliminado", "nooo", "no no no", "no puede ser", "no me jodas", "que hijo de",
          "me cago", "pero que", "que ha pasado", "como que", "por que", "en serio", "manco"],
    # laughs / fun / shock
    3.0: ["jaja", "jeje", "jiji", "xd", "me meo", "me parto", "me descojono", "que risa", "que bueno",
          "madre mia", "dios mio", "hostia", "joder", "ostia", "increible", "flipando", "brutal", "locura",
          "que locura", "que fuerte", "no me lo creo", "que dices", "vamos", "vamoos", "venga", "ole"],
}


def _norm(t):
    t = unicodedata.normalize("NFD", t.lower())
    return "".join(c for c in t if unicodedata.category(c) != "Mn")


def transcribe_stream(audio_path, language="es", model_name="base"):
    """[(start, end, text)] for the whole stream; [] if Whisper is not available."""
    try:
        from faster_whisper import WhisperModel
        m = WhisperModel(model_name, device="cpu", compute_type="int8", cpu_threads=os.cpu_count() or 4)
        segs, _ = m.transcribe(audio_path, language=language, vad_filter=True, beam_size=1,
                               condition_on_previous_text=False,
                               vad_parameters={"min_silence_duration_ms": 400})
        return [(float(s.start), float(s.end), s.text.strip()) for s in segs if s.text.strip()]
    except Exception as e:
        print("Sin transcripción del directo:", e)
        return []


def voice_signal(segments, n_seconds):
    """Points per second from what you say + how much you talk."""
    pts = np.zeros(n_seconds)
    talk = np.zeros(n_seconds)
    for s, e, text in segments:
        t = _norm(text)
        i0, i1 = int(s), min(n_seconds, int(e) + 1)
        if i0 >= n_seconds:
            continue
        words = len(t.split())
        talk[i0:i1] += words / max(1.0, e - s)
        hits = 0.0
        for w, keys in KEYWORDS.items():
            for k in keys:
                hits += w * len(re.findall(r"\b" + re.escape(k), t))
        hits += 1.5 * t.count("!") + 1.0 * t.count("?")
        if hits:
            pts[max(0, i0):i1] += hits
    return pts, talk


def story_factor(talk, n_seconds, before=20, after=12):
    """0.35..1: how much you talk around each second (a moment with no talking has no story)."""
    k = np.ones(before + after)
    around = np.convolve(talk, k, mode="same")
    f = np.clip(around / (np.percentile(around, 75) + 1e-6), 0, 1)
    return 0.35 + 0.65 * f


def context(segments, t0, t1):
    return " ".join(f"[{int(s)}] {x}" for s, e, x in segments if e >= t0 and s <= t1)


def claude_pick(segments, candidates, k, game_at):
    """Let Claude choose the k best self-contained moments among the candidates. Returns peaks or None."""
    key = os.environ.get("ANTHROPIC_API_KEY", "").strip()
    if not key or not segments:
        return None
    blocks = []
    for i, c in enumerate(candidates):
        blocks.append(f"### Candidato {i} (pico en {c} s, juego: {game_at(c) or '?'})\n{context(segments, c - 45, c + 30)}")
    prompt = (
        "Eres editor de clips de TorGames27, streamer español de videojuegos. Abajo tienes candidatos de su directo "
        "con la transcripción de lo que dice ([segundo] texto). Elige los " + str(k) + " mejores para TikTok/Shorts: "
        "kills o jugadas buenas con su reacción, muertes o fails graciosos, momentos de risa, sustos, frases "
        "con gracia. Cada clip tiene que entenderse solo, con algo de historia (qué pasa y su reacción). Descarta "
        "momentos de menús, esperas, charla sin interés o cortes a mitad de una conversación.\n\n"
        + "\n\n".join(blocks) +
        "\n\nResponde SOLO con un JSON: lista de objetos {\"candidato\": n, \"pico\": segundo exacto del momento "
        "clave según la transcripción, \"motivo\": frase corta}, del mejor al peor."
    )
    body = json.dumps({"model": os.environ.get("CLAUDE_MODEL", "claude-haiku-5-5"), "max_tokens": 6000,
                       "messages": [{"role": "user", "content": prompt[:180000]}]}).encode()
    req = urllib.request.Request("https://api.anthropic.com/v1/messages", body, headers={
        "x-api-key": key, "anthropic-version": "2023-06-01", "content-type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=120) as r:
            text = "".join(b.get("text", "") for b in json.load(r)["content"] if b.get("type") == "text")
        picks = json.loads(re.search(r"\[.*\]", text, re.S).group(0))
        out = []
        for p in picks[:k]:
            c = candidates[int(p["candidato"])]
            peak = int(p.get("pico", c))
            peak = peak if abs(peak - c) <= 45 else c
            print(f"  Claude: {peak}s · {p.get('motivo', '')}")
            out.append(peak)
        return out or None
    except Exception as e:
        print("Claude no disponible para elegir momentos:", e)
        return None
