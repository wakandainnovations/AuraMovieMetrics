"""Essentia music descriptors in an isolated child process (P15 `song_audio`).

Essentia's wheels (`essentia-tensorflow` 2.1b6) are built against numpy 1.x while the main env is
on numpy 2, so the child runs in its own interpreter: by default an ephemeral, cached `uv`
environment (`uv run --no-project --with essentia-tensorflow --with "numpy<2" python`), set by
`song_audio.essentia_cmd`. The child prints one JSON document and exits, so TensorFlow never
shares a process (or memory) with torch.

Per song span it returns:

* `KeyExtractor` (EDMA profile) key / mode / strength; `RhythmExtractor2013` (multifeature)
  BPM, beat times and confidence; Essentia's DFA danceability.
* Discogs-EffNet embeddings → heads: mood happy / sad / aggressive / relaxed / party,
  danceability, voice / instrumental (also per patch, for vocal sections), MTG-Jamendo
  instruments and mood/theme tags (top-k), Discogs-400 genres (top-k); on the vocals stem the
  female / male voice head.
* MusiCNN embeddings → emoMusic arousal / valence (1-9).

Models (CC BY-NC-SA 4.0, **non-commercial**; a commercial deployment needs a licence from the
MTG/UPF) are downloaded once to `<model_dir>/essentia/` and checked by sha256.
"""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import time
import urllib.request
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

BASE_URL = "https://essentia.upf.edu/models"
# file stem → (url path, sha256 of the .pb)
MODELS: dict[str, tuple[str, str]] = {
    "discogs-effnet-bs64-1": (
        "feature-extractors/discogs-effnet",
        "3ed9af50d5367c0b9c795b294b00e7599e4943244f4cbd376869f3bfc87721b1",
    ),
    "msd-musicnn-1": (
        "feature-extractors/musicnn",
        "cdea0722bcee7f731286843f2233e3aa69887bb5c3e2dce011eff55f38d04f3e",
    ),
    "mood_happy-discogs-effnet-1": (
        "classification-heads/mood_happy",
        "de322aee7f4da29ecbd149c86e7964bd6fabe41ca85698a0be40a39d49e88633",
    ),
    "mood_sad-discogs-effnet-1": (
        "classification-heads/mood_sad",
        "4865cba49968b6ec295db3e8af6b4a7bb506b1a646628b9f07ee9910d52df82c",
    ),
    "mood_aggressive-discogs-effnet-1": (
        "classification-heads/mood_aggressive",
        "7705284e3a67f23f04d3f2fd75e18a82c0e70db8875b7b6f7061f2432de80858",
    ),
    "mood_relaxed-discogs-effnet-1": (
        "classification-heads/mood_relaxed",
        "2c5aa6666b58fe80429a2dc677a135e9995922889b5a399af87d1c15f0ebb71d",
    ),
    "mood_party-discogs-effnet-1": (
        "classification-heads/mood_party",
        "bbd773a27002978179dd6fc5ffb75b7c41e6a7e412b5c5254d51a025e5b9373e",
    ),
    "danceability-discogs-effnet-1": (
        "classification-heads/danceability",
        "e1251f02cdc846445e2bc1fb3fe9963e32728c5c000e009188ae47c8963cb4c4",
    ),
    "voice_instrumental-discogs-effnet-1": (
        "classification-heads/voice_instrumental",
        "c8033548e17c292874265db62e82a051247768d10375a35a769e7bf695f16acf",
    ),
    "gender-discogs-effnet-1": (
        "classification-heads/gender",
        "23f42f1f75b02907f7605509fe96b8419bf81663629e59000d003e55d851f154",
    ),
    "mtg_jamendo_instrument-discogs-effnet-1": (
        "classification-heads/mtg_jamendo_instrument",
        "2e8c3003c722e098da371b6a1f7ad0ce62fac0dcfc09c7c7997d430941196c2a",
    ),
    "mtg_jamendo_moodtheme-discogs-effnet-1": (
        "classification-heads/mtg_jamendo_moodtheme",
        "03f2b047020aee4ab39f8880da7bdae2a36d06a1508d656c6d424ad4d6de07a9",
    ),
    "genre_discogs400-discogs-effnet-1": (
        "classification-heads/genre_discogs400",
        "3885ba078a35249af94b8e5e4247689afac40deca4401a4bc888daf5a579c01c",
    ),
    "emomusic-msd-musicnn-2": (
        "classification-heads/emomusic",
        "fcfb486510213b35e0a691975325f58170f648ad4a02d749bce790da13ded43b",
    ),
}
DEFAULT_CMD = (
    "uv",
    "run",
    "--no-project",
    "--quiet",
    "--python",
    "3.11",
    "--with",
    "essentia-tensorflow==2.1b6.dev1177",
    "--with",
    "numpy<2",
    "python",
)


