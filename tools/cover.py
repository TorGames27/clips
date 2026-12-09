"""Cover (portada) for each clip: the best frame of the clip with the title in big letters.

It is shown in the first 0.4 s of the video, and Buffer is told to use that instant as the thumbnail,
so TikTok and the YouTube Shorts feed show the cover instead of a random frame."""
import os, re, subprocess, tempfile
from PIL import Image, ImageDraw, ImageEnhance, ImageFilter, ImageFont

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BLACK = os.path.join(ROOT, "fonts", "Inter-Black.otf")
BOLD = os.path.join(ROOT, "fonts", "Inter-Bold.otf")
COVER_S = 0.4          # how long the cover is on screen at the start
THUMB_MS = 150         # the instant Buffer uses as thumbnail (inside the cover)
YELLOW, CYAN = (255, 210, 63), (46, 230, 214)


def _clean(text):
    text = re.sub(r"[^\w\s¿?¡!.,áéíóúüñÁÉÍÓÚÜÑ'-]", "", text, flags=re.UNICODE)
    return re.sub(r"\s+", " ", text).strip()


def _wrap(draw, text, font, max_w):
    lines, cur = [], ""
    for w in text.split():
        t = (cur + " " + w).strip()
        if draw.textlength(t, font=font) <= max_w:
            cur = t
        else:
            if cur:
                lines.append(cur)
            cur = w
    if cur:
        lines.append(cur)
    return lines


COVER_V = 4  # bump to redo the covers of the clips still waiting to be published

EVENT_TEXT = {"kill": "ELIMINACIÓN", "derribo": "DERRIBO", "victoria": "VICTORIA MAGISTRAL"}


def cover_text(title, event="", ai=False):
    """No text on the cover: just the picture of the moment, the game and TORGAMES27."""
    return ""


def make_image(frame_png, title, game, out_png):
    hook = _clean(title).upper()
    img = Image.open(frame_png).convert("RGB").resize((1080, 1920))
    if not hook:  # picture only (the game is already in the clip header) + the channel name at the bottom
        d = ImageDraw.Draw(img)
        bf = ImageFont.truetype(BLACK, 60)
        d.text((540, 1755), "TORGAMES27", font=bf, anchor="mm", fill=CYAN, stroke_width=7, stroke_fill=(0, 0, 0))
        img.save(out_png)
        return
    img = ImageEnhance.Brightness(img).enhance(0.62)
    d = ImageDraw.Draw(img)
    # band behind the title for contrast
    band = Image.new("RGBA", (1080, 800), (10, 8, 30, 238))
    img.paste(band, (0, 1060), band)
    size = 150
    while size > 80:
        f = ImageFont.truetype(BLACK, size)
        lines = _wrap(d, hook, f, 960)
        if len(lines) <= 3:
            break
        size -= 10
    y = 1200 if len(lines) == 3 else 1260
    if game:
        gf = ImageFont.truetype(BLACK, 54)
        g = _clean(game).upper()
        gw = d.textlength(g, font=gf)
        d.rounded_rectangle([(540 - gw / 2 - 30, y - 110), (540 + gw / 2 + 30, y - 30)], 22, fill=YELLOW)
        d.text((540, y - 70), g, font=gf, fill=(20, 16, 40), anchor="mm")
    for i, line in enumerate(lines):
        d.text((540, y + i * (size + 12)), line, font=f, anchor="ma", fill=(255, 255, 255),
               stroke_width=10, stroke_fill=(0, 0, 0))
    bf = ImageFont.truetype(BLACK, 56)
    d.text((540, 1745), "TORGAMES27", font=bf, anchor="mm", fill=CYAN, stroke_width=6, stroke_fill=(0, 0, 0))
    img.save(out_png)


def add_cover(mp4, text, game, at_s):
    """Puts the cover over the first COVER_S seconds of mp4 (in place). at_s: the moment for the picture."""
    with tempfile.TemporaryDirectory() as tmp:
        frame, cov, out = (os.path.join(tmp, x) for x in ("f.png", "c.png", "o.mp4"))
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-ss", f"{max(0.0, at_s):.2f}", "-i", mp4,
                        "-frames:v", "1", frame], check=True)
        make_image(frame, text, game, cov)
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", mp4, "-i", cov, "-filter_complex",
                        f"[0:v][1:v]overlay=0:0:enable='lt(t,{COVER_S})'[v]", "-map", "[v]", "-map", "0:a?",
                        "-c:v", "libx264", "-preset", "veryfast", "-crf", "23", "-pix_fmt", "yuv420p",
                        "-c:a", "copy", "-movflags", "+faststart", out], check=True)
        os.replace(out, mp4)
