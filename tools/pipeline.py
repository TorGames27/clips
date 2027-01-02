"""TorGames27 clips pipeline.

  python tools/pipeline.py process   # new finished Twitch VOD -> vertical clips in clips/
  python tools/pipeline.py queue     # tops up the Buffer queues (TikTok + YouTube) from the pending clips
  python tools/pipeline.py local VIDEO.mp4   # test: clips from a video on disk (no Twitch, no Buffer)
"""
import datetime as dt, json, os, subprocess, sys, tempfile

# ffmpeg & co. must never wait on the terminal: in GitHub Actions several ffmpeg at once reading stdin hang forever
_run = subprocess.run


def _run_no_stdin(*a, **k):
    if "stdin" not in k and "input" not in k:
        k["stdin"] = subprocess.DEVNULL
    return _run(*a, **k)


subprocess.run = _run_no_stdin

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import cover, events, highlights, meta, moments, render  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ONLY_VOD = None  # when set, queue() only touches this stream's clips (parallel jobs)
CFG = json.load(open(os.path.join(ROOT, "config.json"), encoding="utf-8"))
STATE_PATH = os.path.join(ROOT, "state", "state.json")
CLIPS_DIR = os.path.join(ROOT, "clips")


VODS_DIR = os.path.join(ROOT, "state", "vods")


def vod_of(file):
    parts = file.split("#")[0].split("-")
    return parts[3] if len(parts) >= 5 else "otros"


def load_state():
    """One file per stream (state/vods/<id>.json), so several streams can be processed at the same time."""
    s = {"processed_vods": [], "pending": [], "queued": []}
    if os.path.exists(STATE_PATH):
        old = json.load(open(STATE_PATH, encoding="utf-8"))
        for k in s:
            s[k] += old.get(k, [])
    if os.path.isdir(VODS_DIR):
        for f in sorted(os.listdir(VODS_DIR)):
            if f.endswith(".json"):
                d = json.load(open(os.path.join(VODS_DIR, f), encoding="utf-8"))
                s["pending"] += d.get("pending", [])
                s["queued"] += d.get("queued", [])
                if d.get("processed"):
                    s["processed_vods"].append(f[:-5])
    s["processed_vods"] = list(dict.fromkeys(s["processed_vods"]))
    return s


def save_state(s):
    os.makedirs(VODS_DIR, exist_ok=True)
    per = {}
    for k in ("pending", "queued"):
        for c in s[k]:
            per.setdefault(vod_of(c["file"]), {"processed": False, "pending": [], "queued": []})[k].append(c)
    for v in s["processed_vods"]:
        per.setdefault(v, {"processed": False, "pending": [], "queued": []})["processed"] = True
    for f in os.listdir(VODS_DIR):  # streams that were reset
        if f.endswith(".json") and f[:-5] not in per:
            os.remove(os.path.join(VODS_DIR, f))
    for v, d in per.items():
        path = os.path.join(VODS_DIR, f"{v}.json")
        txt = json.dumps(d, ensure_ascii=False, indent=1)
        if not os.path.exists(path) or open(path, encoding="utf-8").read() != txt:  # untouched files stay as they are
            open(path, "w", encoding="utf-8").write(txt)
    empty = json.dumps({"processed_vods": [], "pending": [], "queued": [],
                        "nota": "El estado está en state/vods/<id del directo>.json"}, ensure_ascii=False, indent=1)
    if not os.path.exists(STATE_PATH) or open(STATE_PATH, encoding="utf-8").read() != empty:
        open(STATE_PATH, "w", encoding="utf-8").write(empty)


def now():
    return dt.datetime.now(dt.timezone.utc)


