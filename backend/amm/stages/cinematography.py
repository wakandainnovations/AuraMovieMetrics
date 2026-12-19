"""cinematography: how each shot is filmed (P12).

A. **Letterbox.** Black bars are found from the shots' mid keyframes (rows whose median luma
   across the film is near black, from the edges in) and cropped from every measurement, so the
   barcode, palette and face sizes describe the picture, not the bars.
B. **Decode pass** (resumable in `part_s` parts under `visual/parts/`): the proxy at
   `decode_fps` (6/s) and `decode_width` (256 px). Per frame: the mean colour (the movie
   barcode) and luma; per consecutive pair inside one shot: Farnebäck flow → camera model
   (translation, zoom, rotation) + subject motion (`amm.ml.visual`). Pairs across a cut are
   dropped.
C. **Keyframe pass.** Each shot's mid keyframe (640 px): palette (k-means in Lab), tone
   (lighting key), temperature, colourfulness, mean Lab (for the scene grade), composition
   (subject point = the main face, else spectral-residual saliency → thirds / centre),
   symmetry, noise.
D. **Aesthetics** (the only model; gpu-heavy): LAION aesthetic predictor v2 on the
   configured keyframes, mean per shot (1-10).
E. **Labels** (`amm.services.cinematography`): shot scale (main face size from P09 + SigLIP),
   camera angle (SigLIP), camera motion, motion energy, slow-motion feel, hero shot (low angle x
   slow-mo / hero pose), lighting key, visual mood vector. Each with inputs + rationale.
F. **Store.** `shots` columns (shot_type, camera_motion, motion_energy, color_palette,
   aesthetic_score, cinematography), `scenes.visual` (tags, palette, grading consistency, cut
   rate, scale mix, hero shots, mood), series `visual.motion`, `visual.color`, `visual.cut_rate`,
   `visual.aesthetic`, and `visual/mood.json` for the emotion-fusion hook.
"""

from __future__ import annotations

import hashlib
import json
import math
import time
from pathlib import Path
from typing import Any, Literal

import cv2
import numpy as np

from amm.ml import visual as vis
from amm.pipeline.registry import register
from amm.pipeline.stage import NonRetryableError, Stage, StageConfig, StageContext
from amm.services import cinematography as cg

FLOW_CACHE = "visual/flow"  # keyed: visual/flow/<key>/part_NNNN.npz
AESTHETIC_CACHE = "visual/aesthetic.npz"
SHOTS_JSON = "visual/cinematography.json"
MOOD_JSON = "visual/mood.json"
SERIES_MOTION = "visual.motion"
SERIES_COLOR = "visual.color"
SERIES_CUTS = "visual.cut_rate"
SERIES_AESTHETIC = "visual.aesthetic"


class FlowConfig(StageConfig):
    pyr_scale: float
    levels: int
    winsize: int
    iterations: int
    poly_n: int
    poly_sigma: float
    grid: int
    noise_px: float


class AestheticConfig(StageConfig):
    backend: Literal["laion", "heuristic"]
    clip_model: str
    clip_pretrained: str
    device: Literal["auto", "mps", "cpu"]
    batch: int
    kinds: list[Literal["start", "mid", "sharpest"]]


class ScaleConfig(StageConfig):
    face_bins: tuple[float, float, float, float, float]
    face_weight: float
    min_face_share: float
    min_face_score: float


class CameraConfig(StageConfig):
    static_max: float
    move_min: float
    zoom_min: float
    handheld_jitter: float
    drone_aerial_min: float
    min_pairs: int


class LightingConfig(StageConfig):
    shadow_luma: float
    highlight_luma: float
    low_luma: tuple[float, float]
    low_shadows: tuple[float, float]
    high_luma: tuple[float, float]
    high_shadows_max: float


class SlowMoConfig(StageConfig):
    tag_z: tuple[float, float]
    resid_range: tuple[float, float]
    resid_max: float
    smooth_max: float
    min_pairs: int
    tag_weight: float
    threshold: float
    native_speed: tuple[float, float]
    native_jitter: tuple[float, float]
    native_floor: float
    verify_s: float  # native-frame-rate window around the middle of each candidate shot
    verify_width: int


class HeroConfig(StageConfig):
    low_share: tuple[float, float]
    hero_pose_z: tuple[float, float]
    threshold: float
    single_weight: float


class MoodCueConfig(StageConfig):
    warm: float  # warmth ≥ this (-1…1) with saturation ≥ sat → warm_saturated
    cool: float
    saturation: float
    motion: tuple[float, float]  # motion energy ramp for high_motion


class CinematographyConfig(StageConfig):
    decode_fps: float
    decode_width: int
    part_s: float
    series_hz: float
    letterbox_luma: float
    flow: FlowConfig
    aesthetic: AestheticConfig
    palette_k: int
    cut_rate_sigma_s: float
    motion_energy_scale: float
    shot_scale: ScaleConfig
    camera: CameraConfig
    lighting: LightingConfig
    slow_motion: SlowMoConfig
    hero: HeroConfig
    mood: MoodCueConfig
    grading_scale_l: float
    grading_scale_ab: float


