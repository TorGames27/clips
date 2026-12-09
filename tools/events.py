"""Read the game screen to find what really happened: kills, knocks, deaths, wins — and the menus to skip.

Every 2 s of the stream a frame is read with OCR (Tesseract). Fortnite (and most shooters) put big
messages on screen for these events, e.g. "HAS ELIMINADO A …", "DERRIBADO", "HAS QUEDADO EN EL PUESTO
N.º 3", "¡VICTORIA MAGISTRAL!". Lobby, shop and pass screens are marked as menus so no clip is made
of them."""
import glob, os, re, subprocess, unicodedata
from concurrent.futures import ThreadPoolExecutor
import numpy as np

STEP = 3  # seconds between frames

PATTERNS = [  # (kind, points, regex on normalised text)
    ("victoria", 9.0, r"victoria magistral|victory royale|#1\b"),
    ("kill", 7.0, r"has eliminado|eliminaste|you eliminated|torgames\S*\s+(ha\s+)?elimin|torgames\S*\s+(ha\s+)?derrib"),
    ("derribo", 5.0, r"has derribado|derribaste|derribado a |knocked"),
    ("muerte", 6.0, r"has quedado en el puesto|te ha eliminado|eliminado por|te han eliminado|espectando|"
                    r"you placed|eliminated by|has muerto"),
    ("feed", 2.0, r"\bha eliminado a\b|\belimino a\b|\bha derribado a\b|\bderribo a\b"),  # kill feed (mates too)
]
MENU = re.compile(r"tienda|taquilla|pase de batalla|\bmisiones\b|estadisticas de la partida|bonificacion|"
                  r"vestuario|\bjugar\b|obten |recompensas|\bpase\b|niv\.|nivel de cuenta|preparado|"
                  r"buscando partida|emparejamiento|seleccionar|desplegar|ajustes|\bsalir\b|\bobten\b|tesoro|\bpe\b")


def _norm(t):
    t = unicodedata.normalize("NFD", t.lower())
    return "".join(c for c in t if unicodedata.category(c) != "Mn")


def download_lowres(vod_url, out_mp4):
    print("  descargando el vídeo para leer la pantalla…")
    subprocess.run(["yt-dlp", "-q", "--no-warnings", "-f", "best[height<=720]/best", "-o", out_mp4, vod_url],
                   check=True, timeout=7200)


def ocr_timeline(video, tmp):
    """[(second, normalised text)] every STEP seconds."""
    d = os.path.join(tmp, "frames")
    os.makedirs(d, exist_ok=True)
    print("  leyendo la pantalla del juego…")
    # only keyframes are decoded (Twitch puts one every ~2 s): far faster than decoding the whole stream
    subprocess.run(["ffmpeg", "-loglevel", "error", "-skip_frame", "nokey", "-i", video,
                    "-vf", f"fps=1/{STEP},scale=1024:-2",
                    "-q:v", "4", os.path.join(d, "f%06d.jpg")], check=True)
    files = sorted(glob.glob(os.path.join(d, "*.jpg")))
    print(f"  {len(files)} pantallas para leer")

    def read(f):
        r = subprocess.run(["tesseract", f, "-", "-l", "spa+eng", "--psm", "11"], capture_output=True, text=True,
                           timeout=30, env={**os.environ, "OMP_THREAD_LIMIT": "1"})
        os.remove(f)
        return _norm(" ".join(r.stdout.split()))

    with ThreadPoolExecutor(max_workers=os.cpu_count() or 4) as ex:
        texts = list(ex.map(read, files))
    return [((i + 0.5) * STEP, t) for i, t in enumerate(texts)]


def detect(timeline, n_seconds):
    """Returns (points per second, menu mask per second, list of events)."""
    pts = np.zeros(n_seconds)
    menu = np.zeros(n_seconds, dtype=bool)
    events, last = [], {}
    for t, text in timeline:
        i = int(t)
        if i >= n_seconds:
            break
        is_menu = len(MENU.findall(text)) >= 2 and not re.search(r"has quedado en el puesto|victoria", text)
        if is_menu:
            menu[max(0, i - STEP): i + STEP] = True
            continue
        for kind, p, rx in PATTERNS:
            if re.search(rx, text):
                if t - last.get(kind, -99) > 8:  # a message stays on screen a few seconds: count it once
                    peak = t - 3 if kind == "muerte" else t - 1  # the action happens just before the message
                    events.append((round(peak), kind))
                    pts[max(0, int(peak) - 2): int(peak) + 3] += p
                last[kind] = t
                break
    return pts, menu, events


def check_candidates(vod_url, candidates, tmp, before=30, after=20, fps=0.75):
    """Read the game screen only around each candidate (not the whole stream).
    Returns {peak: (points, kind or '', menu_fraction, refined_peak)}."""
    import time
    import twitch
    url = twitch.stream_url(vod_url, 720)
    deadline = time.time() + 20 * 60  # never more than 20 min on this step

    def one(i_c):
        i, c = i_c
        seg = os.path.join(tmp, f"chk{i}.mp4")
        d = os.path.join(tmp, f"chk{i}")
        os.makedirs(d, exist_ok=True)
        if time.time() > deadline:
            return c, None
        try:  # frames straight from the stream, only around this moment
            subprocess.run(["ffmpeg", "-nostdin", "-loglevel", "error", "-ss", f"{max(0, c - before)}", "-i", url,
                            "-t", f"{before + after}", "-vf", f"fps={fps},scale=1024:-2", "-q:v", "4",
                            os.path.join(d, "f%04d.jpg")], check=True, timeout=240)
        except Exception as e:
            print(f"  (sin pantalla en {c}s: {str(e)[:80]})")
            return c, None
        tl = []
        env = {**os.environ, "OMP_THREAD_LIMIT": "1"}
        for j, f in enumerate(sorted(glob.glob(os.path.join(d, "*.jpg")))):
            try:
                r = subprocess.run(["tesseract", f, "-", "-l", "spa+eng", "--psm", "11"], capture_output=True,
                                   text=True, timeout=30, env=env)
                txt = r.stdout
            except Exception:
                txt = ""
            tl.append((max(0, c - before) + (j + 0.5) / fps, _norm(" ".join(txt.split()))))
        for f in glob.glob(os.path.join(d, "*")) + [seg]:
            try:
                os.remove(f)
            except OSError:
                pass
        n = int(c + after + 5)
        pts, menu, evs = detect(tl, n)
        lo = max(0, c - before)
        menu_frac = float(menu[lo:n].mean()) if n > lo else 0.0
        best = max(evs, key=lambda e: dict((k, p) for k, p, _ in PATTERNS)[e[1]], default=None)
        p = sum(dict((k, pp) for k, pp, _ in PATTERNS)[k] for _, k in evs)
        return c, (p, best[1] if best else "", menu_frac, best[0] if best else c)

    from concurrent.futures import as_completed
    out = {}
    t0 = time.time()
    with ThreadPoolExecutor(max_workers=4) as ex:
        futs = [ex.submit(one, ic) for ic in enumerate(candidates)]
        for i, fu in enumerate(as_completed(futs)):
            c, r = fu.result()
            if r:
                out[c] = r
            print(f"  pantalla revisada {i + 1}/{len(candidates)} ({c}s: {r[1] if r and r[1] else '-'}) "
                  f"{int(time.time() - t0)} s")
    return out