def make_clips(windows, get_segment, game, prefix, tmp, on_clip=None):
    """Render each window; returns the list of pending entries. game: a name or a function peak -> name."""
    import audio, cuts
    made = []
    yt_n = max(1, round(len(windows) * CFG.get("youtube_share", 0.5)))
    done = {c["file"] for c in load_state()["pending"] + load_state()["queued"]}
    for n, w in enumerate(windows, 1):
        g = game(w["peak"]) if callable(game) else game
        if f"{prefix}-{n:02d}.mp4" in done:
            print(f"  · {prefix}-{n:02d}.mp4 ya estaba hecho")
            continue
        try:
            # 1. a wide window around the peak, so we can choose good cut points afterwards
            w0 = max(0, w["peak"] - CFG["window_before_s"])
            w1 = w["peak"] + CFG["window_after_s"]
            raw, seg = os.path.join(tmp, f"raw{n}.mp4"), os.path.join(tmp, f"seg{n}.mp4")
            get_segment(w0, w1, raw)
            render.normalize(raw, seg)
            # 2. voice / game split (voice first) and transcription of the clean voice
            wav = os.path.join(tmp, f"seg{n}.wav")
            audio.extract_wav(seg, wav)
            voice, game_audio = audio.separate(wav, os.path.join(tmp, f"sep{n}"))
            print("    voz separada del juego" if voice else "    sin separar: filtro de voz")
            words = render.transcribe(voice or seg, CFG["language"], CFG["whisper_model"], game=g)
            if voice and len(words) < 4:  # quiet voice track: try the full audio
                alt = render.transcribe(seg, CFG["language"], CFG["whisper_model"], vad=False, game=g)
                if len(alt) > len(words):
                    words = alt
            # 3. cut points that respect sentences and the action
            loud = audio.loudness_10hz(wav)
            total = len(loud) / 10
            peak = w["peak"] - w0
            cs, ce = cuts.choose(words, loud, peak, total, w.get("before_s", CFG["clip_before_s"]),
                                 w.get("after_s", CFG["clip_after_s"]))
            # a word that starts inside the clip is always shown, even if it ends right at the cut
            clip_words = [(max(0.0, s - cs), min(e, ce) - cs, t) for s, e, t in words if cs - 0.05 <= s < ce - 0.1]
            # 4. last filter, on the exact words of the clip and before spending time on the video
            verdict = None
            if os.environ.get("ANTHROPIC_API_KEY"):
                if len(clip_words) < 6:
                    print(f"  ✘ clip {n} descartado: casi no se habla")
                    continue
                verdict, clip_words = meta.edit(clip_words, g, w.get("event", ""), w.get("before", ""),
                                                w.get("why", ""))
                if verdict is None and w.get("event") not in ("kill", "derribo", "victoria", "muerte"):
                    print(f"  ✘ clip {n} descartado: sin revisar y sin jugada en pantalla")
                    continue
                if verdict and not verdict["keep"]:
                    print(f"  ✘ clip {n} descartado: {verdict.get('motivo', '')}")
                    continue
            ass = os.path.join(tmp, f"seg{n}.ass")
            render.write_ass(clip_words, ass)
            name = f"{prefix}-{n:02d}.mp4"
            # zooms: the key moment, plus your loudest reactions (laughs, shouts) spaced out
            zooms = [peak - cs]
            for s0, e0, t0 in clip_words:
                tn = moments._norm(t0)
                if (any(k in tn for k in ("jaja", "jeje", "hostia", "madre", "toma", "vamos", "noo", "dios", "joder"))
                        and all(abs(s0 - z) > 4 for z in zooms) and 0.8 < s0 < (ce - cs) - 1.5):
                    zooms.append(s0)
                if len(zooms) >= 3:
                    break
            zooms = [z for z in zooms if z > 0.8]
            centers = render.zoom_centers(seg, cs, zooms)
            render.render_vertical(seg, os.path.join(CLIPS_DIR, name), g, ass, cs, ce, voice, game_audio, zooms,
                                   centers)
            if verdict:
                tags = list(dict.fromkeys(t for t in [meta._tag(g)] + CFG["base_hashtags"] if t))
                line = str(verdict.get("line") or "").strip()
                m = {"title": str(verdict["title"]).strip()[:95], "caption": f"{line} {' '.join(tags)}".strip(),
                     "hashtags": tags, "ai": True, "line": line, "reviewed": True}
            else:
                m = meta.make(" ".join(x[2] for x in clip_words), g, CFG["base_hashtags"], n, prefix,
                              w.get("event", ""))
            cover.add_cover(os.path.join(CLIPS_DIR, name), cover.cover_text(m["title"], w.get("event", ""), m.get("ai")),
                            g, peak - cs)
            targets = ["tiktok", "youtube"] if n <= yt_n else ["tiktok"]
            made.append({"file": name, "score": round(w["score"], 2), "start": round(w0 + cs, 1),
                         "end": round(w0 + ce, 1), "game": g, **m, "targets": targets,
                         "transcript": " ".join(x[2] for x in clip_words)[:600], "peak_rel": round(peak - cs, 1),
                         "cover": True, "cover_v": cover.COVER_V, "cover_posts": True, "event": w.get("event", ""),
                         "title_v": meta.TITLE_V, "line_v": meta.LINE_V, "created_at": now().isoformat()})
            if on_clip:
                on_clip(made[-1])
            print(f"  ✔ {name}  [{w0 + cs:.0f}s-{w0 + ce:.0f}s, {ce - cs:.0f} s]  {'+'.join(targets)}  {m['title']}")
        except Exception as e:
            print(f"  ✘ clip {n}: {e}")
    return made