@register
class CinematographyStage(Stage):
    name = "cinematography"
    version = "1"
    depends_on = ("proxy", "shots", "visual_tags", "faces", "refine_scenes")
    resource = "gpu-heavy"
    config_model = CinematographyConfig
    label = "Cinematography"
    description = "Shot scale, angle, camera motion, colour, lighting, composition, aesthetics"

    @classmethod
    def fingerprint_inputs(cls) -> dict[str, str]:
        from amm.taxonomy.visual_tags import visual_tags_hash

        return {"visual_tags": visual_tags_hash()}

    def discard_partial(self, ctx: StageContext) -> None:
        """Flow parts are a keyed cache (`_decode`), complete or not; nothing to discard."""
        return None

    @staticmethod
    def _prune_flow(ctx: StageContext, keep: str) -> None:
        import shutil

        root = ctx.path(FLOW_CACHE)
        if root.is_dir():
            for d in root.iterdir():
                if d.name != keep:
                    shutil.rmtree(d, ignore_errors=True)

    # ------------------------------------------------------------------------------------------
    def run(self, ctx: StageContext) -> dict[str, Any]:
        from amm.stages.visual_tags import load_tags
        from amm.taxonomy.visual_tags import load_visual_tags

        cfg: CinematographyConfig = ctx.config
        proxy = ctx.upstream["proxy"]
        src = ctx.path(proxy["proxy"])
        pw, ph = int(proxy.get("width") or 0), int(proxy.get("height") or 0)
        duration = float(proxy.get("duration_s") or ctx.movie.duration_s or 0.0)
        if duration <= 0 or pw <= 0 or ph <= 0:
            raise NonRetryableError("proxy has no size or duration")
        shots = json.loads(ctx.path(ctx.upstream["shots"]["shots_json"]).read_text())["shots"]
        spans = [(float(s["start_s"]), float(s["end_s"])) for s in shots]
        starts = np.asarray([a for a, _ in spans])
        tags_doc, tags_arr = load_tags(ctx, ctx.upstream["visual_tags"])
        bank = load_visual_tags()

        ctx.progress(0.01, "finding letterbox bars")
        top, bot = self._letterbox(ctx, shots, cfg.letterbox_luma)
        ctx.log(
            f"Picture area: rows {top:.3f}-{bot:.3f} of the frame"
            + (" (letterboxed)" if top > 0.01 or bot < 0.99 else "")
        )

        t0 = time.monotonic()
        frames, pairs = self._decode(ctx, cfg, src, pw, ph, duration, starts, (top, bot))
        decode_s = time.monotonic() - t0
        ctx.check_cancelled()

        ctx.progress(0.62, "keyframes: colour, light, composition")
        faces = self._faces(ctx, cfg, len(shots), (top, bot))
        key = [self._keyframe(ctx, cfg, s, faces.get(i), (top, bot)) for i, s in enumerate(shots)]
        ctx.check_cancelled()

        ctx.progress(0.7, "aesthetics")
        t1 = time.monotonic()
        aest, aest_model = self._aesthetics(ctx, cfg, shots, (top, bot))
        aest_s = time.monotonic() - t1

        tag_z = self._tag_z(tags_arr)
        cands = self._slow_candidates(cfg, shots, tag_z, pairs)
        ctx.progress(0.88, f"slow-motion check at the film's frame rate ({len(cands)} shots)")
        t2 = time.monotonic()
        native = self._native(ctx, cfg, src, pw, ph, (top, bot), shots, cands)
        native_s = time.monotonic() - t2

        ctx.progress(0.9, "labelling shots")
        records = self._label(
            cfg, bank, shots, tags_doc, tag_z, frames, pairs, faces, key, aest, native
        )
        mood = [r.pop("_mood") for r in records]

        ctx.progress(0.94, "writing")
        scenes = self._write(
            ctx, cfg, bank, shots, records, mood, frames, pairs, aest_model, duration, tags_doc
        )
        ctx.clear_checkpoint()

        labels = [r["scale"]["label"] for r in records]
        motions = [r["camera"]["label"] for r in records]
        heroes = [i for i, r in enumerate(records) if r["hero"]["on"]]
        slows = [i for i, r in enumerate(records) if r["slow_motion"]["on"]]
        ctx.log(
            f"{len(shots)} shots: decode+flow {decode_s:.0f} s ({len(frames['t'])} frames), "
            f"aesthetics {aest_s:.0f} s ({aest_model}), native-rate check {native_s:.0f} s "
            f"({len(native)} of {len(cands)} candidates); {len(heroes)} hero shots, "
            f"{len(slows)} slow-motion"
        )

        def mix(xs: list[Any]) -> dict[str, int]:
            out: dict[str, int] = {}
            for x in xs:
                if x:
                    out[x] = out.get(x, 0) + 1
            return dict(sorted(out.items(), key=lambda kv: -kv[1]))

        return {
            "files": [SHOTS_JSON, MOOD_JSON],
            "json": SHOTS_JSON,
            "mood": MOOD_JSON,
            "letterbox": [round(top, 4), round(bot, 4)],
            "aesthetic_model": aest_model,
            "metrics": {
                "shots": len(shots),
                "scenes": scenes,
                "frames": len(frames["t"]),
                "pairs": len(pairs["t"]),
                "decode_s": round(decode_s, 1),
                "aesthetic_s": round(aest_s, 1),
                "native_check_s": round(native_s, 1),
                "slow_candidates": len(cands),
                "aesthetic_model": aest_model,
                "scale": mix(labels),
                "camera": mix(motions),
                "hero_shots": len(heroes),
                "slow_motion_shots": len(slows),
                "mean_shot_s": round(float(np.mean([b - a for a, b in spans])), 2)
                if spans
                else None,
            },
        }

    # -- A. letterbox --------------------------------------------------------------------------
    def _letterbox(
        self, ctx: StageContext, shots: list[dict[str, Any]], luma: float
    ) -> tuple[float, float]:
        picks = shots[:: max(1, len(shots) // 80)]
        rows: list[np.ndarray] = []
        for s in picks:
            kf = next((k for k in s["keyframes"] if k["kind"] == "mid"), None)
            if not kf:
                continue
            g = cv2.imread(str(ctx.path(kf["jpg"])), cv2.IMREAD_GRAYSCALE)
            if g is not None:
                rows.append(
                    cv2.resize(g, (64, 180), interpolation=cv2.INTER_AREA).mean(axis=1) / 255.0
                )
        if len(rows) < 5:
            return 0.0, 1.0
        med = np.median(np.stack(rows), axis=0)
        dark = med < luma
        n = len(med)
        top = 0
        while top < n // 3 and dark[top]:
            top += 1
        bot = n
        while bot > 2 * n // 3 and dark[bot - 1]:
            bot -= 1
        return top / n, bot / n

    # -- B. decode pass ------------------------------------------------------------------------
    def _decode(
        self,
        ctx: StageContext,
        cfg: CinematographyConfig,
        src: Path,
        pw: int,
        ph: int,
        duration: float,
        starts: np.ndarray,
        box: tuple[float, float],
    ) -> tuple[dict[str, np.ndarray], dict[str, np.ndarray]]:
        from amm.services.media import MediaCancelled, RawFrames

        top, bot = box
        crop_h = max(2, round(ph * (bot - top) / 2) * 2)
        crop_y = round(ph * top / 2) * 2
        w = cfg.decode_width
        h = max(2, round(w * crop_h / pw / 2) * 2)
        vf = f"crop={pw}:{crop_h}:0:{crop_y},fps={cfg.decode_fps:g},scale={w}:{h}:flags=area"
        fp = vis.FlowParams(**cfg.flow.model_dump())
        dt = 1.0 / cfg.decode_fps
        n_parts = max(1, math.ceil(duration / cfg.part_s))
        # The decode is the slow part and depends only on these inputs, so its parts are a keyed
        # cache: an interrupted run resumes at its first missing part, and re-tuning the label
        # thresholds re-reads them in seconds (same idea as the ASR raw cache, P07).
        src_stat = src.stat()
        key_doc = {
            "v": "flow-1",
            "proxy": [src_stat.st_size, src_stat.st_mtime_ns],
            "vf": vf,
            "flow": cfg.flow.model_dump(),
            "part_s": cfg.part_s,
            "duration": round(duration, 3),
            "starts": hashlib.sha256(np.round(starts, 4).tobytes()).hexdigest(),
        }
        key = hashlib.sha256(json.dumps(key_doc, sort_keys=True).encode()).hexdigest()[:16]
        parts_dir = f"{FLOW_CACHE}/{key}"
        ctx.path(parts_dir).mkdir(parents=True, exist_ok=True)
        self._prune_flow(ctx, key)
        cached = sum(
            1 for k in range(n_parts) if ctx.path(f"{parts_dir}/part_{k:04d}.npz").is_file()
        )
        if cached:
            ctx.log(f"Reusing {cached} of {n_parts} decoded flow part(s) ({key})")
        for k in range(n_parts):
            if ctx.path(f"{parts_dir}/part_{k:04d}.npz").is_file():
                continue
            ctx.check_cancelled()
            a = k * cfg.part_s
            b = min(duration, a + cfg.part_s)
            ft: list[float] = []
            fc: list[np.ndarray] = []
            pt: list[float] = []
            pv: list[tuple[float, ...]] = []
            prev: np.ndarray | None = None
            prev_shot = -1
            j = 0
            reader = RawFrames(
                src,
                vf,
                w,
                h,
                batch=64,
                input_args=["-ss", f"{a:.3f}", "-t", f"{b - a:.3f}"],
                should_stop=lambda: ctx.cancelled,
                on_pid=ctx.track_child,
            )
            try:
                for batch in reader:
                    for rgb in batch:
                        t = a + j * dt
                        j += 1
                        if t >= b:
                            break
                        ft.append(t)
                        fc.append(rgb.reshape(-1, 3).mean(axis=0) / 255.0)
                        g = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)
                        shot = int(np.searchsorted(starts, t + 1e-6, side="right")) - 1
                        if prev is not None and shot == prev_shot:
                            st = vis.flow_stats(vis.farneback(prev, g, fp), dt, fp)
                            pt.append(t)
                            pv.append(
                                (
                                    st.mag,
                                    st.tx,
                                    st.ty,
                                    st.zoom,
                                    st.rot,
                                    st.resid,
                                    st.coverage,
                                    float(shot),
                                )
                            )
                        prev, prev_shot = g, shot
                    frac = (k + min(1.0, (j * dt) / max(b - a, 1e-6))) / n_parts
                    ctx.progress(0.02 + 0.6 * frac, f"flow + colour {int(a + j * dt)} s")
            except MediaCancelled:
                ctx.check_cancelled()
                raise
            finally:
                ctx.track_child(None)
            with ctx.atomic(f"{parts_dir}/part_{k:04d}.npz") as tmp, open(tmp, "wb") as fh:
                np.savez(
                    fh,
                    ft=np.asarray(ft),
                    fc=np.asarray(fc).reshape(-1, 3),
                    pt=np.asarray(pt),
                    pv=np.asarray(pv).reshape(-1, 8),
                )
        fts, fcs, pts, pvs = [], [], [], []
        for k in range(n_parts):
            with np.load(ctx.path(f"{parts_dir}/part_{k:04d}.npz")) as z:
                fts.append(z["ft"])
                fcs.append(z["fc"])
                pts.append(z["pt"])
                pvs.append(z["pv"])
        frames = {"t": np.concatenate(fts), "rgb": np.concatenate(fcs)}
        pv_all = np.concatenate(pvs) if pvs else np.zeros((0, 8))
        pairs = {"t": np.concatenate(pts), "v": pv_all[:, :7], "shot": pv_all[:, 7].astype(int)}
        return frames, pairs

    # -- C. keyframes --------------------------------------------------------------------------
    def _faces(
        self, ctx: StageContext, cfg: CinematographyConfig, n_shots: int, box: tuple[float, float]
    ) -> dict[int, dict[str, float]]:
        """Per shot: the main face's median height (fraction of the picture height), the share
        of face samples with a face, and the main face's median centre."""
        import pyarrow.parquet as pq

        up = ctx.upstream.get("faces") or {}
        rel = up.get("detections")
        if not rel or not ctx.path(rel).is_file():
            return {}
        t = pq.read_table(ctx.path(rel), columns=["t", "shot", "x0", "y0", "x1", "y1", "score"])
        d = {c: t.column(c).to_numpy() for c in t.column_names}
        keep = d["score"] >= cfg.shot_scale.min_face_score
        if not keep.any():
            return {}
        top, bot = box
        ph = max(bot - top, 1e-3)
        hgt = (d["y1"] - d["y0"]) / ph
        cx = (d["x0"] + d["x1"]) / 2
        cy = ((d["y0"] + d["y1"]) / 2 - top) / ph
        fps = float(up.get("fps") or 4.0)
        out: dict[int, dict[str, float]] = {}
        shot = d["shot"]
        for s in np.unique(shot[keep]):
            sel = keep & (shot == s)
            ts = d["t"][sel]
            # main face per sample = the tallest
            order = np.lexsort((-hgt[sel], ts))
            ts_o = ts[order]
            first = np.r_[True, ts_o[1:] != ts_o[:-1]]
            idx = order[first]
            out[int(s)] = {
                "h": float(np.median(hgt[sel][idx])),
                "x": float(np.median(cx[sel][idx])),
                "y": float(np.median(cy[sel][idx])),
                "samples": float(len(idx)),
                "fps": fps,
            }
        return out

    def _keyframe(
        self,
        ctx: StageContext,
        cfg: CinematographyConfig,
        s: dict[str, Any],
        face: dict[str, float] | None,
        box: tuple[float, float],
    ) -> dict[str, Any]:
        kf = next((k for k in s["keyframes"] if k["kind"] == "mid"), None) or (
            s["keyframes"][0] if s["keyframes"] else None
        )
        if not kf:
            return {}
        bgr = cv2.imread(str(ctx.path(kf["jpg"])), cv2.IMREAD_COLOR)
        if bgr is None:
            return {}
        h = bgr.shape[0]
        y0, y1 = round(box[0] * h), max(round(box[0] * h) + 2, round(box[1] * h))
        rgb = cv2.cvtColor(bgr[y0:y1], cv2.COLOR_BGR2RGB)
        lc = cfg.lighting
        tone = vis.tone(rgb, lc.shadow_luma, lc.highlight_luma)
        mean_rgb = rgb.reshape(-1, 3).mean(axis=0) / 255.0
        cct = vis.mccamy_cct(mean_rgb)
        hsv = cv2.cvtColor(rgb, cv2.COLOR_RGB2HSV)
        if face is not None:
            px, py, peak, subject = face["x"], face["y"], 1.0, "face"
        else:
            px, py, peak = vis.saliency_point(rgb)
            subject = "saliency"
        return {
            "palette": vis.palette(rgb, cfg.palette_k),
            "tone": tone,
            "cct": cct,
            "warmth": vis.warmth(mean_rgb),
            "saturation": float(hsv[..., 1].mean()) / 255.0,
            "colourfulness": vis.colourfulness(rgb),
            "lab": vis.mean_lab(rgb),
            "subject": {"x": px, "y": py, "from": subject, "peak": peak},
            "thirds": vis.thirds_score(px, py),
            "centre": vis.centre_score(px, py),
            "symmetry": vis.symmetry(rgb),
            "noise": vis.noise_sigma(rgb),
        }

    # -- D. aesthetics -------------------------------------------------------------------------
    def _aesthetics(
        self,
        ctx: StageContext,
        cfg: CinematographyConfig,
        shots: list[dict[str, Any]],
        box: tuple[float, float],
    ) -> tuple[np.ndarray, str]:

        ac = cfg.aesthetic
        rows = [
            (i, k["jpg"])
            for i, s in enumerate(shots)
            for k in s["keyframes"]
            if k["kind"] in ac.kinds
        ]
        want_doc = [ac.backend, ac.clip_model, ac.clip_pretrained, [r[1] for r in rows]]
        want = hashlib.sha256(json.dumps(want_doc).encode()).hexdigest()[:16]
        cache = ctx.path(AESTHETIC_CACHE)
        vals: np.ndarray | None = None
        name = ""
        if cache.is_file():
            with np.load(cache, allow_pickle=False) as z:
                if str(z["key"]) == want:
                    vals, name = z["vals"], str(z["model"])
        if vals is not None:
            ctx.log(f"Reusing {len(vals)} cached aesthetic scores ({name})")
        else:
            vals, name = self._score_aesthetics(ctx, ac, [ctx.path(r[1]) for r in rows])
            if not name.startswith("heuristic") or ac.backend == "heuristic":
                with ctx.atomic(AESTHETIC_CACHE) as tmp, open(tmp, "wb") as fh:
                    np.savez(fh, key=np.asarray(want), vals=vals, model=np.asarray(name))
        out = np.full(len(shots), np.nan, np.float32)
        idx = np.asarray([i for i, _ in rows], int)
        for i in range(len(shots)):
            v = vals[idx == i]
            v = v[np.isfinite(v)]
            if len(v):
                out[i] = float(v.mean())
        return out, name

    def _score_aesthetics(
        self, ctx: StageContext, ac: AestheticConfig, paths: list[Path]
    ) -> tuple[np.ndarray, str]:
        from amm.core.config import get_settings
        from amm.ml.aesthetic import AestheticUnavailable, load_aesthetic
        from amm.ml.device import resolve_device

        dev = resolve_device(ac.device) if ac.backend == "laion" else "cpu"
        try:
            scorer = load_aesthetic(
                ac.backend, get_settings().amm_model_dir, ac.clip_model, ac.clip_pretrained, dev
            )
        except (AestheticUnavailable, ImportError, OSError, RuntimeError, ValueError) as exc:
            ctx.log(f"Aesthetic model unavailable ({exc}); using the heuristic score", "warning")
            scorer = load_aesthetic("heuristic", Path("."), "", "", "cpu")
        vals = np.full(len(paths), np.nan, np.float32)
        try:
            for i in range(0, len(paths), ac.batch):
                ctx.check_cancelled()
                vals[i : i + ac.batch] = scorer.score(paths[i : i + ac.batch])
                ctx.progress(
                    0.7 + 0.2 * min(1.0, (i + ac.batch) / max(len(paths), 1)),
                    f"aesthetics ({scorer.device})",
                )
        finally:
            scorer.close()
        return vals, scorer.name

    # -- E. labels -----------------------------------------------------------------------------
    @staticmethod
    def _tag_z(arr: dict[str, Any]) -> dict[str, np.ndarray]:
        """Film z-scores of the raw cosine per tag (same ranking as the logit z)."""
        if not arr:
            return {}
        cos = np.asarray(arr["cos"], np.float64)
        ok = ~np.isnan(cos).any(axis=1)
        z = np.full(cos.shape, np.nan)
        if ok.sum() >= 2:
            z[ok] = (cos[ok] - cos[ok].mean(axis=0)) / np.maximum(cos[ok].std(axis=0), 1e-9)
        return {str(t): z[:, j] for j, t in enumerate(arr["tags"])}

    @staticmethod
    def _slow_params(cfg: CinematographyConfig) -> cg.SlowMoParams:
        return cg.SlowMoParams(**cfg.slow_motion.model_dump(exclude={"verify_s", "verify_width"}))

    def _slow_candidates(
        self,
        cfg: CinematographyConfig,
        shots: list[dict[str, Any]],
        tag_z: dict[str, np.ndarray],
        pairs: dict[str, np.ndarray],
    ) -> list[int]:
        """Shots that are slow motion before the native-frame-rate check (only those can end up
        ON, so only those are re-read)."""
        smp = self._slow_params(cfg)
        arr = tag_z.get("slow_motion")
        by_shot = np.asarray(pairs["shot"])
        out = []
        for i in range(len(shots)):
            z = float(arr[i]) if arr is not None and np.isfinite(arr[i]) else None
            pv = pairs["v"][by_shot == i]
            pv6 = pv[:, :6] if len(pv) else np.zeros((0, 6))
            if cg.slow_motion(z, pv6, smp)["on"]:
                out.append(i)
        return out

    def _native(
        self,
        ctx: StageContext,
        cfg: CinematographyConfig,
        src: Path,
        pw: int,
        ph: int,
        box: tuple[float, float],
        shots: list[dict[str, Any]],
        cands: list[int],
    ) -> dict[int, cg.NativeMotion]:
        """Consecutive frames at the proxy's own rate, `verify_s` around each candidate's middle."""
        from amm.services.media import MediaCancelled, RawFrames

        fps = float(ctx.upstream["proxy"].get("fps") or 24.0)
        top, bot = box
        crop_h = max(2, round(ph * (bot - top) / 2) * 2)
        crop_y = round(ph * top / 2) * 2
        w = cfg.slow_motion.verify_width
        h = max(2, round(w * crop_h / pw / 2) * 2)
        vf = f"crop={pw}:{crop_h}:0:{crop_y},scale={w}:{h}:flags=area"
        fp = vis.FlowParams(**cfg.flow.model_dump())
        out: dict[int, cg.NativeMotion] = {}
        for n, i in enumerate(cands):
            ctx.check_cancelled()
            a, b = float(shots[i]["start_s"]), float(shots[i]["end_s"])
            m = (a + b) / 2
            # stay clear of the cut on both sides: a dissolve frame is no motion
            s0 = max(a + 0.05, m - cfg.slow_motion.verify_s / 2)
            s1 = min(b - 0.05, m + cfg.slow_motion.verify_s / 2)
            if s1 - s0 < 3.5 / fps:
                continue
            try:
                frames = [
                    f
                    for batch in RawFrames(
                        src,
                        vf,
                        w,
                        h,
                        batch=64,
                        input_args=["-ss", f"{s0:.3f}", "-t", f"{s1 - s0:.3f}"],
                        gray=True,
                        should_stop=lambda: ctx.cancelled,
                        on_pid=ctx.track_child,
                    )
                    for f in batch
                ]
            except MediaCancelled:
                ctx.check_cancelled()
                raise
            finally:
                ctx.track_child(None)
            got = vis.native_motion(np.asarray(frames), fps, fp) if frames else None
            if got is not None:
                out[i] = cg.NativeMotion(got[0], got[1], len(frames), fps)
            ctx.progress(0.88 + 0.02 * (n + 1) / max(len(cands), 1))
        return out

    def _label(
        self,
        cfg: CinematographyConfig,
        bank: Any,
        shots: list[dict[str, Any]],
        tags_doc: dict[str, Any],
        tag_z: dict[str, np.ndarray],
        frames: dict[str, np.ndarray],
        pairs: dict[str, np.ndarray],
        faces: dict[int, dict[str, float]],
        key: list[dict[str, Any]],
        aest: np.ndarray,
        native: dict[int, cg.NativeMotion] | None = None,
    ) -> list[dict[str, Any]]:
        sp = cg.ScaleParams(
            cfg.shot_scale.face_bins, cfg.shot_scale.face_weight, cfg.shot_scale.min_face_share
        )
        cp = cg.CameraParams(**cfg.camera.model_dump())
        lp = cg.LightingParams(
            cfg.lighting.low_luma,
            cfg.lighting.low_shadows,
            cfg.lighting.high_luma,
            cfg.lighting.high_shadows_max,
        )
        smp = self._slow_params(cfg)
        native = native or {}
        hp = cg.HeroParams(**cfg.hero.model_dump())
        recs = tags_doc.get("shots") or []
        cues = {k: (c.weight, c.families) for k, c in bank.cues.items().items()}
        by_shot = np.asarray(pairs["shot"])
        out: list[dict[str, Any]] = []
        for i, s in enumerate(shots):
            rec = recs[i] if i < len(recs) else {}
            single = rec.get("single") or {}
            on = rec.get("on") or {}
            pv = pairs["v"][by_shot == i]
            pv6 = pv[:, :6] if len(pv) else np.zeros((0, 6))

            def shares(g: str, single: dict[str, Any] = single) -> dict[str, float]:
                return {t: float(v) for t, v in (single.get(g) or {}).get("top", [])}

            def z(tag: str, i: int = i) -> float | None:
                arr = tag_z.get(tag)
                return None if arr is None or not np.isfinite(arr[i]) else float(arr[i])

            face = faces.get(i)
            dur = max(1e-3, float(s["end_s"]) - float(s["start_s"]))
            fps = face["fps"] if face else 4.0
            face_share = min(1.0, face["samples"] / max(1.0, dur * fps)) if face else 0.0
            scale = cg.shot_scale(
                self._full_group(tags_doc, i, "shot_scale"),
                face["h"] if face else None,
                face_share,
                sp,
            )
            angle_shares = self._full_group(tags_doc, i, "camera_angle") or {}
            angle = (single.get("camera_angle") or {}).get("tag")
            aerial_p = float(on.get("aerial", 0.0)) if "aerial" in on else 0.0
            cam = cg.camera_motion(pv6, aerial_p, scale["label"], cp)
            mag = float(np.median(pv[:, 0])) if len(pv) else None
            subj = float(np.median(pv[:, 5])) if len(pv) else None
            energy = 1 - math.exp(-mag / cfg.motion_energy_scale) if mag is not None else None
            slow = cg.slow_motion(z("slow_motion"), pv6, smp, native.get(i))
            crowd = (single.get("crowd") or {}).get("tag")
            single_subject = 1.0 if crowd == "one" else 0.0
            # someone on screen: a face (P09) or SigLIP counting people
            person = face_share > 0 or crowd not in (None, "none")
            hero = cg.hero_shot(
                float(angle_shares.get("low", 0.0)),
                float(slow["score"] or 0.0),
                z("hero_pose"),
                single_subject,
                hp,
                person=person,
            )
            k = key[i]
            light = (
                cg.lighting_key(k["tone"].luma, k["tone"].shadows, k["tone"].range_, lp)
                if k
                else {"label": None}
            )
            mc = cfg.mood
            cue_strength = {
                "low_key": float(light.get("low") or 0.0),
                "high_key": float(light.get("high") or 0.0),
                "warm_saturated": float(
                    bool(k) and k["warmth"] >= mc.warm and k["saturation"] >= mc.saturation
                ),
                "cool_desaturated": float(
                    bool(k) and k["warmth"] <= mc.cool and k["saturation"] < mc.saturation
                ),
                "hero_shot": float(hero["score"] or 0.0),
                "high_motion": cg.ramp(energy or 0.0, *mc.motion),
            }
            mood = cg.mood_vector(
                self._full_group(tags_doc, i, "mood") or {},
                bank.mood_families,
                cue_strength,
                cues,
                list(on),
                bank.cues.tags,
                bank.cues.tag_weight,
            )
            r: dict[str, Any] = {
                "idx": i,
                "scale": scale,
                "angle": {
                    "label": angle,
                    "scores": {t: round(v, 3) for t, v in angle_shares.items()},
                    "rationale": "SigLIP camera-angle prompts",
                },
                "camera": cam,
                "motion": {
                    "energy": cg._r(energy, 3),
                    "mean": cg._r(mag),
                    "subject": cg._r(subj),
                    "coverage": cg._r(float(np.median(pv[:, 6])) if len(pv) else None, 3),
                    "unit": "frame widths / s",
                },
                "slow_motion": slow,
                "hero": hero,
                "lighting": light,
                "aesthetic": cg._r(float(aest[i]), 3) if np.isfinite(aest[i]) else None,
                "_mood": mood,
            }
            if k:
                r |= {
                    "color": {
                        "palette": [{"hex": hx, "share": sh} for hx, sh in k["palette"]],
                        "temperature_k": cg._r(k["cct"], 0),
                        "warmth": cg._r(k["warmth"], 3),
                        "saturation": cg._r(k["saturation"], 3),
                        "colourfulness": cg._r(k["colourfulness"], 3),
                        "contrast": cg._r(k["tone"].rms_contrast, 3),
                        "range": cg._r(k["tone"].range_, 3),
                        "lab": [cg._r(v, 2) for v in k["lab"]],
                    },
                    "composition": {
                        "subject": {
                            kk: (cg._r(v, 3) if isinstance(v, float) else v)
                            for kk, v in k["subject"].items()
                        },
                        "thirds": cg._r(k["thirds"], 3),
                        "centre": cg._r(k["centre"], 3),
                        "symmetry": cg._r(k["symmetry"], 3),
                    },
                    "quality": {
                        "sharpness": s["stats"].get("sharpness"),
                        "noise_sigma": cg._r(k["noise"], 2),
                    },
                }
            r["mood"] = mood
            out.append(r)
        return out

    @staticmethod
    def _full_group(tags_doc: dict[str, Any], i: int, g: str) -> dict[str, float] | None:
        recs = tags_doc.get("shots") or []
        if i >= len(recs):
            return None
        grp = (recs[i].get("single") or {}).get(g)
        return {t: float(v) for t, v in grp["top"]} if grp else None

    # -- F. store ------------------------------------------------------------------------------
    def _write(
        self,
        ctx: StageContext,
        cfg: CinematographyConfig,
        bank: Any,
        shots: list[dict[str, Any]],
        records: list[dict[str, Any]],
        mood: list[dict[str, float]],
        frames: dict[str, np.ndarray],
        pairs: dict[str, np.ndarray],
        aest_model: str,
        duration: float,
        tags_doc: dict[str, Any],
    ) -> int:
        from sqlalchemy import select, update

        from amm.db.models import Scene, Shot
        from amm.services.series import write_series

        spans = [(float(s["start_s"]), float(s["end_s"])) for s in shots]
        doc = {"version": self.version, "aesthetic_model": aest_model, "shots": records}
        with ctx.atomic(SHOTS_JSON) as tmp:
            Path(tmp).write_text(json.dumps(doc, separators=(",", ":")))
        mdoc = {"version": self.version, "spans": spans, "vectors": mood}
        with ctx.atomic(MOOD_JSON) as tmp:
            Path(tmp).write_text(json.dumps(mdoc, separators=(",", ":")))

        # series
        hz = cfg.series_hz
        n = max(1, math.ceil(duration * hz))
        tb = np.arange(n) / hz

        def bucket(t: np.ndarray, v: np.ndarray) -> np.ndarray:
            out = np.full((n, v.shape[1]), np.nan)
            if not len(t):
                return out
            k = np.clip((t * hz).astype(int), 0, n - 1)
            s = np.zeros((n, v.shape[1]))
            c = np.zeros(n)
            np.add.at(s, k, v)
            np.add.at(c, k, 1)
            has = c > 0
            out[has] = s[has] / c[has, None]
            return out

        mv = bucket(
            pairs["t"],
            np.column_stack(
                [pairs["v"][:, 0], np.hypot(pairs["v"][:, 1], pairs["v"][:, 2]), pairs["v"][:, 5]]
            )
            if len(pairs["t"])
            else np.zeros((0, 3)),
        )
        energy = 1 - np.exp(-mv[:, 0] / cfg.motion_energy_scale)
        cv_ = bucket(frames["t"], frames["rgb"]) if len(frames["t"]) else np.full((n, 3), np.nan)
        warm = np.array([vis.warmth(c) if np.isfinite(c).all() else np.nan for c in cv_])
        tc, rate = cg.cut_rate([a for a, _ in spans], duration, 1.0, cfg.cut_rate_sigma_s)
        ta = np.arange(max(1, math.ceil(duration)), dtype=np.float64)
        sh = np.searchsorted(np.asarray([a for a, _ in spans]), ta + 0.5, side="right") - 1
        av = np.array(
            [
                records[j]["aesthetic"]
                if 0 <= j < len(records) and records[j]["aesthetic"] is not None
                else np.nan
                for j in sh
            ],
            dtype=np.float64,
        )
        hero = np.array(
            [
                float(records[j]["hero"]["score"] or 0.0) if 0 <= j < len(records) else np.nan
                for j in sh
            ]
        )

        scene_vis = self._scenes(ctx, cfg, bank, spans, records, mood, tags_doc)
        with ctx.db() as s:
            write_series(
                s,
                ctx.movie_dir,
                ctx.movie.id,
                SERIES_MOTION,
                tb,
                {"energy": energy, "camera": mv[:, 1], "subject": mv[:, 2]},
                resolution_hz=hz,
                stage_version=self.version,
                extra_summary={"unit": "frame widths / s", "energy_scale": cfg.motion_energy_scale},
            )
            write_series(
                s,
                ctx.movie_dir,
                ctx.movie.id,
                SERIES_COLOR,
                tb,
                {"r": cv_[:, 0], "g": cv_[:, 1], "b": cv_[:, 2], "warmth": warm},
                resolution_hz=hz,
                stage_version=self.version,
                extra_summary={"kind": "barcode"},
            )
            write_series(
                s,
                ctx.movie_dir,
                ctx.movie.id,
                SERIES_CUTS,
                tc,
                {"cuts_per_min": rate},
                resolution_hz=1.0,
                stage_version=self.version,
                extra_summary={"sigma_s": cfg.cut_rate_sigma_s},
            )
            write_series(
                s,
                ctx.movie_dir,
                ctx.movie.id,
                SERIES_AESTHETIC,
                ta,
                {"aesthetic": av, "hero": hero},
                resolution_hz=1.0,
                stage_version=self.version,
                extra_summary={"model": aest_model, "range": [1, 10]},
            )
            ids: dict[int, int] = {
                int(i): int(sid)
                for i, sid in s.execute(
                    select(Shot.idx, Shot.id).where(Shot.movie_id == ctx.movie.id)
                ).all()
            }
            for r in records:
                sid = ids.get(r["idx"])
                if sid is None:
                    continue
                s.execute(
                    update(Shot)
                    .where(Shot.id == sid)
                    .values(
                        shot_type=r["scale"]["label"],
                        camera_motion=r["camera"]["label"],
                        motion_energy=r["motion"]["energy"],
                        color_palette=(r.get("color") or {}).get("palette", []),
                        aesthetic_score=r["aesthetic"],
                        cinematography=r,
                    )
                )
            for sid, v in scene_vis.items():
                s.execute(update(Scene).where(Scene.id == sid).values(visual=v))
        return len(scene_vis)

    def _scenes(
        self,
        ctx: StageContext,
        cfg: CinematographyConfig,
        bank: Any,
        spans: list[tuple[float, float]],
        records: list[dict[str, Any]],
        mood: list[dict[str, float]],
        tags_doc: dict[str, Any],
    ) -> dict[int, dict[str, Any]]:
        from sqlalchemy import select

        from amm.db.models import Scene

        with ctx.db() as s:
            scenes = [
                (r.id, r.idx, float(r.start_s), float(r.end_s))
                for r in s.scalars(
                    select(Scene).where(Scene.movie_id == ctx.movie.id).order_by(Scene.idx)
                )
            ]
        tag_scenes = {int(d["id"]): d for d in tags_doc.get("scenes") or []}
        out: dict[int, dict[str, Any]] = {}
        starts = np.asarray([a for a, _ in spans])
        for sid, _idx, a, b in scenes:
            i0 = max(0, int(np.searchsorted(starts, a + 1e-6, side="right")) - 1)
            sel = [
                j
                for j in range(i0, len(spans))
                if spans[j][0] < b - 1e-6 and spans[j][1] > a + 1e-6
            ]
            w = [max(0.0, min(spans[j][1], b) - max(spans[j][0], a)) for j in sel]
            labs = [tuple(records[j]["color"]["lab"]) for j in sel if records[j].get("color")]
            lw = [w[k] for k, j in enumerate(sel) if records[j].get("color")]
            grade = cg.grading_consistency(labs, lw, cfg.grading_scale_l, cfg.grading_scale_ab)
            scale_mix: dict[str, float] = {}
            cam_mix: dict[str, float] = {}
            pal: dict[str, float] = {}
            for k, j in enumerate(sel):
                r = records[j]
                if r["scale"]["label"]:
                    scale_mix[r["scale"]["label"]] = scale_mix.get(r["scale"]["label"], 0) + w[k]
                cam_mix[r["camera"]["label"]] = cam_mix.get(r["camera"]["label"], 0) + w[k]
                for p in (r.get("color") or {}).get("palette", [])[:3]:
                    pal[p["hex"]] = pal.get(p["hex"], 0) + w[k] * p["share"]
            tot = max(sum(w), 1e-9)
            aest = [
                (records[j]["aesthetic"], w[k])
                for k, j in enumerate(sel)
                if records[j]["aesthetic"] is not None
            ]
            heroes = [j for j in sel if records[j]["hero"]["on"]]
            slows = [j for j in sel if records[j]["slow_motion"]["on"]]
            vm = cg.scene_mood([spans[j] for j in sel], [mood[j] for j in sel], (a, b))
            out[sid] = {
                "tags": {k: v for k, v in tag_scenes.get(sid, {}).items() if k in ("single", "on")},
                "shots": len(sel),
                "cut_rate": round(max(0, len(sel) - 1) / max((b - a) / 60.0, 1e-6), 2),
                "mean_shot_s": round(tot / max(len(sel), 1), 2),
                "scale_mix": {
                    k: round(v / tot, 3) for k, v in sorted(scale_mix.items(), key=lambda x: -x[1])
                },
                "camera_mix": {
                    k: round(v / tot, 3) for k, v in sorted(cam_mix.items(), key=lambda x: -x[1])
                },
                "palette": [
                    {"hex": h, "share": round(v / tot, 3)}
                    for h, v in sorted(pal.items(), key=lambda x: -x[1])[:5]
                ],
                "grading": grade,
                "aesthetic": round(
                    sum(v * ww for v, ww in aest) / max(sum(ww for _, ww in aest), 1e-9), 3
                )
                if aest
                else None,
                "hero_shots": [
                    {"idx": j, "t": round(spans[j][0], 2), "score": records[j]["hero"]["score"]}
                    for j in heroes
                ],
                "slow_motion_shots": len(slows),
                "mood": vm,
            }
        return out


# --------------------------------------------------------------------------------------------
# visual mood → emotion fusion (the P11 hook)
# --------------------------------------------------------------------------------------------
def _register_mood_provider() -> None:
    from collections.abc import Mapping, Sequence

    from amm.services.emotion_fusion import visual_mood

    @visual_mood("cinematography")
    def provider(
        ctx: Any, spans: Sequence[tuple[float, float]]
    ) -> list[Mapping[str, float] | None]:
        """Per scene: overlap-weighted mean of the shots' mood vectors (SigLIP mood prompts +
        lighting / colour / hero-shot / motion cues + mood-bearing tags)."""
        up = (ctx.upstream or {}).get("cinematography") or {}
        rel = up.get("mood")
        if not rel or not ctx.path(rel).is_file():
            return [None] * len(spans)
        doc = json.loads(ctx.path(rel).read_text())
        shot_spans = [(float(a), float(b)) for a, b in doc["spans"]]
        return [cg.scene_mood(shot_spans, doc["vectors"], sp) for sp in spans]


_register_mood_provider()
