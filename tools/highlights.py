"""Find the best moments of a stream from three signals:
chat activity (and hype words), audio loudness and clips your viewers made."""
import re, subprocess
import numpy as np

HYPE = re.compile(r"(ja(ja)+|je(je)+|xd+|lol|lmao|kek|pog|omg|clip|gg+|no+o|wtf|madre m[ií]a|ostia|hostia|"
                  r"😂|🤣|😱|🔥|💀)", re.I)
CHAT_DELAY_S = 6  # chat reacts a few seconds after the moment


def _z(x):
    s = x.std()
    return (x - x.mean()) / s if s > 1e-9 else np.zeros_like(x)


def _smooth(x, w):
    if w <= 1:
        return x
    return np.convolve(x, np.ones(w) / w, mode="same")


def audio_loudness(audio_path, n_seconds):
    """Loudness per second (dB) from the audio file."""
    raw = subprocess.run(["ffmpeg", "-loglevel", "error", "-i", audio_path, "-ac", "1", "-ar", "8000",
                          "-f", "s16le", "-"], capture_output=True, check=True).stdout
    a = np.frombuffer(raw, dtype=np.int16).astype(np.float32)
    n = min(n_seconds, len(a) // 8000)
    if n == 0:
        return np.zeros(n_seconds)
    rms = np.sqrt((a[: n * 8000].reshape(n, 8000) ** 2).mean(axis=1) + 1e-6)
    db = 20 * np.log10(rms)
    out = np.full(n_seconds, db.min() if n else 0.0)
    out[:n] = db
    return out


def score_timeline(n_seconds, chat, loud_db, viewer_clip_offsets, voice_pts=None, story=None, event_pts=None, menu=None):
    chat_count = np.zeros(n_seconds)
    hype_count = np.zeros(n_seconds)
    for t, text in chat:
        i = int(t) - CHAT_DELAY_S
        if 0 <= i < n_seconds:
            chat_count[i] += 1
            hype_count[i] += len(HYPE.findall(text))
    chat_sig = _z(_smooth(chat_count + 2 * hype_count, 12)) if chat else np.zeros(n_seconds)
    # loudness relative to the surrounding 5 minutes, so a loud game doesn't win all the time
    base = _smooth(loud_db, 301)
    audio_sig = _z(_smooth(loud_db - base, 4))
    w_chat = 0.35 if chat_count.sum() >= 30 else 0.05  # little chat -> trust voice and audio more
    if voice_pts is not None and voice_pts.any():
        voice_sig = _z(_smooth(voice_pts, 6))
        score = w_chat * chat_sig + 0.5 * voice_sig + (0.5 - w_chat) * audio_sig
    else:
        score = w_chat * chat_sig + (1 - w_chat) * audio_sig
    if story is not None:
        score = np.where(score > 0, score * story, score / np.maximum(story, 0.35))
    if event_pts is not None:  # what the game screen says happened (kill, death, win) weighs the most
        score = score + _smooth(event_pts, 3)
    if menu is not None:  # lobby, shop, pass screens: never a clip
        score = np.where(menu, score - 8, score)
    for off in viewer_clip_offsets:  # a viewer clipped it: strong signal
        i = int(off) + 15
        if 0 <= i < n_seconds:
            score[max(0, i - 15): i + 15] += 3.0
    return score


def pick(score, k, before, after, min_gap, skip_start, skip_end=0):
    n = len(score)
    s = score.copy()
    s[: min(skip_start, n)] = -np.inf
    s[max(0, n - after - skip_end):] = -np.inf
    picks = []
    while len(picks) < k:
        i = int(np.argmax(s))
        if not np.isfinite(s[i]):
            break
        picks.append({"peak": i, "start": max(0, i - before), "end": min(n, i + after), "score": float(score[i])})
        s[max(0, i - min_gap): i + min_gap] = -np.inf
    return sorted(picks, key=lambda p: -p["score"])