def pending_vods():
    import twitch
    state = load_state()
    hx = twitch.Helix()
    user = hx.user(CFG["twitch_login"])
    archives = hx.archives(user["id"])
    if hx.is_live(user["id"]) and archives:
        print(f"En directo ahora mismo: el directo actual ({archives[0]['id']}) se hará cuando acabe.")
        archives = archives[1:]
    todo = [v for v in archives if v["id"] not in state["processed_vods"]]
    print(f"Directos guardados en Twitch: {len(archives)} · pendientes de sacar clips: {len(todo)}")
    return hx, user, todo


def plan():
    """Which streams to process now; each one becomes a parallel job."""
    _, _, todo = pending_vods()
    ids = [v["id"] for v in todo][: CFG.get("parallel_streams", 8)]
    print("A procesar en paralelo:", ids)
    if os.environ.get("GITHUB_OUTPUT"):
        with open(os.environ["GITHUB_OUTPUT"], "a") as f:
            f.write(f"vods={json.dumps(ids)}\n")


def process(vod_id=None):
    import twitch
    hx, user, todo = pending_vods()
    if vod_id:
        todo = [v for v in todo if v["id"] == str(vod_id)]
    if not todo:
        print("No hay VODs nuevos.")
        return
    vod = todo[-1]
    global ONLY_VOD
    ONLY_VOD = vod["id"]
    secs = twitch.duration_s(vod["duration"])
    print(f"VOD {vod['id']} «{vod['title']}» ({secs // 60} min)")
    games = twitch.vod_games(vod["id"])
    print("Juegos:", ", ".join(sorted({x[2] for x in games})) or "desconocido")
    with tempfile.TemporaryDirectory() as tmp:
        audio = os.path.join(tmp, "audio.m4a")
        twitch.download_audio(vod["url"], audio)
        loud = highlights.audio_loudness(audio, secs)
        chat = twitch.chat_offsets(vod["id"], os.path.join(tmp, "chat.json"))
        start = dt.datetime.fromisoformat(vod["created_at"].replace("Z", "+00:00"))
        end = start + dt.timedelta(seconds=secs)
        vclips = hx.clips_between(user["id"], start.isoformat().replace("+00:00", "Z"),
                                  end.isoformat().replace("+00:00", "Z"))
        offsets = [c["vod_offset"] for c in vclips if c.get("video_id") == vod["id"] and c.get("vod_offset") is not None]
        print(f"Chat: {len(chat)} mensajes · clips de viewers: {len(offsets)}")
        segments = moments.transcribe_stream(audio, CFG["language"], CFG.get("scan_model", "base"))
        print(f"Transcripción rápida: {len(segments)} frases")
        if not segments and secs > 600:  # never mark a stream as done without having understood it
            raise SystemExit("No se ha podido transcribir el directo: no se marca como hecho y se reintentará.")
        voice_pts, talk = moments.voice_signal(segments, secs)
        # 1. candidates from what you say, the audio and the chat (fast, whole stream)
        score = highlights.score_timeline(secs, chat, loud, offsets, voice_pts, moments.story_factor(talk, secs))
        pool = highlights.pick(score, CFG.get("candidates", 40), CFG["clip_before_s"], CFG["clip_after_s"],
                               60, CFG["skip_start_s"], CFG.get("skip_end_s", 0))
        # moments already published from this stream are not candidates again
        old = [(c.get("start", 0), c.get("end", 0)) for c in load_state()["queued"]
               if vod_of(c["file"]) == vod["id"] and c.get("queued_on")]
        pool = [c for c in pool if not any(a - 5 <= c["peak"] <= b + 5 for a, b in old)]
        # 2. read the game screen only around those candidates: kills, deaths, wins, menus
        fortnite = any("fortnite" in x[2].lower() for x in games)  # the on-screen messages we can read are Fortnite's
        try:
            if fortnite:
                print(f"Revisando la pantalla en {len(pool)} momentos candidatos…")
            chk = events.check_candidates(vod["url"], [c["peak"] for c in pool], tmp) if fortnite else {}
        except Exception as e:
            print("Sin lectura de pantalla:", e)
            chk = {}
        kinds = {}
        allc = []
        for c in pool:
            p, kind, menu_frac, peak = chk.get(c["peak"], (0, "", 0.0, c["peak"]))
            if menu_frac > 0.4:
                continue  # lobby, shop, pass: no clip
            if kind:
                kinds[kind] = kinds.get(kind, 0) + 1
            sc = c["score"] + p
            if not kind:  # nothing happened on screen: only worth it if you laugh or react strongly
                lo, hi = max(0, int(peak) - 10), int(peak) + 8
                hype = float(voice_pts[lo:hi].sum())
                laugh = any(k in moments._norm(x) for _, _, x in segments if lo - 2 <= _ <= hi
                            for k in ("jaja", "jeje", "me meo", "me parto", "que risa"))
                if laugh:
                    kind = "risa"
                    sc += 2.0
                elif hype < 6:
                    sc -= 2.0
            allc.append({**c, "peak": int(peak), "score": sc, "event": kind})
        print("En pantalla:", ", ".join(f"{v} {k}" for k, v in kinds.items()) or "nada",
              f"· {len(pool) - len(allc)} candidatos descartados por ser menús")
        allc.sort(key=lambda c: -c["score"])
        good = [c for c in allc if c["score"] >= CFG["min_score"]]
        k = max(CFG["min_clips_per_stream"], min(len(good), CFG["max_clips_per_stream"]))
        k = min(k, len(allc))
        print(f"Momentos destacados: {len(good)} por encima del listón -> {k} clips")
        cands = allc
        evs = [(c["peak"], c["event"]) for c in allc if c["event"]]
        # Claude reads the whole stream; the points above are only the plan B
        scan = moments.claude_scan(segments, secs, CFG["max_clips_per_stream"], lambda t: twitch.game_at(games, t),
                                   evs, old)
        picks = None if scan is not None else moments.claude_pick(segments, cands, min(len(cands), CFG["max_clips_per_stream"]),
                                    lambda t: twitch.game_at(games, t))
        if scan is not None:
            wins = [{**c, "before_s": c["before"], "after_s": c["after"]} for c in scan]
            print(f"Claude ha leído el directo entero: {len(wins)} momentos elegidos")
        elif picks is not None:  # an empty list is a valid answer: nothing worth a clip
            wins = [{**c, "peak": p} for p, c in picks
                    if not any(a - 5 <= p <= b + 5 for a, b in old)]
        else:
            wins = sorted(cands[:k], key=lambda c: c["peak"])  # in stream order: the story of the stream
        for w in wins:
            near = [k for t, k in evs if abs(t - w["peak"]) <= 12]
            w["event"] = near[0] if near else ""
            w["before"] = " ".join(x for s, e, x in segments if w["peak"] - 75 <= s < w["peak"] - 28)
            print(f"  momento {w['peak']}s [{w['event'] or 'voz'}] (puntos {w['score']:.1f}) {w.get('why', '')} :: {moments.context(segments, w['peak'] - 8, w['peak'] + 6)[:220]}")
        made = make_clips(wins, lambda s, e, o: twitch.download_segment(vod["url"], s, e, o),
                          lambda t: twitch.game_at(games, t),
                          f"{start:%Y-%m-%d}-{vod['id']}", tmp, publish_now)
    import twitch  # noqa: F401
    state = load_state()  # publish_now has been adding the clips one by one
    known = {c["file"] for c in state["pending"] + state["queued"]}
    state["pending"].extend(c for c in made if c["file"] not in known)
    state["processed_vods"].append(vod["id"])
    save_state(state)
    print(f"{len(made)} clips nuevos en cola de publicación.")


