"""Choose where a clip starts and ends so it never cuts a sentence, a kill or a death in half.

Works on a wide window around the peak: words from Whisper (when you talk) and loudness every 0.1 s
(when the game is busy). Start: at a pause right before you start a sentence. End: after the action
and your reaction, at a pause where the game has calmed down."""
import numpy as np


def speech_spans(words, join_gap=0.35):
    spans = []
    for s, e, _ in words:
        if spans and s - spans[-1][1] <= join_gap:
            spans[-1][1] = max(spans[-1][1], e)
        else:
            spans.append([s, e])
    return spans


def _in_speech(t, spans):
    return any(a - 0.1 <= t <= b + 0.1 for a, b in spans)


def choose(words, loud, peak, total, before=28, after=16, min_after=7, max_len=58, max_after=34):
    """Returns (start, end) in seconds inside the wide window [0, total]."""
    spans = speech_spans(words)
    sentence_start = set()
    for i, (s, e, w) in enumerate(words):
        if i == 0 or words[i - 1][2][-1:] in ".?!…" or s - words[i - 1][1] > 0.7:
            sentence_start.add(round(s, 2))

    # ---- start: a pause before a sentence, as close as possible to peak - before
    target = max(0.0, peak - before)
    cands = [max(0.0, a - 0.3) for a, b in spans if max(0, peak - before - 15) <= a <= peak - 8]
    cands = [c for c in cands if not _in_speech(c, spans)] or ([target] if not _in_speech(target, spans) else [])
    if not cands:  # talking non-stop: start right after the closest word end
        ends = [e + 0.05 for s, e, _ in words if e <= peak - 8]
        cands = ends or [target]

    def start_cost(c):
        bonus = -3 if any(abs(c + 0.3 - s) < 0.05 for s in sentence_start) else 0
        return abs(c - target) + bonus
    start = min(cands, key=start_cost)

    # ---- end: after the action calms down and you have finished the sentence
    calm = np.median(loud) + 2.0 if len(loud) else 0

    def calm_at(t, dur=0.8):
        i, j = int(t * 10), int((t + dur) * 10)
        seg = loud[i:j] if j <= len(loud) else loud[i:]
        return len(seg) == 0 or float(np.mean(seg)) <= calm

    lo, hi = peak + min_after, min(total, peak + max_after, start + max_len)
    end = None
    t = max(lo, peak + after)
    while t <= hi:  # first quiet moment after the target, outside speech
        if not _in_speech(t, spans) and calm_at(t):
            end = t + 0.5
            break
        t += 0.1
    if end is None:  # nothing calm: at least end on a pause in your speech
        t = lo
        while t <= hi:
            if not _in_speech(t, spans):
                end = t + 0.4
            t += 0.1
            if end and end >= peak + after:
                break
    if end is None:
        end = min(hi, peak + after)
    end = min(end, total, start + max_len)
    return round(start, 2), round(end, 2)
