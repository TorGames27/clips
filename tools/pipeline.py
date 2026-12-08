"""TorGames27 clips pipeline.

  python tools/pipeline.py process   # new finished Twitch VOD -> vertical clips in clips/
  python tools/pipeline.py queue     # tops up the Buffer queues (TikTok + YouTube) from the pending clips
  python tools/pipeline.py local VIDEO.mp4   # test: clips from a video on disk (no Twitch, no Buffer)
"""
import datetime as dt, json, os, sys, tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import highlights, meta, render  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CFG = json.load(open(os.path.join(ROOT, "config.json"), encoding="utf-8"))
STATE_PATH = os.path.join(ROOT, "state", "state.json")
CLIPS_DIR = os.path.join(ROOT, "clips")


def load_state():
    return json.load(open(STATE_PATH, encoding="utf-8"))


def save_state(s):
    json.dump(s, open(STATE_PATH, "w", encoding="utf-8"), ensure_ascii=False, indent=1)


def now():
    return dt.datetime.now(dt.timezone.utc)


def make_clips(windows, get_segment, game, prefix, tmp):
    """game: a name, or a function peak_seconds -> name."""
    """Render each window; returns the list of pending entries."""
    made = []
    for n, w in enumerate(windows, 1):
        seg = os.path.join(tmp, f"seg{n}.mp4")
        g = game(w["peak"]) if callable(game) else game
        try:
            raw = os.path.join(tmp, f"raw{n}.mp4")
            get_segment(w["start"], w["end"], raw)
            render.normalize(raw, seg)
            words = render.transcribe(seg, CFG["language"], CFG["whisper_model"])
            ass = os.path.join(tmp, f"seg{n}.ass")
            render.write_ass(words, ass)
            name = f"{prefix}-{n:02d}.mp4"
            render.render_vertical(seg, os.path.join(CLIPS_DIR, name), g, ass)
            m = meta.make(" ".join(x[2] for x in words), g, CFG["base_hashtags"], n, prefix)
            made.append({"file": name, "score": round(w["score"], 2), "start": w["start"], "end": w["end"],
                         "game": g, **m, "created_at": now().isoformat()})
            print(f"  ✔ {name}  [{w['start']}s-{w['end']}s]  {m['title']}")
        except Exception as e:
            print(f"  ✘ clip {n}: {e}")
    return made


def process():
    import twitch
    state = load_state()
    hx = twitch.Helix()
    user = hx.user(CFG["twitch_login"])
    if hx.is_live(user["id"]):
        print("En directo ahora mismo: espero a que acabe.")
        return
    todo = [v for v in hx.archives(user["id"]) if v["id"] not in state["processed_vods"]]
    if not todo:
        print("No hay VODs nuevos.")
        return
    vod = todo[-1]  # the oldest pending one; the next run takes the following one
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
        score = highlights.score_timeline(secs, chat, loud, offsets)
        wins = highlights.pick(score, CFG["clips_per_stream"], CFG["clip_before_s"], CFG["clip_after_s"],
                               CFG["min_gap_s"], CFG["skip_start_s"], CFG.get("skip_end_s", 0))
        made = make_clips(wins, lambda s, e, o: twitch.download_segment(vod["url"], s, e, o),
                          lambda t: twitch.game_at(games, t),
                          f"{start:%Y-%m-%d}-{vod['id']}", tmp)
    state["pending"].extend(made)
    state["processed_vods"].append(vod["id"])
    save_state(state)
    print(f"{len(made)} clips nuevos en cola de publicación.")


def queue():
    import buffer
    state = load_state()
    repo = os.environ.get("GITHUB_REPOSITORY", "TorGames27/clips")
    branch = os.environ.get("GITHUB_REF_NAME", "main")
    org = buffer.organization_id()
    chans = [c for c in buffer.channels(org) if c["service"] in ("tiktok", "youtube") and not c["isDisconnected"]]
    if not chans:
        print("No hay canales de TikTok o YouTube conectados en esta cuenta de Buffer.")
        return
    room = min(CFG["max_queued_per_channel"] - buffer.scheduled_count(org, c["id"]) for c in chans)
    print(f"Canales: {', '.join(c['service'] + ':' + c['name'] for c in chans)} · huecos: {max(room, 0)}")
    while room > 0 and state["pending"]:
        clip = state["pending"].pop(0)
        url = f"https://raw.githubusercontent.com/{repo}/{branch}/clips/{clip['file']}"
        text = f"{clip['title']}\n\n{clip['caption']}"
        ok = []
        for c in chans:
            try:
                p = buffer.create_video_post(c, text if c["service"] == "youtube" else clip["caption"], url,
                                             clip["title"], CFG["youtube_category_id"])
                ok.append(c["service"])
                print(f"  → {c['service']}: {clip['file']} ({p.get('dueAt')})")
            except Exception as e:
                print(f"  ✘ {c['service']}: {e}")
        clip["queued_at"], clip["queued_on"] = now().isoformat(), ok
        state["queued"].append(clip)
        room -= 1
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
        if "Clip del directo en Twitch (TorGames27)" in p["text"] or "Momentazo del directo" in p["text"]:
            buffer.delete_post(p["id"])
            print("  borrado de Buffer:", p["id"])
    for f in files:
        if os.path.exists(os.path.join(CLIPS_DIR, f)):
            os.remove(os.path.join(CLIPS_DIR, f))
    state["queued"] = [c for c in state["queued"] if c["file"] not in files]
    state["pending"] = [c for c in state["pending"] if c["file"] not in files]
    state["processed_vods"] = [v for v in state["processed_vods"] if v != vod_id]
    save_state(state)
    print(f"VOD {vod_id}: {len(files)} clips descartados; se rehará en este mismo paso.")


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
    k = int(os.environ.get("CLIPS", CFG["clips_per_stream"]))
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
        process()
    elif cmd == "queue":
        queue()
    elif cmd == "redo" and len(sys.argv) > 2:
        redo(sys.argv[2])
    elif cmd == "local" and len(sys.argv) > 2:
        local(sys.argv[2])
    else:
        print(__doc__)
