"""Voice first: split the stream audio into voice and game (Demucs), and mix it back with the game
ducked under the voice. Falls back to an EQ/compressor 'voice focus' if Demucs is not available."""
import glob, os, subprocess, sys
import numpy as np

SR = 44100


def extract_wav(src, out_wav):
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", src, "-vn", "-ac", "2", "-ar", str(SR), out_wav],
                   check=True)


def separate(wav, out_dir):
    """Returns (voice_wav, game_wav) or (None, None)."""
    try:
        r = subprocess.run([sys.executable, "-m", "demucs", "--two-stems=vocals", "-n", "htdemucs",
                            "-d", "cpu", "-j", str(os.cpu_count() or 2), "-o", out_dir, wav], capture_output=True, text=True, timeout=1800)
        base = os.path.splitext(os.path.basename(wav))[0]
        voc = glob.glob(os.path.join(out_dir, "htdemucs", base, "vocals.*"))
        rest = glob.glob(os.path.join(out_dir, "htdemucs", base, "no_vocals.*"))
        if voc and rest:
            return voc[0], rest[0]
        print("    Demucs no generó las pistas:", (r.stderr or "")[-300:])
    except Exception as e:
        print("    Demucs no disponible:", e)
    return None, None


def decode_16k(path):
    """Audio as 16 kHz mono float32, read with ffmpeg (faster-whisper's own reader breaks with new PyAV versions)."""
    raw = subprocess.run(["ffmpeg", "-nostdin", "-loglevel", "error", "-i", path, "-vn", "-ac", "1", "-ar", "16000",
                          "-f", "s16le", "-"], capture_output=True, check=True).stdout
    return np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0


def loudness_10hz(wav):
    """Loudness in dB every 0.1 s."""
    raw = subprocess.run(["ffmpeg", "-loglevel", "error", "-i", wav, "-ac", "1", "-ar", "8000", "-f", "s16le", "-"],
                         capture_output=True, check=True).stdout
    a = np.frombuffer(raw, dtype=np.int16).astype(np.float32)
    n = len(a) // 800
    if n == 0:
        return np.zeros(1)
    return 20 * np.log10(np.sqrt((a[: n * 800].reshape(n, 800) ** 2).mean(axis=1)) + 1)


# Voice focus without separation: cut rumble and booms, lift speech presence, even out levels.
EQ_VOICE = ("highpass=f=90,equalizer=f=150:t=q:w=1:g=-3,equalizer=f=2800:t=q:w=1.2:g=4,"
            "acompressor=threshold=0.1:ratio=3:attack=10:release=200")


def mix_filter(has_stems, game_level=0.4):
    """Audio part of an ffmpeg filter_complex. Inputs: 0 = video (with its audio), 1 = voice, 2 = game."""
    if has_stems:
        return ("[1:a]highpass=f=80,equalizer=f=2800:t=q:w=1.2:g=3,acompressor=threshold=0.08:ratio=3:"
                "attack=5:release=150,asplit=2[voc][key];"
                f"[2:a]volume={game_level}[g];"
                "[g][key]sidechaincompress=threshold=0.02:ratio=8:attack=15:release=350[gd];"
                "[voc][gd]amix=inputs=2:weights=1 1:normalize=0,loudnorm=I=-14:TP=-1.5:LRA=11[a]")
    return f"[0:a]{EQ_VOICE},loudnorm=I=-14:TP=-1.5:LRA=11[a]"
