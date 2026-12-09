"""Twitch: find the latest finished VOD, its viewer clips and its chat replay."""
import json, os, re, subprocess, urllib.error, urllib.parse, urllib.request

API = "https://api.twitch.tv/helix"


def _env(name):
    v = os.environ.get(name, "").strip().strip('"').strip("'")
    if not v:
        raise SystemExit(f"Falta el secreto {name} en GitHub (Settings > Secrets and variables > Actions).")
    return v


def _token():
    data = urllib.parse.urlencode({
        "client_id": _env("TWITCH_CLIENT_ID"),
        "client_secret": _env("TWITCH_CLIENT_SECRET"),
        "grant_type": "client_credentials",
    }).encode()
    try:
        with urllib.request.urlopen("https://id.twitch.tv/oauth2/token", data, timeout=30) as r:
            return json.load(r)["access_token"]
    except urllib.error.HTTPError as e:
        body = e.read().decode(errors="replace")
        raise SystemExit(f"Twitch rechaza las claves ({e.code}: {body}). Revisa que TWITCH_CLIENT_ID sea el "
                         "'ID de cliente' y TWITCH_CLIENT_SECRET el 'Secreto de cliente' de la misma app.")


class Helix:
    def __init__(self):
        self.tok = _token()

    def get(self, path, **params):
        q = urllib.parse.urlencode(params, doseq=True)
        req = urllib.request.Request(f"{API}/{path}?{q}", headers={
            "Client-Id": _env("TWITCH_CLIENT_ID"), "Authorization": f"Bearer {self.tok}"})
        with urllib.request.urlopen(req, timeout=30) as r:
            return json.load(r)["data"]

    def user(self, login):
        return self.get("users", login=login)[0]

    def is_live(self, user_id):
        return bool(self.get("streams", user_id=user_id))

    def archives(self, user_id, n=100):
        return self.get("videos", user_id=user_id, type="archive", first=n)

    def game_name(self, user_id):
        ch = self.get("channels", broadcaster_id=user_id)
        return (ch[0].get("game_name") or "") if ch else ""

    def clips_between(self, user_id, started_at, ended_at):
        return self.get("clips", broadcaster_id=user_id, started_at=started_at, ended_at=ended_at, first=50)


def vod_games(vod_id):
    """[(start_s, end_s, game)] for the VOD: its chapters, or the one game of the whole stream."""
    out = []
    try:
        info = json.loads(subprocess.run(["yt-dlp", "-J", "--skip-download", "--no-warnings",
                                          f"https://www.twitch.tv/videos/{vod_id}"],
                                         capture_output=True, text=True, timeout=300).stdout or "{}")
        for c in info.get("chapters") or []:
            if c.get("title"):
                out.append((float(c.get("start_time") or 0), float(c.get("end_time") or 1e9), c["title"]))
    except Exception as e:
        print("Sin capítulos:", e)
    if out:
        return out
    try:  # public web query that twitch.tv itself uses for the video page
        body = json.dumps({"query": 'query{video(id:"%s"){game{displayName}}}' % vod_id}).encode()
        req = urllib.request.Request("https://gql.twitch.tv/gql", body, headers={
            "Client-ID": "kimne78kx3ncx6brgo4mv6wki5h1ko", "Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=30) as r:
            g = ((json.load(r).get("data") or {}).get("video") or {}).get("game") or {}
        if g.get("displayName"):
            return [(0.0, 1e9, g["displayName"])]
    except Exception as e:
        print("Sin juego del VOD:", e)
    return []


def game_at(games, t):
    for s, e, g in games:
        if s <= t < e:
            return g
    return ""


def duration_s(twitch_duration):
    """'3h12m5s' -> seconds."""
    t = 0
    for n, u in re.findall(r"(\d+)([hms])", twitch_duration):
        t += int(n) * {"h": 3600, "m": 60, "s": 1}[u]
    return t


def chat_offsets(vod_id, out_json):
    """Download the chat replay with TwitchDownloaderCLI; returns [(offset_s, text)]."""
    try:
        subprocess.run(["TwitchDownloaderCLI", "chatdownload", "--id", str(vod_id), "-o", out_json,
                        "--embed-images", "false", "--collision", "Overwrite"], check=True, timeout=3600)
        data = json.load(open(out_json, encoding="utf-8"))
    except Exception as e:  # chat is a bonus signal: carry on with audio only
        print("Chat no disponible:", e)
        return []
    out = []
    for c in data.get("comments", []):
        body = c.get("message", {}).get("body", "")
        out.append((float(c.get("content_offset_seconds", 0)), body))
    return out


def download_audio(vod_url, out_path):
    """Audio-only rendition of the whole VOD (small), used to find loud moments."""
    subprocess.run(["yt-dlp", "-q", "--no-warnings", "-f", "Audio_Only/bestaudio/worst",
                    "-x", "--audio-format", "m4a", "-o", out_path, vod_url], check=True, timeout=5400)


_URLS = {}


def stream_url(vod_url, height=1080):
    """Direct HLS playlist of the VOD (asked once), so ffmpeg can jump straight to any second."""
    key = (vod_url, height)
    if key not in _URLS:
        r = subprocess.run(["yt-dlp", "-g", "--no-warnings", "-f", f"best[height<={height}]/best", vod_url],
                           capture_output=True, text=True, check=True, timeout=120)
        _URLS[key] = r.stdout.strip().splitlines()[0]
    return _URLS[key]


def download_segment(vod_url, start, end, out_mp4, height=1080):
    """Only the seconds we need: ffmpeg reads just those few HLS pieces (seconds, not minutes)."""
    url = stream_url(vod_url, height)
    subprocess.run(["ffmpeg", "-nostdin", "-y", "-loglevel", "error", "-ss", f"{max(0, start):.2f}", "-i", url,
                    "-t", f"{end - start:.2f}", "-c:v", "libx264", "-preset", "veryfast", "-crf", "18",
                    "-c:a", "aac", "-b:a", "192k", out_mp4], check=True, timeout=900)
