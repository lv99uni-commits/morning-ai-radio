"""VOICEVOX で音声合成し、ジングル・BGM・チャプター付きの mp3 にする。"""
from __future__ import annotations

import logging
import subprocess
import tempfile
import wave
from pathlib import Path

import requests

from .script import apply_glossary

log = logging.getLogger(__name__)
RATE = 24000


def _speaker_ids(base: str) -> dict[str, int]:
    ids = {}
    for sp in requests.get(f"{base}/speakers", timeout=30).json():
        for st in sp["styles"]:
            ids[f"{sp['name']}/{st['name']}"] = st["id"]
            if st["name"] == "ノーマル":
                ids[sp["name"]] = st["id"]
    return ids


def _synth(base: str, text: str, speaker: int, speed: float, pitch: float) -> bytes:
    q = requests.post(f"{base}/audio_query", params={"text": text, "speaker": speaker}, timeout=60)
    q.raise_for_status()
    query = q.json()
    query.update(speedScale=speed, pitchScale=pitch, outputSamplingRate=RATE, outputStereo=False,
                 prePhonemeLength=0.05, postPhonemeLength=0.05)
    r = requests.post(f"{base}/synthesis", params={"speaker": speaker}, json=query, timeout=300)
    r.raise_for_status()
    return r.content


def _read_pcm(path_or_bytes) -> bytes:
    import io
    f = io.BytesIO(path_or_bytes) if isinstance(path_or_bytes, bytes) else open(path_or_bytes, "rb")
    with wave.open(f) as w:
        assert w.getframerate() == RATE and w.getnchannels() == 1 and w.getsampwidth() == 2, "wav形式が想定外"
        return w.readframes(w.getnframes())


def _silence(ms: int) -> bytes:
    return b"\x00\x00" * int(RATE * ms / 1000)


def _to_pcm(src: Path, tmp: Path) -> bytes | None:
    if not src.exists():
        log.info("音源 %s が無いのでスキップ", src)
        return None
    out = tmp / (src.stem + "_conv.wav")
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(src), "-ac", "1", "-ar", str(RATE),
                    "-sample_fmt", "s16", str(out)], check=True)
    return _read_pcm(out)


def render(cfg: dict, script: dict, out_mp3: Path, title: str) -> dict:
    t = cfg["tts"]
    if t.get("engine") != "voicevox":
        raise NotImplementedError("tts.engine は現在 voicevox のみ対応")
    base = t.get("voicevox_url", "http://localhost:50021").rstrip("/")
    ids = _speaker_ids(base)
    voice_of = {h["id"]: t["voices"][h["voice"]] for h in cfg["program"]["hosts"]}
    jingles = t["audio"].get("jingles") or {}

    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        jp = {k: _to_pcm(Path(v), tmp) for k, v in jingles.items() if v}
        pcm = bytearray()
        chapters = []  # (start_ms, title)

        def ms() -> int:
            return len(pcm) * 1000 // (2 * RATE)

        if jp.get("opening"):
            pcm += jp["opening"] + _silence(300)
        segs = script["segments"]
        n_lines = sum(len(s["lines"]) for s in segs)
        done = 0
        for si, seg in enumerate(segs):
            if si > 0 and seg["id"] != "closing" and jp.get("segment_change"):
                pcm += _silence(400) + jp["segment_change"] + _silence(300)
            chapters.append((ms(), seg["title"]))
            for li, ln in enumerate(seg["lines"]):
                if li > 0:
                    pcm += _silence(t["pause_between_news_ms"] if ln.get("news_break_before") else t["pause_between_lines_ms"])
                v = voice_of.get(ln["speaker"]) or next(iter(voice_of.values()))
                spk = ids.get(v["speaker"])
                if spk is None:
                    raise KeyError(f"VOICEVOX に話者 '{v['speaker']}' がありません")
                text = apply_glossary(cfg, ln["text"])
                if text.strip():
                    pcm += _read_pcm(_synth(base, text, spk, v.get("speed", 1.0), v.get("pitch", 0.0)))
                done += 1
                if done % 20 == 0:
                    log.info("音声合成 %d/%d", done, n_lines)
            pcm += _silence(t["pause_between_news_ms"])
        if jp.get("closing"):
            pcm += jp["closing"]
        total_ms = ms()

        voice = tmp / "voice.wav"
        with wave.open(str(voice), "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(RATE)
            w.writeframes(bytes(pcm))

        meta = tmp / "meta.txt"
        lines = [";FFMETADATA1", f"title={title}", f"album={cfg['program']['title']}", "artist=AIラジオ", "genre=Podcast"]
        if cfg["output"].get("chapters"):
            for i, (start, name) in enumerate(chapters):
                end = chapters[i + 1][0] if i + 1 < len(chapters) else total_ms
                lines += ["[CHAPTER]", "TIMEBASE=1/1000", f"START={start}", f"END={end}", f"title={name}"]
        meta.write_text("\n".join(lines) + "\n", encoding="utf-8")

        bgm = t["audio"].get("bgm") or {}
        bgm_path = Path(bgm.get("file", ""))
        lufs = t["audio"].get("loudness_lufs", -16)
        cmd = ["ffmpeg", "-y", "-loglevel", "error", "-i", str(voice)]
        if bgm.get("enabled") and bgm_path.is_file():
            cmd += ["-stream_loop", "-1", "-i", str(bgm_path), "-i", str(meta),
                    "-filter_complex",
                    f"[1:a]aformat=channel_layouts=mono,aresample={RATE},volume={bgm.get('volume_db', -24)}dB[b];"
                    f"[0:a][b]amix=inputs=2:duration=first:normalize=0,loudnorm=I={lufs}:TP=-1.5:LRA=11[out]",
                    "-map", "[out]", "-map_metadata", "2", "-map_chapters", "2"]
        else:
            if bgm.get("enabled"):
                log.info("BGM %s が無いのでBGMなしで作成", bgm_path)
            cmd += ["-i", str(meta), "-af", f"loudnorm=I={lufs}:TP=-1.5:LRA=11",
                    "-map_metadata", "1", "-map_chapters", "1"]
        out_mp3.parent.mkdir(parents=True, exist_ok=True)
        cmd += ["-ar", "44100", "-ac", "1", "-c:a", "libmp3lame", "-b:a", f"{cfg['output']['bitrate_kbps']}k",
                "-id3v2_version", "3", str(out_mp3)]
        subprocess.run(cmd, check=True)
    log.info("mp3 完成: %s (%.1f分)", out_mp3, total_ms / 60000)
    return {"duration_sec": total_ms // 1000, "chapters": chapters}