def _git_push(msg):
    import subprocess
    if not os.environ.get("GITHUB_ACTIONS"):
        return False
    run = lambda *a: subprocess.run(["git", *a], cwd=ROOT, capture_output=True, text=True)
    run("add", "-A", "clips", "state")
    if run("diff", "--cached", "--quiet").returncode == 0:
        return True
    run("commit", "-q", "-m", msg)
    for _ in range(3):
        if run("pull", "--rebase", "-q", "origin", "main").returncode == 0 and \
                run("push", "-q", "origin", "HEAD:main").returncode == 0:
            return True
    return False


def publish_now(clip):
    """As soon as a clip is ready: save it, upload it and put it in the Buffer queues."""
    state = load_state()
    if all(c["file"] != clip["file"] for c in state["pending"] + state["queued"]):
        state["pending"].append(clip)
        save_state(state)
    if os.environ.get("BUFFER_API_KEY") and _git_push(f"Clip: {clip['file']}"):
        import time
        time.sleep(20)
        try:
            queue()
            _git_push("Cola Buffer")
        except Exception as e:
            print("  (se pondrá en cola al final):", e)


def queue():
    """Each channel has its own queue: TikTok gets every clip, YouTube only the best ones."""
    import buffer
    state = load_state()
    repo = os.environ.get("GITHUB_REPOSITORY", "TorGames27/clips")
    branch = os.environ.get("GITHUB_REF_NAME", "main")
    org = buffer.organization_id()
    chans = [c for c in buffer.channels(org) if c["service"] in ("tiktok", "youtube") and not c["isDisconnected"]]
    if not chans:
        print("No hay canales de TikTok o YouTube conectados en esta cuenta de Buffer.")
        return
    def already_on(service, clip):
        """True if this moment (same stream, overlapping time) was already sent to this platform."""
        vod = clip["file"].split("-")[3] if clip["file"].count("-") >= 4 else clip["file"]
        for q in state["queued"] + state["pending"]:
            if q is clip or service not in q.get("queued_on", []):
                continue
            qvod = q["file"].split("-")[3] if q["file"].count("-") >= 4 else q["file"]
            if qvod == vod and q.get("start", 0) < clip.get("end", 0) and clip.get("start", 0) < q.get("end", 0):
                return True
        return False

    for c in chans:
        limit = CFG.get("max_queued", {}).get(c["service"], 8)
        room = limit - buffer.scheduled_count(org, c["id"])
        print(f"{c['service']} ({c['name']}): {max(room, 0)} huecos")
        for clip in state["pending"]:
            if room <= 0:
                break
            if ONLY_VOD and vod_of(clip["file"]) != ONLY_VOD:
                continue
            targets = clip.setdefault("targets", ["tiktok", "youtube"])
            if c["service"] not in targets:
                continue
            if c["service"] in clip.get("queued_on", []) or already_on(c["service"], clip):
                print(f"  = {c['service']}: {clip['file']} ya estaba en esta plataforma, no se repite")
                targets.remove(c["service"])
                continue
            url = f"https://raw.githubusercontent.com/{repo}/{branch}/clips/{clip['file']}"
            text = meta.description(clip)
            try:
                p = buffer.create_video_post(c, text, url, clip["title"], CFG["youtube_category_id"])
                print(f"  → {c['service']}: {clip['file']} ({p.get('dueAt')})")
                clip.setdefault("queued_on", []).append(c["service"])
                clip.setdefault("due", {})[c["service"]] = p.get("dueAt")
                clip["desc_v"] = meta.DESC_V
                room -= 1
            except Exception as e:
                print(f"  ✘ {c['service']}: {e}")
                if "Free plan" in str(e):  # Buffer's plan does not allow this channel: the clip waits, it is not lost
                    print(f"  ! {c['service']}: el plan gratis de Buffer no deja publicar solo aquí; los clips esperan")
                    break
                clip.setdefault("failed_on", []).append(c["service"])
                if clip["failed_on"].count(c["service"]) < 4:
                    break  # queue full or Buffer down: this clip waits for the next run instead of being lost
            targets.remove(c["service"])
    done = [c for c in state["pending"] if not c.get("targets")]
    for c in done:
        c["queued_at"] = now().isoformat()
    state["queued"].extend(done)
    state["pending"] = [c for c in state["pending"] if c.get("targets")]
    if not ONLY_VOD:
        import discord_clips
        discord_clips.announce(state, repo, branch, CFG.get("twitch_login", "TorGames27"))
        cleanup(state)
    save_state(state)


