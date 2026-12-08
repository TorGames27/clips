"""Anuncia en Discord (#clips-y-momentos) cada clip cuando sale publicado en TikTok o YouTube.

Usa un webhook del canal: secreto DISCORD_WEBHOOK_URL en GitHub. Sin él, no hace nada.
"""
import datetime as dt, json, os, urllib.error, urllib.request

MAX_PER_RUN = 4  # como mucho 4 avisos por pasada, para no llenar el canal


def _due(clip):
    times = [t for t in (clip.get("due") or {}).values() if t]
    if not times:
        return None
    try:
        return min(dt.datetime.fromisoformat(t.replace("Z", "+00:00")) for t in times)
    except ValueError:
        return None


def _post(url, payload):
    req = urllib.request.Request(url, json.dumps(payload).encode(), headers={
        "Content-Type": "application/json", "User-Agent": "TorGames27-clips (github.com/TorGames27/clips)"})
    with urllib.request.urlopen(req, timeout=30) as r:
        r.read()


def announce(state, repo, branch, twitch_login="TorGames27"):
    """Marca con 'discord' los clips ya anunciados. Devuelve cuántos ha anunciado."""
    url = os.environ.get("DISCORD_WEBHOOK_URL", "").strip()
    if not url:
        return 0
    now = dt.datetime.now(dt.timezone.utc)
    ready = []
    for clip in state["queued"] + state["pending"]:
        due = _due(clip)
        if clip.get("discord") or not due or due > now:
            continue
        if now - due > dt.timedelta(days=3):  # clips antiguos: no se anuncian tarde
            clip["discord"] = "omitido"
            continue
        ready.append((due, clip))
    sent = 0
    for _, clip in sorted(ready, key=lambda x: x[0])[:MAX_PER_RUN]:
        video = f"https://raw.githubusercontent.com/{repo}/{branch}/clips/{clip['file']}"
        game = clip.get("game") or ""
        text = (f"🎬 **{clip.get('title', 'Nuevo clip')}**" + (f" · {game}" if game else "") +
                f"\nRecién salido del directo 🍻 ¿Te lo perdiste? → <https://twitch.tv/{twitch_login}>\n{video}")
        try:
            _post(url, {"username": "Clips del Bar", "content": text[:1900],
                        "allowed_mentions": {"parse": []}})
            clip["discord"] = now.isoformat()
            sent += 1
            print(f"  → discord: {clip['file']}")
        except (urllib.error.URLError, OSError) as e:
            print(f"  ✘ discord: {e}")
            break
    return sent
