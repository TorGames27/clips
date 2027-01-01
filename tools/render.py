"""Turn a 16:9 gameplay segment into a 1080x1920 Short/TikTok with burned-in subtitles."""
import os, subprocess

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FONTS = os.path.join(ROOT, "fonts")
FONT_BLACK = os.path.join(FONTS, "Inter-Black.otf")
FONT_BOLD = os.path.join(FONTS, "Inter-Bold.otf")
YELLOW_ASS = "&H3FD2FF&"  # #FFD23F in ASS (BGR)

_MODEL = None


def normalize(src, out):
    """Re-time the segment so it starts at 0 s, keeping audio and video in sync.
    Twitch segments often start at 1-2 s (or audio and video at different times); without this the
    subtitles, timed on the audio, drift from the picture."""
    probe = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "stream=codec_type,start_time",
                            "-of", "csv=p=0", src], capture_output=True, text=True).stdout.strip().replace("\n", " | ")
    print("    tiempos de inicio del tramo:", probe)
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", src,
                    "-vf", "fps=30", "-af", "aresample=async=1:first_pts=0",
                    "-c:v", "libx264", "-preset", "veryfast", "-crf", "18", "-c:a", "aac", "-b:a", "192k",
                    "-ar", "48000", out], check=True)


GAMING_PROMPT = ("Directo de {game} en español de España, TorGames27 jugando con sus amigos Pablo y Juanlu. "
                 "Hostia, tío, me han matado, le he dado, está tocado, vente, cúbreme.")


def transcribe(media, language="es", model_name="medium", vad=True, game=""):
    """Word timestamps [(start, end, word)] with faster-whisper; [] if it is not available."""
    global _MODEL
    try:
        from faster_whisper import WhisperModel
        import audio
        if _MODEL is None:
            _MODEL = WhisperModel(model_name, device="cpu", compute_type="int8", cpu_threads=os.cpu_count() or 4)
        segs, _ = _MODEL.transcribe(audio.decode_16k(media), language=language, word_timestamps=True, vad_filter=vad,
                                    beam_size=5, condition_on_previous_text=False,
                                    initial_prompt=GAMING_PROMPT.format(game=game or "videojuegos"),
                                    hallucination_silence_threshold=2.0,
                                    vad_parameters={"min_silence_duration_ms": 300})
        words = []
        for s in segs:
            if s.compression_ratio > 2.6 or (s.no_speech_prob > 0.7 and s.avg_logprob < -0.8) or s.avg_logprob < -1.3:
                continue  # noise or a loop: better no subtitle than an invented one
            for w in (s.words or []):
                t = w.word.strip()
                if t and w.probability >= 0.12:
                    words.append((float(w.start), float(w.end), t))
        return words
    except Exception as e:
        print("Sin subtítulos:", e)
        return []


def _ts(t):
    t = max(0.0, t)
    return f"{int(t // 3600)}:{int(t % 3600 // 60):02d}:{t % 60:05.2f}"


def _esc(s):
    return s.replace("\\", "").replace("{", "(").replace("}", ")")


def _clean_timings(words):
    """Whisper sometimes stretches a word over a pause (a word "lasting" 5 s). Shorten those so the
    subtitle appears when the word is actually said, and keep words in order without overlaps."""
    out = []
    for s, e, w in words:
        if e - s > 1.2:
            s = e - 0.7
        if out and s < out[-1][1]:
            s = out[-1][1]
        out.append((s, max(e, s + 0.12), w))
    return out


def _phrases(words, max_words=3, max_gap=0.6):
    """Group words into short lines, breaking at pauses and at the end of sentences."""
    groups, cur = [], []
    for i, (s, e, w) in enumerate(words):
        if cur and (len(cur) >= max_words or s - cur[-1][1] > max_gap or cur[-1][2][-1:] in ".?!…"):
            groups.append(cur)
            cur = []
        cur.append((s, e, w))
    if cur:
        groups.append(cur)
    return groups


def write_ass(words, path, chunk=3):
    head = (
        "[Script Info]\nScriptType: v4.00+\nPlayResX: 1080\nPlayResY: 1920\nWrapStyle: 0\n\n"
        "[V4+ Styles]\nFormat: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, "
        "Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, "
        "Alignment, MarginL, MarginR, MarginV, Encoding\n"
        "Style: Sub,Inter Black,76,&H00FFFFFF,&H00FFFFFF,&H00000000,&H64000000,0,0,0,0,100,100,0,0,1,7,3,2,90,90,440,1\n\n"
        "[Events]\nFormat: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
    )
    lines = []
    groups = _phrases(_clean_timings(words), chunk)
    for gi, group in enumerate(groups):
        next_start = groups[gi + 1][0][0] if gi + 1 < len(groups) else 1e9
        for j, (s, e, _) in enumerate(group):
            # highlight this word until the next one starts, but never past a pause or into the next line
            end = min(group[j + 1][0], e + 0.25) if j + 1 < len(group) else min(e + 0.3, next_start)
            text = " ".join(("{\\c" + YELLOW_ASS + "}" + _esc(w.upper()) + "{\\c&HFFFFFF&}") if k == j
                            else _esc(w.upper()) for k, (_, _, w) in enumerate(group))
            lines.append(f"Dialogue: 0,{_ts(s)},{_ts(max(end, s + 0.1))},Sub,,0,0,0,,{text}")
    open(path, "w", encoding="utf-8").write(head + "\n".join(lines) + "\n")


def _dt(text):
    return text.replace("\\", "").replace(":", "\\:").replace("'", "’").replace("%", "\\%")