def redo(vod_id):
    """Throw away the clips of one VOD (files, state and their scheduled Buffer posts) so it is processed again."""
    import buffer
    state = load_state()
    files = {c["file"] for c in state["queued"] + state["pending"] if vod_id in c["file"]}
    org = buffer.organization_id()
    chans = [c["id"] for c in buffer.channels(org) if c["service"] in ("tiktok", "youtube")]
    for p in buffer.scheduled_posts(org, chans):
        if any(m in p["text"] for m in ("Clip del directo en Twitch (TorGames27)", "Momentazo del directo", "twitch.tv/TorGames27")):
            buffer.delete_post(p["id"])
            print("  borrado de Buffer:", p["id"])
    for f in files:
        if os.path.exists(os.path.join(CLIPS_DIR, f)):
            os.remove(os.path.join(CLIPS_DIR, f))
    # what was already PUBLISHED stays in the history, so that moment is never posted twice on a platform
    keep = []
    for c in state["queued"] + state["pending"]:
        if c["file"] not in files:
            continue
        done = [sv for sv, due in (c.get("due") or {}).items()
                if due and dt.datetime.fromisoformat(due.replace("Z", "+00:00")) <= now()]
        if done:
            keep.append({**c, "file": c["file"] + "#publicado", "queued_on": done, "targets": [], "deleted": True})
    state["queued"] = [c for c in state["queued"] if c["file"] not in files] + keep
    state["pending"] = [c for c in state["pending"] if c["file"] not in files]
    state["processed_vods"] = [v for v in state["processed_vods"] if v != vod_id]
    save_state(state)
    print(f"VOD {vod_id}: {len(files)} clips descartados; se rehará en este mismo paso.")