def _cut(src: Path, a: float, b: float, dst: Path) -> None:
    import soundfile as sf

    info = sf.info(str(src))
    x, sr = sf.read(
        str(src),
        start=round(a * info.samplerate),
        frames=round((b - a) * info.samplerate),
        dtype="float32",
        always_2d=True,
    )
    sf.write(str(dst), x, sr, subtype="FLOAT")


class EssentiaUnavailable(RuntimeError):
    """The Essentia child could not run (no uv / wheel / models, or it failed)."""


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def ensure_models(model_dir: Path, *, download: bool = True) -> Path:
    """`<model_dir>/essentia` with every model (.pb checked by sha256, .json metadata)."""
    d = model_dir / "essentia"
    d.mkdir(parents=True, exist_ok=True)
    for stem, (sub, sha) in MODELS.items():
        pb, meta = d / f"{stem}.pb", d / f"{stem}.json"
        ok = pb.is_file() and _sha256(pb) == sha and meta.is_file()
        if ok:
            continue
        if not download:
            raise EssentiaUnavailable(f"Essentia model {stem} is not in {d}")
        for f, ext in ((pb, "pb"), (meta, "json")):
            tmp = f.with_suffix(f".{ext}.part")
            try:
                with (
                    urllib.request.urlopen(f"{BASE_URL}/{sub}/{stem}.{ext}", timeout=120) as r,
                    open(tmp, "wb") as fh,
                ):
                    fh.write(r.read())
            except Exception as exc:  # network, disk
                tmp.unlink(missing_ok=True)
                raise EssentiaUnavailable(f"could not download {stem}.{ext} ({exc})") from exc
            tmp.replace(f)
        if _sha256(pb) != sha:
            pb.unlink(missing_ok=True)
            raise EssentiaUnavailable(f"{stem}.pb failed the checksum")
    return d


_SCRIPT = r"""
import json, sys
import numpy as np
import essentia
essentia.log.infoActive = False
essentia.log.warningActive = False
import essentia.standard as es

M = sys.argv[1]
jobs = json.loads(open(sys.argv[2]).read())
meta = lambda n: json.load(open(f"{M}/{n}.json"))
effnet = es.TensorflowPredictEffnetDiscogs(
    graphFilename=f"{M}/discogs-effnet-bs64-1.pb", output="PartitionedCall:1")
musicnn = es.TensorflowPredictMusiCNN(
    graphFilename=f"{M}/msd-musicnn-1.pb", output="model/dense/BiasAdd")
SOFT = ["mood_happy", "mood_sad", "mood_aggressive", "mood_relaxed", "mood_party",
        "danceability", "voice_instrumental", "gender"]
heads = {h: (es.TensorflowPredict2D(graphFilename=f"{M}/{h}-discogs-effnet-1.pb",
             output="model/Softmax"), meta(f"{h}-discogs-effnet-1")["classes"]) for h in SOFT}
MULTI = {"mtg_jamendo_instrument": ("model/Sigmoid", {}),
         "mtg_jamendo_moodtheme": ("model/Sigmoid", {}),
         "genre_discogs400": ("PartitionedCall:0", {"input": "serving_default_model_Placeholder"})}
multi = {h: (es.TensorflowPredict2D(graphFilename=f"{M}/{h}-discogs-effnet-1.pb", output=o, **kw),
             meta(f"{h}-discogs-effnet-1")["classes"]) for h, (o, kw) in MULTI.items()}
emo = es.TensorflowPredict2D(
    graphFilename=f"{M}/emomusic-msd-musicnn-2.pb", output="model/Identity")
key_x = es.KeyExtractor(profileType="edma")
rhythm = es.RhythmExtractor2013(method="multifeature")
dfa = es.Danceability()

out = []
for j in jobs:
    a, b = float(j["start"]), float(j["end"])
    r = {"id": j["id"]}
    x16 = es.EasyLoader(filename=j["mix"], sampleRate=16000, startTime=a, endTime=b)()
    x44 = es.EasyLoader(filename=j["mix"], sampleRate=44100, startTime=a, endTime=b)()
    if x16.size < 16000 * 3:
        r["error"] = "too short"; out.append(r); continue
    emb = effnet(x16)
    r["patches"] = int(emb.shape[0]); r["patch_hz"] = float(emb.shape[0]) / max(b - a, 1e-6)
    for h, (m, cls) in heads.items():
        if h == "gender":
            continue
        p = m(emb)
        r[h] = {c: round(float(v), 4) for c, v in zip(cls, p.mean(0))}
        if h == "voice_instrumental":
            r["voice_curve"] = [round(float(v), 3) for v in p[:, cls.index("voice")]]
    for h, (m, cls) in multi.items():
        p = m(emb).mean(0)
        idx = np.argsort(-p)[:8]
        r[h] = [[cls[i], round(float(p[i]), 4)] for i in idx]
    va = emo(musicnn(x16)).mean(0)
    r["emomusic"] = {"valence": round(float(va[0]), 3), "arousal": round(float(va[1]), 3)}
    k, sc, st = key_x(x44)
    r["key"] = {"key": k, "scale": sc, "strength": round(float(st), 3)}
    bpm, beats, conf, _, _ = rhythm(x44)
    r["rhythm"] = {"bpm": round(float(bpm), 2), "confidence": round(float(conf), 3),
                   "beats": [round(float(t) + float(j.get("offset", 0.0)), 3) for t in beats]}
    r["dfa_danceability"] = round(float(dfa(x44)[0]), 4)
    if j.get("vocals"):
        v16 = es.EasyLoader(filename=j["vocals"], sampleRate=16000, startTime=a, endTime=b)()
        if v16.size >= 16000 * 3:
            m, cls = heads["gender"]
            p = m(effnet(v16))
            r["gender"] = {c: round(float(v), 4) for c, v in zip(cls, p.mean(0))}
    out.append(r)
sys.stdout.write("AMM-ESSENTIA:" + json.dumps(out))
"""