def zoom_centers(src, start, times, W=1080, H=810):
    """Where the action is at each zoom time: the area of the picture that changes the most
    (shots, explosions, the enemy moving), slightly pulled towards the crosshair. Returns [(t, cx, cy)]."""
    import numpy as np
    out = []
    w, h = 120, 90
    for t in times:
        frames = []
        for dt_ in (-0.35, 0.0, 0.35):
            raw = subprocess.run(["ffmpeg", "-nostdin", "-loglevel", "error", "-ss", f"{max(0, start + t + dt_):.2f}",
                                  "-i", src, "-frames:v", "1", "-vf",
                                  f"crop=min(iw\\,ih*4/3):ih,scale={w}:{h},format=gray", "-f", "rawvideo", "-"],
                                 capture_output=True).stdout
            if len(raw) == w * h:
                frames.append(np.frombuffer(raw, np.uint8).astype(np.float32))
        if len(frames) < 3:
            out.append((t, W / 2, H / 2))
            continue
        f = [x.reshape(h, w) for x in frames]
        diff = np.abs(f[1] - f[0]) + np.abs(f[2] - f[1])
        diff[:8, :] = 0
        diff[-12:, :] = 0  # HUD at the top and bottom
        k = 30  # window ~ a quarter of the picture
        c = np.cumsum(np.cumsum(np.pad(diff, ((1, 0), (1, 0))), 0), 1)
        box = c[k:, k:] - c[:-k, k:] - c[k:, :-k] + c[:-k, :-k]
        yy, xx = np.mgrid[0:box.shape[0], 0:box.shape[1]]
        cy0, cx0 = (box.shape[0] - 1) / 2, (box.shape[1] - 1) / 2
        weight = 1 - 0.35 * (((yy - cy0) / cy0) ** 2 + ((xx - cx0) / cx0) ** 2) / 2  # prefer the centre a bit
        if box.max() <= 0:
            out.append((t, W / 2, H / 2))
            continue
        y, x = np.unravel_index(np.argmax(box * weight), box.shape)
        cx, cy = (x + k / 2) / w * W, (y + k / 2) / h * H
        cx = W / 2 + 0.85 * (cx - W / 2)  # not right at the edge
        cy = H / 2 + 0.85 * (cy - H / 2)
        out.append((t, round(cx), round(cy)))
    return out


def zoom_xy(centers, axis, fps=30, ramp=0.25, hold=1.4):
    """zoompan x or y expression that frames each zoom on its own centre."""
    size = "iw" if axis == "x" else "ih"
    expr = f"{size}/2-({size}/zoom/2)"
    for t, cx, cy in reversed(centers):
        c = cx if axis == "x" else cy
        expr = (f"if(between(in/{fps},{t - ramp - 0.05:.2f},{t + hold + ramp + 0.05:.2f}),"
                f"clip({c}-({size}/zoom/2),0,{size}-{size}/zoom),{expr})")
    return expr


def zoom_expr(times, fps=30, amount=0.32, ramp=0.25, hold=1.4):
    """zoompan zoom expression: quick punch-in at each time, hold, then back out."""
    if not times:
        return "1"
    terms = []
    for t in times:
        a, b = t - ramp, t + hold
        terms.append(f"clip((in/{fps}-{a:.2f})/{ramp},0,1)*clip(({b + ramp:.2f}-in/{fps})/{ramp},0,1)")
    return f"1+{amount}*min(1,{'+'.join(terms)})"


def render_vertical(src, out_mp4, game="", ass_path=None, start=0.0, end=None, voice=None, game_audio=None,
                    zooms=None, centers=None):
    """Blurred full-screen background + centred gameplay + header + subtitles, voice in front of the game."""
    import audio
    header = _dt((game or "DIRECTO").upper()[:28])
    vf = (
        "[0:v]scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920,"
        "gblur=sigma=28,eq=brightness=-0.22:saturation=1.2[bg];"
        "[0:v]crop=min(iw\\,ih*4/3):ih,scale=1080:810:force_original_aspect_ratio=decrease,"
        "pad=1080:810:(ow-iw)/2:(oh-ih)/2:color=black,"
        f"zoompan=z='{zoom_expr(zooms or [])}':d=1:x='{zoom_xy(centers or [], 'x')}':y='{zoom_xy(centers or [], 'y')}'"
        ":s=1080x810:fps=30[fg];"
        "[bg][fg]overlay=0:420,"
        f"drawtext=fontfile='{FONT_BLACK}':text='{header}':fontsize=64:fontcolor=white:"
        "borderw=6:bordercolor=black@0.85:x=(w-text_w)/2:y=230,"
        f"drawtext=fontfile='{FONT_BOLD}':text='twitch.tv/TorGames27':fontsize=40:fontcolor=0x2EE6D6:"
        "borderw=4:bordercolor=black@0.85:x=(w-text_w)/2:y=320"
    )
    if ass_path and os.path.getsize(ass_path) > 0:
        vf += f",subtitles='{ass_path}':fontsdir='{FONTS}'"
    vf += "[v];"
    stems = bool(voice and game_audio)
    vf += audio.mix_filter(stems)
    cut = ["-ss", f"{start:.2f}"] + (["-to", f"{end:.2f}"] if end else [])
    inputs = cut + ["-i", src]
    if stems:
        inputs += cut + ["-i", voice] + cut + ["-i", game_audio]
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", *inputs, "-filter_complex", vf, "-map", "[v]",
                    "-map", "[a]", "-r", "30", "-c:v", "libx264", "-preset", "veryfast", "-crf", "24",
                    "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "160k", "-ar", "48000", "-shortest",
                    "-movflags", "+faststart", out_mp4], check=True)