def retext():
    """Give every scheduled post the description of ITS clip (matched by the video file it carries)."""
    import buffer
    state = load_state()
    org = buffer.organization_id()
    chans = {c["id"]: c for c in buffer.channels(org) if c["service"] in ("tiktok", "youtube")}
    by_file = {c["file"]: c for c in state["queued"] + state["pending"] if c.get("desc_v") != meta.DESC_V}
    if not by_file:
        print("Las descripciones ya están al día.")
        return
    n = 0
    for p in buffer.scheduled_posts(org, list(chans)):
        srcs = [a.get("source") or "" for a in p.get("assets") or []]
        clip = next((by_file[f] for f in by_file for s in srcs if s.split("?")[0].endswith("/" + f)), None)
        if not clip:
            print(f"  ? sin clip reconocible: {p['id']} {srcs[:1]}")
            continue
        if not clip.get("ai"):  # titles from the old lists get the new, neutral wording too
            if clip.get("event") not in ("kill", "derribo"):
                clip["event"] = ""
            clip["title"] = meta.make("", clip.get("game", ""), clip.get("hashtags", []), 1, clip["file"],
                                      clip.get("event", ""))["title"]
        yt_title = clip["title"] if chans[p["channelId"]]["service"] == "youtube" else None
        buffer.edit_post_text(p["id"], meta.description(clip), yt_title, CFG["youtube_category_id"])
        n += 1
        print(f"  ✎ {chans[p['channelId']]['service']} {p.get('dueAt')}: {clip['file']} · {clip['title']}")
    for c in by_file.values():
        if c.get("queued_on"):
            c["desc_v"] = meta.DESC_V
    save_state(state)
    print(f"{n} publicaciones programadas con su descripción.")