def analyse(
    jobs: Sequence[dict[str, Any]],
    *,
    model_dir: Path,
    cmd: Sequence[str] = DEFAULT_CMD,
    work_dir: Path,
    timeout_s: float = 3600,
    should_stop: Callable[[], bool] = lambda: False,
    on_pid: Callable[[int | None], None] = lambda pid: None,
) -> list[dict[str, Any]]:
    """Run the child over `jobs` ({id, mix, vocals?, start, end}); one result per job."""
    if not jobs:
        return []
    models = ensure_models(model_dir)
    work_dir.mkdir(parents=True, exist_ok=True)
    # Essentia's loader decodes a file from its start: cut each span to a small WAV first
    clips: list[Path] = []
    cut_jobs = []
    for j in jobs:
        a, b = float(j["start"]), float(j["end"])
        cj = {**j, "start": 0.0, "end": b - a, "offset": a}
        for key in ("mix", "vocals"):
            if j.get(key):
                f = work_dir / f"clip_{j['id']}_{key}.wav"
                _cut(Path(j[key]), a, b, f)
                clips.append(f)
                cj[key] = str(f)
        cut_jobs.append(cj)
    jf = work_dir / "essentia_jobs.json"
    jf.write_text(json.dumps(cut_jobs))
    env = {
        **os.environ,
        "TF_CPP_MIN_LOG_LEVEL": "3",
        "CUDA_VISIBLE_DEVICES": "",
        "PYTHONNOUSERSITE": "1",
    }
    env.pop("VIRTUAL_ENV", None)
    try:
        proc = subprocess.Popen(
            [*cmd, "-c", _SCRIPT, str(models), str(jf)],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            env=env,
            cwd=str(work_dir),
        )
    except OSError as exc:
        raise EssentiaUnavailable(f"cannot start the Essentia child ({exc})") from exc
    on_pid(proc.pid)
    t0 = time.monotonic()
    try:
        while True:
            try:
                out, err = proc.communicate(timeout=1.0)
                break
            except subprocess.TimeoutExpired:
                if should_stop() or time.monotonic() - t0 > timeout_s:
                    proc.kill()
                    proc.communicate()
                    raise EssentiaUnavailable(
                        "cancelled" if should_stop() else "Essentia child timed out"
                    ) from None
    finally:
        on_pid(None)
        jf.unlink(missing_ok=True)
        for f in clips:
            f.unlink(missing_ok=True)
    marker = out.rfind("AMM-ESSENTIA:")
    if proc.returncode != 0 or marker < 0:
        tail = (err or "").strip().splitlines()[-3:]
        raise EssentiaUnavailable(f"Essentia child failed (exit {proc.returncode}): {tail}")
    res: list[dict[str, Any]] = json.loads(out[marker + len("AMM-ESSENTIA:") :])
    return res
