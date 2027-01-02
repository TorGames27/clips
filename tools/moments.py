"""What you SAY tells us best what happened: a kill, a death, a laugh, a fail.

1. A quick transcription of the whole stream (Whisper 'base', fast) with timestamps.
2. Each second gets points for kill / death / win / laugh / shock words and for bursts of talking.
3. Moments without talking around them are worth less: a clip needs some story.
4. If ANTHROPIC_API_KEY is set, Claude reads the transcript around the best candidates and picks the
   ones that make sense on their own (a kill with its reaction, a joke with its punchline...)."""
import json, os, re, unicodedata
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
        import audio
        m = WhisperModel(model_name, device="cpu", compute_type="int8", cpu_threads=os.cpu_count() or 4)
        segs, _ = m.transcribe(audio.decode_16k(audio_path), language=language, vad_filter=True, beam_size=1,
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


def claude_scan(segments, secs, k, game_at, screen=(), old=(), chunk=3000):
    """Claude reads the WHOLE stream, in blocks of 50 min, and marks every moment that can be a clip, with where its
    story starts and ends. screen: [(second, event)] read on the game screen. old: spans already published.
    Returns up to k dicts (peak, before, after, score, event, why), best first; None if Claude is not available."""
    if not os.environ.get("ANTHROPIC_API_KEY", "").strip() or not segments:
        return None
    import meta
    lines = [(s, f"[{int(s)}] {x}") for s, _, x in segments] + [(t, f"[{int(t)}] (EN PANTALLA: {e})") for t, e in screen]
    lines.sort(key=lambda x: x[0])
    found, answered = [], 0
    for t0 in range(0, max(1, int(secs)), chunk):
        part = [x for s, x in lines if t0 - 60 <= s < t0 + chunk + 60]
        if len(part) < 5:
            continue
        prompt = (
            "Eres editor de clips de TorGames27, streamer español que juega con amigos. Juego: "
            f"{game_at(t0 + chunk / 2) or 'videojuego'}. Esta es la transcripción automática de un tramo de su directo "
            "([segundo] texto; hablan varios y hay palabras mal oídas: usa el contexto).\n\n" + "\n".join(part) +
            "\n\nBusca TODOS los momentos que puedan ser un TikTok/Short: una jugada, caza, victoria o muerte con su "
            "reacción, un fallo tonto, un susto, risas, un pique o vacile entre amigos, una queja graciosa, una "
            "historia o una burrada con gracia. No hace falta que sea espectacular: basta con que tenga algo de gracia "
            "o tensión y se pueda seguir. Lo normal es sacar entre 4 y 8 por tramo; menos si de verdad no hay. No "
            "valen menús, esperas, problemas técnicos ni datos o temas personales (trabajo, dinero, salud).\n"
            "Para cada uno: inicio (segundo donde empieza lo necesario para entenderlo), pico (segundo del golpe o "
            "remate) y fin (cuando acaba la reacción). Entre inicio y fin, de 15 a 55 segundos, sin dejar fuera "
            "el remate. nota de 1 a 10 (5 = publicable, 8 = muy bueno).\n"
            "Responde SOLO con un JSON: [{\"inicio\": s, \"pico\": s, \"fin\": s, \"nota\": n, \"motivo\": \"qué pasa y "
            "por qué tiene gracia, en una frase\"}]"
        )
        try:
            picks = json.loads(re.search(r"\[\s*(\{.*\})?\s*\]", meta.ask(prompt, 8000), re.S).group(0))
            answered += 1
        except Exception as e:
            print(f"  tramo {t0 // 60} min sin leer: {e}")
            continue
        print(f"  tramo {t0 // 60}-{min(secs, t0 + chunk) // 60} min: {len(picks)} momentos")
        for p in picks:
            try:
                a, pk, b, n = (float(p[x]) for x in ("inicio", "pico", "fin", "nota"))
            except (KeyError, TypeError, ValueError):
                continue
            if not a <= pk <= b or not 0 <= pk < secs or n < 5:
                continue
            near = [e for t, e in screen if abs(t - pk) <= 12]
            found.append({"peak": int(pk), "before": min(40, max(8, pk - a)), "after": min(30, max(7, b - pk + 1)),
                          "score": n, "event": near[0] if near else "", "why": str(p.get("motivo", ""))})
    if not answered:
        return None
    out = []
    for c in sorted(found, key=lambda c: -c["score"]):
        a, b = c["peak"] - c["before"], c["peak"] + c["after"]
        if any(a < y and x < b for x, y in old) or any(a < o["peak"] + o["after"] and o["peak"] - o["before"] < b for o in out):
            continue
        out.append(c)
    return out[:k]


def claude_pick(segments, candidates, k, game_at):
    """Claude chooses UP TO k self-contained moments among the candidates (dicts with peak and event).
    Returns [(peak, candidate)], [] if nothing is worth it, or None if Claude is not available."""
    if not os.environ.get("ANTHROPIC_API_KEY", "").strip() or not segments or not candidates:
        return None
    import meta
    blocks = []
    for i, c in enumerate(candidates):
        p = c["peak"]
        blocks.append(f"### Candidato {i} (pico en {p} s, juego: {game_at(p) or '?'}, en pantalla: "
                      f"{c.get('event') or 'nada claro'})\n{context(segments, p - 45, p + 30)}")
    prompt = (
        "Eres editor de clips de TorGames27, streamer español de videojuegos. Abajo tienes candidatos de su directo "
        "con la transcripción automática de lo que se dice ([segundo] texto; puede tener fallos). Elige los que de "
        f"verdad funcionarían en TikTok/Shorts, COMO MUCHO {k}. No hay mínimo: si solo valen 2, devuelve 2; si no "
        "vale ninguno, devuelve []. Valen: kills o jugadas con su reacción, muertes o fallos graciosos, risas, "
        "sustos, piques entre amigos y frases con remate. Tiene que entenderlo alguien que no conoce el canal. No "
        "valen: menús, tienda, esperas, charla de trabajo o temas personales, frases sueltas sin relación, ni "
        "momentos cuyo texto no se entiende.\n\n"
        + "\n\n".join(blocks)[:180000] +
        "\n\nResponde SOLO con un JSON: lista de objetos {\"candidato\": n, \"pico\": segundo exacto de la jugada o "
        "del remate, \"motivo\": frase corta}, del mejor al peor."
    )
    try:
        picks = json.loads(re.search(r"\[.*\]", meta.ask(prompt, 8000), re.S).group(0))
        out = []
        for p in picks:
            i = int(p["candidato"])
            if not 0 <= i < len(candidates):
                continue
            c = candidates[i]
            peak = int(p.get("pico") or c["peak"])
            peak = peak if abs(peak - c["peak"]) <= 45 else c["peak"]
            if any(abs(peak - q) < 45 for q, _ in out):
                continue  # same moment twice
            print(f"  Claude: {peak}s · {p.get('motivo', '')}")
            out.append((peak, c))
            if len(out) >= k:
                break
        return out
    except Exception as e:
        print("Claude no disponible para elegir momentos:", e)
        return None