def redo_all():
    """Start again from zero with every stream: deletes the scheduled posts and the clips not yet published."""
    state = load_state()
    for v in list(state["processed_vods"]):
        redo(v)


def review():
    """With ANTHROPIC_API_KEY: Claude reads each clip still waiting (not in Buffer yet), drops the ones with no
    interest and writes a real title and line for the rest."""
    if not os.environ.get("ANTHROPIC_API_KEY"):
        return
    state = load_state()
    keep = []
    for c in state["pending"]:
        if c.get("queued_on") or c.get("reviewed"):
            keep.append(c)
            continue
        v = meta.review(c.get("transcript", ""), c.get("game", ""))
        if v is not None:
            c["reviewed"] = True
        if v is None:
            keep.append(c)
        elif not v.get("keep"):
            print(f"  ✘ descartado {c['file']}: {v.get('motivo', '')}")
            f = os.path.join(CLIPS_DIR, c["file"])
            if os.path.exists(f):
                os.remove(f)
        else:
            c.update({"title": v["title"], "line": v.get("line", ""), "ai": True, "title_v": meta.TITLE_V,
                      "line_v": meta.LINE_V, "cover_v": 0, "desc_v": 0})
            print(f"  ✔ {c['file']}: {c['title']}")
            keep.append(c)
    state["pending"] = keep
    save_state(state)


def retitle():
    """With ANTHROPIC_API_KEY: rewrite, in the current style, the titles of clips not published yet."""
    if not os.environ.get("ANTHROPIC_API_KEY"):
        return
    state = load_state()
    n = 0
    for c in state["pending"] + state["queued"]:
        if c.get("title_v") == meta.TITLE_V or not c.get("transcript"):
            continue
        dues = [d for d in (c.get("due") or {}).values() if d]
        if dues and not c.get("targets") and all(dt.datetime.fromisoformat(d.replace("Z", "+00:00")) <= now()
                                                  for d in dues):
            continue  # already out
        m = meta.make(c["transcript"], c.get("game", ""), c.get("hashtags", []), 1, c["file"], c.get("event", ""))
        if not m.get("ai"):
            continue
        c.update({"title": m["title"], "line": m.get("line", ""), "ai": True, "title_v": meta.TITLE_V, "desc_v": 0})
        n += 1
        print(f"  ✎ {c['file']}: {c['title']}")
    save_state(state)
    print(f"{n} títulos reescritos.")


def reline():
    """Rewrite in first person the description line of clips not published yet."""
    if not os.environ.get("ANTHROPIC_API_KEY"):
        return
    state = load_state()
    n = 0
    for c in state["pending"] + state["queued"]:
        if not c.get("ai") or c.get("line_v") == meta.LINE_V:
            continue
        dues = [d for d in (c.get("due") or {}).values() if d]
        if dues and not c.get("targets") and all(dt.datetime.fromisoformat(d.replace("Z", "+00:00")) <= now()
                                                  for d in dues):
            continue
        new = meta.line(c.get("transcript", ""), c["title"], c.get("game", ""))
        if new is None:
            continue
        c.update({"line": new, "line_v": meta.LINE_V, "desc_v": 0})
        n += 1
        print(f"  ✎ {c['file']}: {new or '(sin línea)'}")
    save_state(state)
    print(f"{n} descripciones reescritas.")


def covers():
    """Add the cover to clips made before covers existed (files still in the repo)."""
    import subprocess
    state = load_state()
    n = 0
    for c in state["queued"] + state["pending"]:
        f = os.path.join(CLIPS_DIR, c["file"])
        dues = [d for d in (c.get("due") or {}).values() if d]
        published = dues and not c.get("targets") and all(
            dt.datetime.fromisoformat(d.replace("Z", "+00:00")) <= now() for d in dues)
        if c.get("cover_v") == cover.COVER_V or not os.path.exists(f) or published:
            continue  # up to date, gone, or already out
        dur = float(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", f],
                                   capture_output=True, text=True).stdout or 40)
        if not c.get("ai") and c.get("event") not in ("kill", "derribo"):
            c["event"] = ""
        cover.add_cover(f, cover.cover_text(c["title"], c.get("event", ""), c.get("ai")), c.get("game", ""),
                        c.get("peak_rel", dur * 0.45))
        c["cover"], c["cover_v"], c["cover_posts"] = True, cover.COVER_V, False
        n += 1
        print(f"  🖼 {c['file']}")
        if n % 8 == 0:  # save as we go, so a long batch is never lost
            save_state(state)
            _git_push("Portadas")
    save_state(state)
    print(f"{n} clips con portada nueva.")


def reassets():
    """Point the scheduled posts to the video with cover and tell Buffer where the cover is."""
    import buffer
    state = load_state()
    repo = os.environ.get("GITHUB_REPOSITORY", "TorGames27/clips")
    branch = os.environ.get("GITHUB_REF_NAME", "main")
    org = buffer.organization_id()
    chans = {c["id"]: c for c in buffer.channels(org) if c["service"] in ("tiktok", "youtube")}
    by_file = {c["file"]: c for c in state["queued"] + state["pending"] if c.get("cover") and not c.get("cover_posts")}
    if not by_file:
        print("Todas las publicaciones tienen ya su portada.")
        return
    n = 0
    for p in buffer.scheduled_posts(org, list(chans)):
        srcs = [(a.get("source") or "").split("?")[0] for a in p.get("assets") or []]
        f = next((f for f in by_file for s in srcs if s.endswith("/" + f)), None)
        if not f:
            continue
        url = f"https://raw.githubusercontent.com/{repo}/{branch}/clips/{f}?v=p{cover.COVER_V}"
        buffer.edit_post_video(p["id"], url)
        n += 1
        print(f"  ✎ {chans[p['channelId']]['service']}: {f}")
    for c in by_file.values():
        c["cover_posts"] = True
    save_state(state)
    print(f"{n} publicaciones con portada.")


def cleanup(state):
    """Delete clip files that were queued long ago (Buffer already published them)."""
    limit = now() - dt.timedelta(days=CFG["keep_videos_days"])
    for c in state["queued"]:
        if not c.get("deleted") and dt.datetime.fromisoformat(c["queued_at"]) < limit:
            p = os.path.join(CLIPS_DIR, c["file"])
            if os.path.exists(p):
                os.remove(p)
            c["deleted"] = True


def local(video):
    """Offline test with a video on disk: audio-only scoring, no chat, nothing is published."""
    import subprocess
    secs = int(float(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of",
                                     "csv=p=0", video], capture_output=True, text=True, check=True).stdout))
    loud = highlights.audio_loudness(video, secs)
    score = highlights.score_timeline(secs, [], loud, [])
    k = int(os.environ.get("CLIPS", CFG["min_clips_per_stream"]))
    wins = highlights.pick(score, k, CFG["clip_before_s"], CFG["clip_after_s"], CFG["min_gap_s"],
                           min(CFG["skip_start_s"], secs // 10))

    def seg(s, e, o):
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-ss", str(s), "-to", str(e), "-i", video,
                        "-c:v", "libx264", "-preset", "veryfast", "-c:a", "aac", o], check=True)

    with tempfile.TemporaryDirectory() as tmp:
        for c in make_clips(wins, seg, os.environ.get("GAME", ""), "local", tmp):
            print(json.dumps(c, ensure_ascii=False))


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else ""
    if cmd == "process":
        process(sys.argv[2] if len(sys.argv) > 2 else None)
    elif cmd == "plan":
        plan()
    elif cmd == "queue":
        queue()
    elif cmd == "redo_all":
        redo_all()
    elif cmd == "reline":
        reline()
    elif cmd == "retitle":
        retitle()
    elif cmd == "review":
        review()
    elif cmd == "covers":
        covers()
    elif cmd == "reassets":
        reassets()
    elif cmd == "retext":
        retext()
    elif cmd == "redo" and len(sys.argv) > 2:
        redo(sys.argv[2])
    elif cmd == "local" and len(sys.argv) > 2:
        local(sys.argv[2])
    else:
        print(__doc__)
