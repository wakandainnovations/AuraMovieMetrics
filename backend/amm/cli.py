"""`amm` command line: serve, worker, analyze, rerun, cancel, jobs, eval-boundaries, benchmark,
validate, features, rating, persona, db upgrade, doctor."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import typer
from rich.console import Console
from rich.table import Table

from amm.core.config import REPO_ROOT, get_settings
from amm.core.logging import configure_logging

app = typer.Typer(help="AuraMovieMetrics backend CLI.", no_args_is_help=True)
db_app = typer.Typer(help="Database commands.", no_args_is_help=True)
app.add_typer(db_app, name="db")
bench_app = typer.Typer(
    help="Benchmark library: analysed movies marked as references (hit / average / flop).",
    no_args_is_help=True,
)
app.add_typer(bench_app, name="benchmark")
validate_app = typer.Typer(
    help="Social validation (P18): link posts, tune weights, report.", no_args_is_help=True
)
app.add_typer(validate_app, name="validate")
models_app = typer.Typer(help="Model weights: list and download.", no_args_is_help=True)
app.add_typer(models_app, name="models")
features_app = typer.Typer(
    help="AuraPredictor features (P19): export, regenerate docs/FEATURES.md, send.",
    no_args_is_help=True,
)
app.add_typer(features_app, name="features")
rating_app = typer.Typer(
    help="Rating outlook (P22): IMDb-style estimate, real ratings, calibration, films to run.",
    no_args_is_help=True,
)
app.add_typer(rating_app, name="rating")
console = Console()

BACKEND_DIR = Path(__file__).resolve().parents[1]


@app.command()
def serve(
    host: str | None = typer.Option(None, help="Bind host (default AMM_HOST)."),
    port: int | None = typer.Option(None, help="Port (default AMM_PORT, 8090)."),
    reload: bool = typer.Option(False, help="Auto-reload on code changes (dev)."),
) -> None:
    """Run the API server."""
    import uvicorn

    settings = get_settings()
    configure_logging(settings)
    uvicorn.run(
        "amm.api.app:app",
        host=host or settings.amm_host,
        port=port or settings.amm_port,
        reload=reload,
        reload_dirs=[str(BACKEND_DIR / "amm")] if reload else None,
        log_level=settings.amm_log_level.lower(),
    )


@app.command()
def worker(
    once: bool = typer.Option(False, help="Run at most one queued job, then exit."),
) -> None:
    """Run a pipeline worker: claims queued jobs (SKIP LOCKED) and resumes orphaned ones.

    Start several for parallelism; gpu-heavy stages still run one at a time. Ctrl-C re-queues
    the current job so the next worker resumes it.
    """
    from amm.core.db import _session_factory
    from amm.pipeline import default_registry
    from amm.pipeline.profiles import get_pipeline_config
    from amm.pipeline.worker import Worker

    settings = get_settings()
    configure_logging(settings)
    registry, pconfig = default_registry(), get_pipeline_config()
    pconfig.validate(registry)
    w = Worker(_session_factory(), settings, registry, pconfig)
    w.install_signal_handlers()
    console.print(
        f"[green]worker[/] {w.worker_id} · stages: {' → '.join(registry.names)} · "
        f"data dir {settings.amm_data_dir}"
    )
    w.run_forever(once=once)


@app.command()
def analyze(
    path: str = typer.Argument(..., help="Absolute path to the movie file (read only)."),
    profile: str = typer.Option("standard", help="fast | standard | deep"),
    language: str | None = typer.Option(None, help="Language hint, ISO 639-1 (e.g. te)."),
    audio: int | None = typer.Option(
        None, "--audio", help="Audio track to analyse (ffprobe stream index)."
    ),
) -> None:
    """Add a movie and queue its analysis (same rules as the UI's Analyze dialog)."""
    from amm.core.db import session_scope
    from amm.pipeline import default_registry
    from amm.pipeline.profiles import get_pipeline_config
    from amm.services import movies as svc

    settings = get_settings()
    with session_scope() as s:
        try:
            sub = svc.submit_movie(
                s,
                settings,
                default_registry(),
                get_pipeline_config(),
                source_path=path,
                profile=profile,
                language_hint=language,
                audio_stream=audio,
            )
        except svc.SubmitError as exc:
            console.print(f"[red]✗[/] {exc.field}: {exc.message}")
            raise typer.Exit(2) from None
        except svc.DuplicateMovieError as exc:
            console.print(f"[yellow]![/] {exc}")
            raise typer.Exit(3) from None
        console.print(
            f"[green]✓[/] movie #{sub.movie.id} “{sub.movie.title}” queued as job #{sub.job.id}"
        )


@app.command("openapi")
def openapi(
    out: Path = typer.Option(REPO_ROOT / "docs" / "openapi.json", help="Where to write it."),
) -> None:
    """Export the API's OpenAPI document (docs/openapi.json; `make openapi`)."""
    from amm.api.contract import openapi_text

    out.write_text(openapi_text(), encoding="utf-8")
    console.print(f"[green]✓[/] {out}")


@models_app.command("list")
def models_list() -> None:
    """Every model, its size, its licence and whether it is on this machine."""
    from amm.services import setup

    t = Table("", "id", "size", "licence", "profiles", "used for")
    for m in setup.models_status(get_settings()):
        ok = "[green]✓[/]" if m["status"] == "ready" else "[yellow]-[/]"
        t.add_row(ok, m["id"], f"{m['size_mb']:,} MB", m["licence"], ", ".join(m["profiles"]),
                  m["used_for"])  # fmt: skip
    console.print(t)


@models_app.command("download")
def models_download(
    ids: list[str] = typer.Argument(None, help="Model ids (default: the profile's)."),
    profile: str = typer.Option("standard", help="fast | standard | deep"),
) -> None:
    """Download missing models now instead of during the first analysis."""
    from amm.services import setup

    settings, known = get_settings(), setup.catalog()
    if unknown := [i for i in ids or [] if i not in known]:
        typer.echo(f"unknown model(s): {', '.join(unknown)}", err=True)
        raise typer.Exit(2)
    todo = [known[i] for i in ids] if ids else [
        m for m in setup.applicable() if profile in m.profiles]  # fmt: skip
    for m in todo:
        if setup.is_present(m, settings):
            console.print(f"[green]✓[/] {m.id} already here")
            continue
        console.print(f"↓ {m.id} ({m.size_mb:,} MB)")
        try:
            setup.download(m, settings)
        except Exception as exc:
            typer.echo(f"{m.id}: {exc}", err=True)
            raise typer.Exit(1) from None
        console.print(f"[green]✓[/] {m.id}")


@app.command()
def rerun(
    movie: int = typer.Option(..., "--movie", help="Movie id."),
    stage: str = typer.Option(..., "--stage", help="Stage name (see `amm jobs --stages`)."),
    downstream: bool = typer.Option(False, "--downstream", help="Also re-run dependents."),
    refresh_upstream: bool = typer.Option(
        False,
        "--refresh-upstream",
        help="Also re-run earlier stages whose settings or code changed (can take hours).",
    ),
) -> None:
    """Force a stage to run again (and its dependents with --downstream). Finished earlier stages
    are kept as they are."""
    from amm.core.db import session_scope
    from amm.db.models import Movie
    from amm.pipeline import default_registry
    from amm.services import movies as svc

    with session_scope() as s:
        m = s.get(Movie, movie)
        if m is None:
            console.print(f"[red]✗[/] movie {movie} not found")
            raise typer.Exit(2)
        try:
            job = svc.rerun_stage(
                s,
                default_registry(),
                m,
                stage,
                downstream=downstream,
                refresh_upstream=refresh_upstream,
            )
        except (svc.SubmitError, svc.ConflictError) as exc:
            console.print(f"[red]✗[/] {exc}")
            raise typer.Exit(2) from None
        console.print(
            f"[green]✓[/] job #{job.id} queued: {', '.join(job.params['stages'])} "
            f"(forced: {', '.join(job.params['force'])})"
        )


@app.command()
def cancel(job: int = typer.Argument(..., help="Job id.")) -> None:
    """Cancel a queued or running job."""
    from amm.core.db import session_scope
    from amm.db.models import Job
    from amm.pipeline.queue import request_cancel

    with session_scope() as s:
        j = s.get(Job, job)
        if j is None:
            console.print(f"[red]✗[/] job {job} not found")
            raise typer.Exit(2)
        request_cancel(s, j)
        console.print(
            f"job #{j.id}: {j.status}" + (" (cancel requested)" if j.status == "running" else "")
        )


@app.command()
def jobs(
    all_: bool = typer.Option(False, "--all", help="Include finished jobs."),
    stages: bool = typer.Option(False, "--stages", help="List the registered stages instead."),
) -> None:
    """List active jobs (or --all recent ones)."""
    from amm.core.db import session_scope
    from amm.pipeline import default_registry
    from amm.pipeline.profiles import get_pipeline_config
    from amm.services.jobs import active_summaries

    if stages:
        reg = default_registry()
        for n in reg.names:
            c = reg.get(n)
            deps = ", ".join(c.depends_on) or "—"
            console.print(f"[bold]{n}[/] v{c.version} ({c.resource}) ← {deps}: {c.description}")
        return
    with session_scope() as s:
        items = active_summaries(s, get_pipeline_config(), status="all" if all_ else "active")
    table = Table(box=None)
    for col in ("job", "movie", "kind", "status", "stage", "progress", "eta"):
        table.add_column(col)
    for j in items:
        table.add_row(
            str(j["id"]),
            j["movie_title"] or "—",
            j["kind"],
            j["status"],
            j["stage"] or "—",
            f"{j['progress'] * 100:.0f}%",
            f"{j['eta_s']}s" if j["eta_s"] is not None else "—",
        )
    console.print(table if items else "no jobs")


@app.command("eval-boundaries")
def eval_boundaries(
    labels: Path = typer.Argument(..., exists=True, dir_okay=False, help="Label file (YAML)."),
    movie: int = typer.Option(..., "--movie", "-m", help="Movie id whose results to score."),
    tolerance: float | None = typer.Option(None, help="Seconds (default: the file's, else 1)."),
    as_json: bool = typer.Option(False, "--json", help="Print the full report as JSON."),
) -> None:
    """Score a movie's shots/scenes/credits regions against a hand-labelled boundary file
    (precision / recall / F1 at ±tolerance; region IoU). Format: docs/LABELING.md."""
    import json as _json

    from sqlalchemy import select

    from amm.core.db import session_scope
    from amm.db.models import Region, Scene, Shot
    from amm.services.evaluation import LabelError, LabelRegion, evaluate, load_labels

    try:
        lab = load_labels(labels)
    except LabelError as exc:
        console.print(f"[red]✗[/] {exc}")
        raise typer.Exit(2) from None
    with session_scope() as s:
        shots = list(
            s.scalars(select(Shot.start_s).where(Shot.movie_id == movie).order_by(Shot.idx))
        )
        scenes = list(
            s.scalars(select(Scene.start_s).where(Scene.movie_id == movie).order_by(Scene.idx))
        )
        regions = [
            LabelRegion(r.kind, r.start_s, r.end_s)
            for r in s.scalars(select(Region).where(Region.movie_id == movie))
        ]
    if not shots:
        console.print(f"[red]✗[/] movie {movie} has no shots yet (run the shots stage)")
        raise typer.Exit(1)
    report = evaluate(lab, shots[1:], scenes[1:] if scenes else None, regions, tolerance)
    if as_json:
        console.print_json(_json.dumps(report))
        return
    table = Table(box=None)
    for col in ("level", "pred", "labels", "TP", "precision", "recall", "F1", "mean |Δ| s"):
        table.add_column(col, justify="right" if col != "level" else "left")
    for level in ("shots", "scenes"):
        r = report.get(level)
        if r:
            off = r["mean_abs_offset_s"]
            table.add_row(
                level,
                str(r["n_pred"]),
                str(r["n_true"]),
                str(r["tp"]),
                f"{r['precision']:.3f}",
                f"{r['recall']:.3f}",
                f"{r['f1']:.3f}",
                "—" if off is None else f"{off:.3f}",
            )
    console.print(f"[bold]{labels.name}[/] vs movie {movie} @ ±{report['tolerance_s']:g} s")
    console.print(table)
    for k, v in (report.get("regions") or {}).items():
        console.print(f"  region {k}: {v}")
    for level in ("shots", "scenes"):
        r = report.get(level)
        if r and (r["misses"] or r["false_positives"]):
            miss = ", ".join(f"{t:.2f}" for t in r["misses"][:20])
            fp = ", ".join(f"{t:.2f}" for t in r["false_positives"][:20])
            console.print(f"  {level} misses: {miss or '—'}")
            console.print(f"  {level} false positives: {fp or '—'}")


@bench_app.command("add")
def benchmark_add(
    movie: list[int] = typer.Option(..., "--movie", help="Movie id (repeatable)."),
    label: str | None = typer.Option(
        None, help="hit | average | flop | unknown (default: from AuraPredictor's box office)."
    ),
    note: str | None = typer.Option(None, help="Free-text note."),
) -> None:
    """Mark analysed movies as references; the label comes from AuraPredictor when not given."""
    from amm.core.db import session_scope
    from amm.services import benchmarks as bm

    with session_scope() as s:
        for mid in movie:
            try:
                b = bm.add(s, mid, label=label, note=note)
            except bm.BenchmarkError as exc:
                console.print(f"[red]✗[/] {exc}")
                raise typer.Exit(2) from None
            o = b.outcome or {}
            src = (
                f"{o.get('table')}: {o.get('matched', {}).get('movie_name')} "
                f"({o.get('matched', {}).get('release_date')})"
                if o
                else b.source
            )
            console.print(f"[green]✓[/] movie {mid}: [bold]{b.label}[/] ({src})")


@bench_app.command("remove")
def benchmark_remove(movie: int = typer.Option(..., "--movie", help="Movie id.")) -> None:
    """Take a movie out of the benchmark library."""
    from amm.core.db import session_scope
    from amm.services import benchmarks as bm

    with session_scope() as s:
        ok = bm.remove(s, movie)
    console.print(f"[green]✓[/] removed {movie}" if ok else f"movie {movie} is not a benchmark")


@bench_app.command("list")
def benchmark_list() -> None:
    """List the benchmark library."""
    from amm.core.db import session_scope
    from amm.services import benchmarks as bm

    with session_scope() as s:
        items = bm.listing(s)
    table = Table(box=None)
    for col in ("movie", "title", "year", "label", "source", "revenue/budget", "scored"):
        table.add_column(col)
    for b in items:
        rbr = (b["outcome"] or {}).get("revenue_budget_ratio")
        table.add_row(
            str(b["movie_id"]),
            b["title"],
            str(b["year"] or "—"),
            b["label"],
            b["source"],
            "—" if rbr is None else f"{rbr:.2f}",
            "yes" if b["scored"] else "no",
        )
    console.print(table if items else "no benchmarks (amm benchmark add --movie <id>)")


@validate_app.command("link")
def validate_link(movie: int = typer.Option(..., "--movie", help="Movie id.")) -> None:
    """Re-read AuraSocialMediaService and re-link + re-validate one film (queues a job)."""
    from amm.core.db import session_scope
    from amm.db.models import Movie
    from amm.pipeline import default_registry
    from amm.services import movies as svc

    with session_scope() as s:
        m = s.get(Movie, movie)
        if m is None:
            console.print(f"[red]✗[/] movie {movie} not found")
            raise typer.Exit(2)
        try:
            job = svc.rerun_stage(s, default_registry(), m, "social_link", downstream=True)
        except (svc.SubmitError, svc.ConflictError) as exc:
            console.print(f"[red]✗[/] {exc}")
            raise typer.Exit(2) from None
        console.print(f"[green]✓[/] job #{job.id} queued: {', '.join(job.params['stages'])}")


@validate_app.command("tune")
def validate_tune(
    kind: list[str] = typer.Option(
        None, "--kind", help="scene_emotion and/or audience_stimulus (default both)."
    ),
    note: str = typer.Option(None, "--note"),
    activate: bool = typer.Option(False, "--activate", help="Activate proposals that improve."),
) -> None:
    """Fit weight proposals on validation + annotation data and print the before/after report."""
    from amm.core.config import get_settings
    from amm.core.db import session_scope
    from amm.services import tuning_run as tr

    st = get_settings()
    with session_scope() as s:
        rows = tr.run(s, st, tuple(kind or tr.KINDS), note)
        for r in rows:
            rep = r.report or {}
            console.print(f"[bold]{r.version}[/] ({r.n_samples} samples): {rep.get('status')}")
            console.print(f"  {rep.get('rationale')}")
            for k, ch in (rep.get("changes") or {}).items():
                console.print(f"  {k}: {ch['from']} → {ch['to']}")
            if activate and rep.get("status") == "improves":
                tr.activate(s, st, r.id)
                console.print("  [green]✓[/] activated: re-run scene_scores / audience_model")


@validate_app.command("report")
def validate_report(
    movie: int = typer.Option(None, "--movie", help="Movie id (default all)."),
) -> None:
    """Print rank correlations per level (and across films)."""
    import json

    from sqlalchemy import select

    from amm.core.config import get_settings
    from amm.core.db import session_scope
    from amm.core.storage import movie_dir
    from amm.db.models import Movie
    from amm.stages.social import VALIDATION_JSON

    st = get_settings()
    with session_scope() as s:
        q = select(Movie).where(Movie.kind == "film").order_by(Movie.id)
        if movie is not None:
            q = q.where(Movie.id == movie)
        for m in s.scalars(q):
            p = movie_dir(st.amm_data_dir, m.id) / VALIDATION_JSON
            if not p.is_file():
                continue
            doc = json.loads(p.read_text())
            if not doc.get("available"):
                console.print(f"#{m.id} {m.title}: no social data")
                continue
            f = (doc.get("reception") or {}).get("movie:film") or {}
            sent = f.get("sentiment") or {}
            console.print(
                f"[bold]#{m.id} {m.title}[/]: {(f.get('volume') or {}).get('posts')} posts, "
                f"approval {sent.get('approval_raw')}, README score {sent.get('readme_score')}"
            )
            for lv in doc.get("levels") or []:
                stt = lv.get("stats") or {}
                console.print(
                    f"  {lv['level']}.{lv['metric']} ({lv['predictor']}): n={stt.get('n')} "
                    f"rho={stt.get('spearman')} tau={stt.get('kendall')} {stt.get('note') or ''}"
                )


@features_app.command("doc")
def features_doc(
    check: bool = typer.Option(False, "--check", help="Fail when docs/FEATURES.md is stale."),
) -> None:
    """Regenerate the "Predictor features" section of docs/FEATURES.md from predictor.yaml."""
    from amm.taxonomy.predictor import load_predictor, splice_markdown

    path = BACKEND_DIR.parent / "docs" / "FEATURES.md"
    old = path.read_text() if path.is_file() else "# Features and data sources\n"
    new = splice_markdown(old, load_predictor())
    if check:
        if new != old:
            console.print("[red]✗[/] docs/FEATURES.md is stale: run `amm features doc`")
            raise typer.Exit(1)
        console.print("[green]✓[/] docs/FEATURES.md is up to date")
        return
    path.write_text(new)
    console.print(f"[green]✓[/] wrote {path}")


@features_app.command("export")
def features_export(
    movie: int = typer.Option(..., "--movie", help="Movie id."),
    queue: bool = typer.Option(False, "--queue", help="Queue the predictor_export stage instead."),
) -> None:
    """Build and validate one film's features now (no job), or queue the stage with --queue."""
    from amm.core.db import session_scope
    from amm.core.storage import movie_dir
    from amm.db.models import Movie
    from amm.services import predictor_features as pf
    from amm.stages.predictor_export import validation_report
    from amm.taxonomy.predictor import load_predictor

    with session_scope() as s:
        m = s.get(Movie, movie)
        if m is None:
            console.print(f"[red]✗[/] movie {movie} not found")
            raise typer.Exit(2)
        if queue:
            from amm.pipeline import default_registry
            from amm.services import movies as svc

            try:
                job = svc.rerun_stage(s, default_registry(), m, "predictor_export")
            except (svc.SubmitError, svc.ConflictError) as exc:
                console.print(f"[red]✗[/] {exc}")
                raise typer.Exit(2) from None
            console.print(f"[green]✓[/] job #{job.id} queued: {', '.join(job.params['stages'])}")
            return
        schema = load_predictor()
        inp = pf.gather(s, movie, movie_dir(get_settings().amm_data_dir, movie))
    feats, _ = pf.movie_features(inp, schema)
    rep = validation_report(
        schema, feats, pf.scene_features(inp, schema), pf.song_features(inp, schema)
    )
    cov = rep["coverage"]
    t = Table(title=f"{inp.title}: features v{schema.version}")
    for col in ("group", "filled", "total"):
        t.add_column(col)
    for g, c in cov["by_group"].items():
        t.add_row(g, str(c["filled"]), str(c["total"]))
    console.print(t)
    errs = rep["errors"] + rep["scene_errors"] + rep["song_errors"]
    if errs:
        for e in errs[:20]:
            console.print(f"[red]✗[/] {e}")
        raise typer.Exit(1)
    console.print(
        f"[green]✓[/] valid against schema {schema.version} ({cov['filled']}/{cov['total']} filled)"
    )


@db_app.command("upgrade")
def db_upgrade(revision: str = typer.Argument("head")) -> None:
    """Apply Alembic migrations (creates schema AMM_DB_SCHEMA if needed)."""
    from alembic import command
    from alembic.config import Config

    cfg = Config(str(BACKEND_DIR / "alembic.ini"))
    command.upgrade(cfg, revision)
    console.print(f"[green]✓[/] schema [bold]{get_settings().amm_db_schema}[/] at {revision}")


@app.command()
def doctor() -> None:
    """Check the environment: ffmpeg, DB, tokens, MPS, disk."""
    from amm.core.db import db_status
    from amm.core.system import device_status, disk_status, ffmpeg_status

    settings = get_settings()
    rows: list[tuple[str, str, str]] = []  # (status, check, detail)
    failed = False

    ff = ffmpeg_status()
    if ff["ok"]:
        rows.append(("ok", "ffmpeg", f"{ff['ffmpeg']['version']} ({ff['ffmpeg']['path']})"))
    else:
        failed = True
        rows.append(("fail", "ffmpeg", f"not found → run: [bold]{ff['install_hint']}[/]"))

    db = db_status(settings)
    if not db["ok"]:
        failed = True
        rows.append(("fail", "database", db["error"]))
    else:
        rows.append(("ok", "database", f"Postgres {db['server_version']} reachable"))
        if db["migration_revision"]:
            rows.append(("ok", "migrations", f"{db['schema']} at {db['migration_revision']}"))
        else:
            failed = True
            rows.append(("fail", "migrations", "not applied → run: [bold]make migrate[/]"))
        vec = db["pgvector"]
        if vec["installed"]:
            rows.append(("ok", "pgvector", "enabled"))
        else:
            hint = "available, enabled on migrate" if vec["available"] else "not installed"
            rows.append(("warn", "pgvector", f"{hint}; using real[] + numpy fallback"))

    for name, present in settings.secret_presence().items():
        if name == "AURA_DB_URL":
            continue
        rows.append(("ok" if present else "warn", name, "set" if present else "missing"))

    dev = device_status()
    if dev["device"] == "mps":
        rows.append(("ok", "device", f"mps (torch {dev['torch']})"))
    elif dev["mps_capable"]:
        rows.append(("ok", "device", "Apple Silicon: MPS available once torch is installed"))
    else:
        rows.append(("warn", "device", "cpu only"))

    disk = disk_status(settings.amm_data_dir)
    rows.append(
        (
            "ok" if disk["ok"] else "warn",
            "disk",
            f"{disk['free_gb']} GB free at {disk['path']}"
            + ("" if disk["exists"] else " (created on first use)"),
        )
    )

    icon = {"ok": "[green]✓[/]", "warn": "[yellow]![/]", "fail": "[red]✗[/]"}
    table = Table(title="amm doctor", show_header=False, box=None, padding=(0, 1))
    for status, check, detail in rows:
        table.add_row(icon[status], f"[bold]{check}[/]", detail)
    console.print(table)
    if failed:
        console.print("[red]Some required checks failed.[/]")
        raise typer.Exit(1)
    console.print("[green]All required checks passed.[/]")


if __name__ == "__main__":
    app()


@rating_app.command("show")
def rating_show(movie: int = typer.Option(..., "--movie", help="Movie id.")) -> None:
    """The film's IMDb-style estimate, top fixes and missing genre elements."""
    from amm.core.db import session_scope
    from amm.services import rating_outlook as ro

    with session_scope() as s:
        try:
            o = ro.outlook(s, movie)
        except LookupError:
            console.print(f"[red]✗[/] movie {movie} not found")
            raise typer.Exit(2) from None
    est = o.get("estimate")
    if est is None:
        console.print(f"[yellow]no estimate:[/] {o.get('why')}")
        return
    console.print(
        f"[bold]{est['value']}[/] / 10 ({est['low']}-{est['high']}, {est['status']}); "
        f"virtual-audience {est['va_rating']}"
    )
    console.print(f"  {est['why']}")
    t = o["truth"]["best"]
    console.print(
        f"  real rating: {t['value']} ({t['label']})" if t else "  real rating: none usable"
    )
    for x in o["improvements"]:
        console.print(f"  {x['rank']:>2}. +{x['impact_rating']:.2f}  {x['title']}")
    for x in (o.get("expectations") or {}).get("missing", []):
        console.print(f"  missing: {x['label']} ({x['genre']})")
    r = o["readiness"]
    console.print(f"  calibration: {r['rated_films']} rated film(s), needs {r['needed']}")


@rating_app.command("truth")
def rating_truth(
    movie: int = typer.Option(..., "--movie", help="Movie id."),
    imdb: float | None = typer.Option(None, "--imdb", help="IMDb rating 1-10; omit to clear."),
    votes: int | None = typer.Option(None, "--votes", help="IMDb vote count."),
    imdb_id: str | None = typer.Option(None, "--imdb-id", help="tt…"),
) -> None:
    """Record (or clear) a film's real IMDb rating, the calibration target."""
    from amm.core.db import session_scope
    from amm.db.models import Movie, RatingTruth

    if imdb is not None and not 1.0 <= imdb <= 10.0:
        console.print("[red]✗[/] --imdb must be between 1 and 10")
        raise typer.Exit(2)
    with session_scope() as s:
        if s.get(Movie, movie) is None:
            console.print(f"[red]✗[/] movie {movie} not found")
            raise typer.Exit(2)
        rt = s.get(RatingTruth, movie)
        if imdb is None:
            if rt is not None:
                s.delete(rt)
            console.print(f"[green]✓[/] cleared movie {movie}'s IMDb rating")
            return
        if rt is None:
            rt = RatingTruth(movie_id=movie)
            s.add(rt)
        rt.imdb_rating, rt.imdb_votes, rt.imdb_id = round(imdb, 1), votes, imdb_id
    console.print(
        f"[green]✓[/] movie {movie}: IMDb {imdb}" + (f" ({votes} votes)" if votes else "")
    )


@rating_app.command("calibrate")
def rating_calibrate(
    activate: bool = typer.Option(False, "--activate", help="Activate it if it improves."),
) -> None:
    """Fit the IMDb-style mapping on every film with a real rating (a proposed version)."""
    from amm.core.db import session_scope
    from amm.services import rating_outlook as ro

    with session_scope() as s:
        mv = ro.calibrate(s, note="cli")
        rep = mv.report
        console.print(f"#{mv.id} {mv.version}: {rep.get('status')}: {rep.get('why')}")
        for k, v in (rep.get("loo_mae") or {}).items():
            console.print(f"  leave-one-out MAE {k}: {v}")
        if activate and rep.get("status") == "improves":
            ro.activate(s, mv.id)
            console.print(f"[green]✓[/] activated #{mv.id}")


@rating_app.command("activate")
def rating_activate(version: int = typer.Argument(..., help="Model version id.")) -> None:
    from amm.core.db import session_scope
    from amm.services import rating_outlook as ro

    with session_scope() as s:
        try:
            mv = ro.activate(s, version)
        except ValueError as exc:
            console.print(f"[red]✗[/] {exc}")
            raise typer.Exit(2) from None
        console.print(f"[green]✓[/] {mv.version} is active")


@rating_app.command("rollback")
def rating_rollback() -> None:
    """Back to the provisional mapping."""
    from amm.core.db import session_scope
    from amm.services import rating_outlook as ro

    with session_scope() as s:
        ro.rollback(s)
    console.print("[green]✓[/] no active calibration: the provisional mapping is used")


@rating_app.command("candidates")
def rating_candidates(
    language: str | None = typer.Option("tamil", "--language", help="'' for every language."),
    per_band: int = typer.Option(3, "--per-band"),
) -> None:
    """Well-voted released films across rating bands: what to analyse next for calibration."""
    from amm.core.db import session_scope
    from amm.services import rating_outlook as ro

    with session_scope() as s:
        rows = ro.candidates(s, language or None, per_band=per_band)
    for r in rows:
        console.print(
            f"{r['band']:>9}  {r['rating_10']:>4}  {r['release_date']}  {r['movie_name']}  "
            f"({r['language']}, votes {r['rating_range']}+, {r['box_office'] or '?'})"
        )


# --------------------------------------------------------------------------------------------
# Audience personas (P23)
# --------------------------------------------------------------------------------------------
persona_app = typer.Typer(
    help="Audience personas (P23): monthly builds, versions, traits, diffs.", no_args_is_help=True
)
app.add_typer(persona_app, name="persona")


@persona_app.command("rebuild")
def persona_rebuild(
    persona: str | None = typer.Option(
        None, "--persona", help="One persona id (default: all enabled)."
    ),
    as_of: str | None = typer.Option(
        None, "--as-of", help="Build date YYYY-MM-DD (default today)."
    ),
    force: bool = typer.Option(
        False, "--force", help="Build even if this month already has a version."
    ),
    no_llm: bool = typer.Option(
        False, "--no-llm", help="No tagger / profile LLM calls (keywords + template)."
    ),
) -> None:
    """Build personas from the 3-year window before the as-of date. Same month twice is a no-op
    unless --force."""
    from datetime import date

    from amm.core.db import _session_factory
    from amm.services import personas as ps

    configure_logging(get_settings())
    sf = _session_factory()
    try:
        on = date.fromisoformat(as_of) if as_of else None
    except ValueError:
        console.print(f"[red]✗[/] --as-of must be YYYY-MM-DD, got {as_of!r}")
        raise typer.Exit(2) from None
    kw: dict[str, object] = (
        {"tag_provider": None, "profile_provider": None, "archetype_provider": None}
        if no_llm
        else {}
    )

    def progress(frac: float, msg: str) -> None:
        console.print(f"  [dim]{frac:4.0%}[/] {msg}")

    try:
        results = ps.rebuild(sf, persona=persona, as_of=on, force=force, progress=progress, **kw)  # type: ignore[arg-type]
    except ValueError as exc:
        console.print(f"[red]✗[/] {exc}")
        raise typer.Exit(2) from None
    t = Table("persona", "status", "version", "detail")
    for r in results:
        colour = {"built": "green", "skipped": "yellow", "failed": "red"}[r.status]
        t.add_row(
            r.persona_id, f"[{colour}]{r.status}[/]", r.version or "", r.diff_summary or r.reason
        )
    console.print(t)
    if any(r.status == "failed" for r in results):
        raise typer.Exit(1)


@persona_app.command("list")
def persona_list() -> None:
    """Every persona in personas.yaml with its newest version."""
    from amm.core.db import session_scope
    from amm.services import personas as ps
    from amm.taxonomy.personas import load_personas

    tax = load_personas()
    t = Table(
        "id",
        "label",
        "enabled",
        "languages",
        "latest",
        "as of",
        "rated films",
        "opinion posts",
        "next",
    )
    with session_scope() as s:
        for p in tax.personas:
            v = ps.latest(s, p.id)
            need, why = ps.needs_rebuild(s, p.id, ps.today()) if p.enabled else (False, "disabled")
            cov = (v.coverage if v else {}) or {}
            t.add_row(
                p.id,
                p.label,
                "yes" if p.enabled else "no",
                ",".join(p.languages),
                v.version if v else "-",
                v.as_of.isoformat() if v else "-",
                str(cov.get("rated_films", "-")),
                str(cov.get("genuine_opinion_posts", "-")),
                "rebuild due" if need else why,
            )
    console.print(t)


@persona_app.command("show")
def persona_show(
    persona: str = typer.Argument(..., help="Persona id."),
    version: str | None = typer.Option(None, "--version", help="A version stamp (default latest)."),
    segment: str | None = typer.Option(None, "--segment", help="A sub-audience id."),
) -> None:
    """Likes, dislikes, heroes, splits, flags and coverage of a persona version."""
    from amm.core.db import session_scope
    from amm.services import personas as ps

    with session_scope() as s:
        vs = ps.versions(s, persona)
        v = (
            next((x for x in vs if x.version == version), None)
            if version
            else (vs[0] if vs else None)
        )
        if v is None:
            console.print(
                f"[red]✗[/] no ready version of {persona!r}"
                + (f" called {version}" if version else "")
            )
            raise typer.Exit(2)
        tr = v.traits
    console.print(
        f"[bold]{tr['persona']['label']}[/] {v.version} "
        f"(window {tr['window']['start']} → {tr['window']['end']})"
    )
    prof = tr.get("profile", {})
    if prof.get("summary"):
        console.print(f"  {prof['summary']}")
    if segment:
        seg = tr["segments"].get(segment)
        if seg is None:
            console.print(f"[red]✗[/] no sub-audience {segment!r}")
            raise typer.Exit(2)
        console.print(f"  {seg.get('rationale')}")
        for g in seg.get("genres", [])[:8]:
            console.print(f"    genre {g['genre']}: net {g.get('net')} (n={g['labelled']})")
        for h in seg.get("heroes", [])[:8]:
            console.print(
                f"    hero {h['name']}: net {h['net_sentiment']} ({h['opinion_posts']} posts)"
            )
        return
    b = tr["base"]
    console.print(
        f"  base rating {b['rating']['weighted']} (n={b['rating']['n']}), "
        f"hit rate {b['hit']['weighted']} {b['hit']['shares']}"
    )
    for kind in ("likes", "dislikes"):
        for tgt in ("rating", "hit"):
            items = ", ".join(f"{x['label']} {x['delta']:+.2f} (n={x['n']})" for x in tr[kind][tgt])
            console.print(f"  {kind} ({tgt}): {items or '-'}")
    console.print(
        "  top heroes: "
        + ", ".join(f"{h['name']} {h['support']:+.2f}" for h in tr["people"]["heroes"]["top"])
    )
    for d in tr["rating_vs_hit"][:3]:
        console.print(f"  rating≠hit: {d['text']}")
    for sp in tr["segment_splits"][:3]:
        console.print(f"  split: {sp['text']}")
    f = tr["flags"]
    console.print(
        f"  flags: {f['rival_fan']['posts']} rival-fan, {f['bursts']['posts']} in "
        f"{f['bursts']['clusters']} bursts, {len(f['rating_bombing']['films'])} rating-bombed films"
    )
    c = tr["coverage"]
    console.print(
        f"  coverage: {c['films']} films ({c['rated_films']} rated), "
        f"{c['genuine_opinion_posts']} opinion posts, {c['fan_posts']} fan posts, "
        f"{c['films_with_posts']} films with posts"
    )


@persona_app.command("diff")
def persona_diff(
    persona: str = typer.Argument(..., help="Persona id."),
    version: str | None = typer.Option(None, "--version", help="A version stamp (default latest)."),
) -> None:
    """What changed between a version and the one before it."""
    from amm.core.db import session_scope
    from amm.services import personas as ps

    with session_scope() as s:
        vs = ps.versions(s, persona)
        v = (
            next((x for x in vs if x.version == version), None)
            if version
            else (vs[0] if vs else None)
        )
        if v is None:
            console.print(f"[red]✗[/] no ready version of {persona!r}")
            raise typer.Exit(2)
        d = v.diff
    console.print(
        f"[bold]{persona}[/] {v.version} vs {d.get('from_version') or '(none)'}: {d.get('summary')}"
    )
    for it in d.get("items", []):
        console.print(f"  {it['text']}")


@persona_app.command("rate")
def persona_rate(
    movie: int = typer.Option(..., "--movie", help="Movie id."),
    persona: str | None = typer.Option(None, "--persona", help="One persona (default: all)."),
    before_release: bool = typer.Option(
        False, "--before-release", help="Only what was known before the release day."
    ),
    refresh: bool = typer.Option(False, "--refresh", help="Recompute a stored result."),
) -> None:
    """A film's rating under a persona, term by term, against its Whistle."""
    from amm.core.db import _session_factory
    from amm.services import persona_rating as pr

    lens = pr.Lens(_session_factory())
    try:
        with lens.sf() as s:
            subject = pr.movie_facts(s, movie, lens)
        real = subject.outlook["truth"]["best"]
        if real:
            console.print(f"Real rating: {real['value']} ({real['label']}, {real['why']})")
        ids = [persona] if persona else [p.id for p in lens.tax.enabled]
        for pid in ids:
            r = pr.rate(
                lens, movie, pid, before_release=before_release, refresh=refresh, subject=subject
            )
            x = r["rating"]
            console.print(
                f"[dim]typical film {x['base']:.2f}, announced facts {x['announced']:+.2f}, "
                f"watching it {x['watched']:+.2f}[/]"
            )
            console.print(
                f"[bold]{r['persona']['label']}[/] {x['value']} ({x['low']}-{x['high']}), "
                f"percentile {x['percentile']}, {r['model']['status']} weights"
            )
            console.print(f"  base {x['base']:.2f}")
            for t in r["breakdown"]:
                console.print(f"  {t['points']:+.2f}  {t['label']} [dim]({t['status']})[/]")
                for p in t["parts"][:4]:
                    console.print(f"           {p['points']:+.2f} {p['label']}")
            for g in r["segments"]:
                val = "-" if g["rating"] is None else g["rating"]
                console.print(f"  {g['label']}: {val} ({g['share']:.0%} of the audience)")
            if r["split"]:
                console.print(f"  {r['split']['text']}")
    except LookupError:
        console.print(f"[red]✗[/] movie {movie} or persona {persona!r} not found")
        raise typer.Exit(2) from None
    except pr.NotRatable as exc:
        console.print(f"[red]✗[/] {exc}")
        raise typer.Exit(2) from None


@persona_app.command("fit")
def persona_fit(
    persona: str | None = typer.Option(None, "--persona", help="One persona (default: all)."),
    as_of: str | None = typer.Option(None, "--as-of", help="YYYY-MM-DD (default today)."),
    activate: bool = typer.Option(False, "--activate", help="Activate what beats the base rate."),
    include_forward: bool = typer.Option(
        False, "--include-forward", help="Add films predicted before release and since scored."
    ),
) -> None:
    """Fit the rating weights on the persona's rated films (takes minutes). With forward films the
    result is only ever a proposal: activate it yourself with `amm persona activate <id>`."""
    if include_forward and activate:
        console.print("[red]✗[/] a fit with forward films is never activated automatically")
        raise typer.Exit(2)
    from datetime import date

    from amm.core.db import _session_factory
    from amm.services import persona_fit as pfit
    from amm.services import persona_rating as pr

    lens = pr.Lens(_session_factory())
    vs = pfit.fit(
        lens,
        [persona] if persona else None,
        as_of=date.fromisoformat(as_of) if as_of else None,
        note="cli",
        progress=lambda f, m: console.print(f"  [dim]{f:4.0%}[/] {m}"),
        include_forward=include_forward,
    )
    for v in vs:
        console.print(f"[bold]#{v.id} {v.version}[/]: {v.status}")
        if include_forward:
            console.print(f"  {v.report['forward']['n']} forward films in the training set")
        console.print(f"  {v.report['rating']['why']}")
        console.print(f"  hype: {v.report['hype_effect']['text']}")
        if activate and v.status == "proposed":
            with lens.sf.begin() as s:
                pfit.activate(s, v.id)
            console.print(f"  [green]✓[/] activated #{v.id}")


@persona_app.command("predict")
def persona_predict(
    persona: str | None = typer.Option(None, "--persona", help="One persona (default: all)."),
    no_llm: bool = typer.Option(False, "--no-llm", help="Do not tag the types of new films."),
) -> None:
    """Freeze ratings of the films about to be released (also done by every rebuild and daily)."""
    from amm.core.db import _session_factory
    from amm.services import persona_forward as fw

    try:
        res = fw.predict(
            _session_factory(),
            [persona] if persona else None,
            provider=None if no_llm else "auto",
            progress=lambda f, m: console.print(f"  [dim]{f:4.0%}[/] {m}"),
        )
    except (KeyError, ValueError) as exc:
        console.print(f"[red]✗[/] {exc}")
        raise typer.Exit(2) from None
    console.print(f"{res['films']} films release after {res['day']}, up to {res['until']}")
    for pid, n in res["personas"].items():
        console.print(f"  [bold]{pid}[/]: {n['new']} new, {n['unchanged']} already predicted")
    for x in res["skipped"]:
        console.print(f"  [yellow]•[/] {x}")
    if tg := res["tagging"]:
        console.print(f"  [dim]types: {tg['tagged_now']} tagged, ${tg['cost_usd']:.3f}[/]")
        for e in tg["errors"]:
            console.print(f"  [yellow]•[/] tagging: {e}")


@persona_app.command("score")
def persona_score(
    no_sync: bool = typer.Option(False, "--no-sync", help="Use the Whistle scores already here."),
) -> None:
    """Compare the predictions of released films with their Whistle (also done daily)."""
    from amm.core.db import _session_factory
    from amm.services import persona_forward as fw
    from amm.services import whistle as wh

    sf = _session_factory()
    if not no_sync:
        try:
            wh.sync(sf)
        except wh.FeedError as exc:
            console.print(f"[yellow]•[/] {exc}; using the scores already here")
    r = fw.score(sf)
    console.print(
        f"[green]✓[/] {r['new']} predictions scored, {r['updated']} updated, "
        f"{r['waiting']} released without a Whistle yet"
    )
    if r["films"]:
        console.print(f"  {', '.join(r['films'])}")


@persona_app.command("track-record")
def persona_track_record(persona: str = typer.Argument(..., help="Persona id.")) -> None:
    """How close a persona's predictions came, by group, month and sub-audience."""
    from amm.core.db import session_scope
    from amm.services import persona_forward as fw
    from amm.services import persona_record as rec
    from amm.taxonomy.forward import load_forward
    from amm.taxonomy.personas import load_personas

    try:
        p = load_personas().persona(persona)
    except KeyError:
        console.print(f"[red]✗[/] unknown persona {persona!r}")
        raise typer.Exit(2) from None
    cfg = load_forward()
    with session_scope() as s:
        d = rec.record(s, p.id, cfg, fw.day_of(fw.now(), cfg))
    pend = d["pending"]
    console.print(f"[bold]{p.label}[/] {d['accuracy']['text']}")
    console.print(
        f"  {pend['upcoming']} films ahead (next {pend['next_release'] or '-'}, last "
        f"{pend['last_release'] or '-'}), {pend['waiting']} released without a Whistle yet"
    )
    t = Table("", "films", "miss", "average Whistle", "gain", "in range")

    def num(v: float | None, spec: str = ".2f") -> str:
        return "-" if v is None else format(v, spec)

    for label, x in [
        *((g["label"], g) for g in d["groups"]),
        *((f"  {g['label']}", g) for g in d["segments"]),
        *((m["month"], m) for m in d["months"]),
        *((f"{m['month']} rolling", m["rolling"]) for m in d["months"][-1:]),
    ]:
        t.add_row(label, str(x["n"]), num(x["mae"]), num(x["baseline_mae"]),
                  num(x["gain"], "+.2f"), num(x["coverage"], ".0%"))  # fmt: skip
    console.print(t)
    for head, items in (("Closest", d["hits"]), ("Furthest off", d["misses"])):
        for i, e in enumerate(items):
            why = ", ".join(f"{q['label']} {q['points']:+.2f}" for q in e["drivers"])
            console.print(
                f"  {head if i == 0 else '':12} {e['predicted']:4.1f} vs {e['actual']:4.1f}  "
                f"{e['title']} [dim]{why or 'no term stands out'}[/]"
            )
    for a in d["alerts"]:
        console.print(f"[yellow]![/] {a['text']}")


@persona_app.command("activate")
def persona_activate(version: int = typer.Argument(..., help="Model version id.")) -> None:
    from amm.core.db import session_scope
    from amm.services import persona_fit as pfit

    with session_scope() as s:
        try:
            v = pfit.activate(s, version)
        except ValueError as exc:
            console.print(f"[red]✗[/] {exc}")
            raise typer.Exit(2) from None
        console.print(f"[green]✓[/] {v.version} is active")


@persona_app.command("rollback")
def persona_rollback(persona: str = typer.Argument(..., help="Persona id.")) -> None:
    """Back to the default term weights."""
    from amm.core.db import session_scope
    from amm.services import persona_fit as pfit

    with session_scope() as s:
        pfit.rollback(s, persona)
    console.print(f"[green]✓[/] {persona}: the default weights are used")


whistle_app = typer.Typer(
    help="Whistle, the score every rating is judged against: read it, fit to it.",
    no_args_is_help=True,
)
app.add_typer(whistle_app, name="whistle")


@whistle_app.command("sync")
def whistle_sync(
    feed: str | None = typer.Option(None, "--feed", help="Address or file (AMM_WHISTLE_FEED)."),
) -> None:
    """Read whistle-site's scores."""
    from amm.core.db import _session_factory
    from amm.services import whistle as wh

    try:
        res = wh.sync(_session_factory(), feed)
    except wh.FeedError as exc:
        console.print(f"[red]✗[/] {exc}")
        raise typer.Exit(2) from None
    console.print(
        f"[green]✓[/] {res['films']} films, {res['scored']} with a score, "
        f"as of {res['generated_at']}"
    )


@whistle_app.command("fit")
def whistle_fit(
    activate: bool = typer.Option(False, "--activate", help="Use it if it is accepted."),
) -> None:
    """Fit the ratings to every scored film and test them leave-one-out (about 1 minute)."""
    from amm.core.db import _session_factory
    from amm.services import persona_rating as pr
    from amm.services import whistle_fit as wf

    lens = pr.Lens(_session_factory())
    v = wf.fit(lens, "cli", lambda f, m: console.print(f"  [dim]{f:4.0%}[/] {m}"))
    console.print(f"[bold]#{v.id} {v.version}[/]: {v.status}\n  {v.report['why']}")
    for x in v.report["skipped"]:
        console.print(f"  [yellow]•[/] {x}")
    for k, q in (v.report.get("languages") or {}).items():
        console.print(
            f"  {k}: {q['n']} films, level {q['level']}, miss {q['mae']} "
            f"(without Whistle {q['plain_mae']})"
        )
    if activate and v.status == "proposed":
        with lens.sf.begin() as s:
            wf.activate(s, v.id)
        console.print(f"  [green]✓[/] activated #{v.id}")


@whistle_app.command("learn")
def whistle_learn(
    force: bool = typer.Option(False, "--force", help="Also without enough new scores."),
) -> None:
    """What every persona build does: fit again on new scores, and use the result only if it
    misses by no more than the version in use on the same films."""
    from amm.core.db import _session_factory
    from amm.services import persona_rating as pr
    from amm.services import whistle as wh
    from amm.services import whistle_fit as wf

    sf = _session_factory()
    try:
        wh.sync(sf)
    except wh.FeedError as exc:
        console.print(f"[yellow]•[/] {exc}; using the scores already here")
    r = wf.learn(pr.Lens(sf), force=force)
    console.print(f"[bold]{r['status']}[/] {r.get('version', '')}: {r['why']}")
    with sf() as s:
        cal = wf.status(s)["calibration"]
    if cal and (fans := cal["report"].get("fanbase")):
        console.print(f"  Fanbase: {fans['why']}")
    from amm.services import watched_learning as wl

    w = wl.learn(pr.Lens(sf), force=force)
    console.print(f"[bold]Watched films: {w['status']}[/] {w.get('version', '')}")
    with sf() as s:
        _print_lessons(wl.status(s))


def _print_lessons(d: dict[str, Any] | None) -> None:
    """What the watched films taught (P26e)."""
    if d is None:
        console.print("  Nothing learned yet: no watched film has a Whistle.")
        return
    console.print(f"  {d['why']}")
    for x in d["steps"]:
        console.print(
            f"  {x['title']}: Whistle {x['whistle']:.1f}, rated {x['rating']:.1f} "
            f"({x['miss']:+.1f}) after {x['learned_from']} film(s), "
            f"{x['plain']:.1f} ({x['plain_miss']:+.1f}) without learning"
        )
    p = d["points"]
    console.print(
        f"  Audience summaries: of {p['compared']} clear points in {p['films']} film(s) we said "
        f"{p['said']}, said the opposite on {p['opposite']} and missed {p['missed']}"
    )
    for k, v in d["scores"].items():
        console.print(f"  {k}: {v['why']}")


@whistle_app.command("activate")
def whistle_activate(version: int = typer.Argument(..., help="Model version id.")) -> None:
    from amm.core.db import session_scope
    from amm.services import whistle_fit as wf

    with session_scope() as s:
        try:
            v = wf.activate(s, version)
        except ValueError as exc:
            console.print(f"[red]✗[/] {exc}")
            raise typer.Exit(2) from None
        console.print(f"[green]✓[/] {v.version} is active")


@whistle_app.command("rollback")
def whistle_rollback() -> None:
    """Back to ratings that did not learn from Whistle."""
    from amm.core.db import session_scope
    from amm.services import whistle_fit as wf

    with session_scope() as s:
        wf.rollback(s)
    console.print("[green]✓[/] the Whistle calibration is off")


@whistle_app.command("status")
def whistle_status() -> None:
    """The accuracy on films we watched, then the test of the starting level."""
    from amm.core.db import _session_factory, session_scope
    from amm.services import persona_rating as pr
    from amm.services import whistle_fit as wf

    with session_scope() as s:
        d = wf.status(s)
    w = wf.watched(pr.Lens(_session_factory()))
    console.print(
        f"[bold]Accuracy[/]: {w['n']} watched film(s) with a Whistle, average miss "
        f"{'-' if w['mae'] is None else w['mae']} ({w['needed']} needed to test the likely range)"
    )
    console.print(
        f"{w['imdb_n']} with an IMDb rating, average miss "
        f"{'-' if w['imdb_mae'] is None else w['imdb_mae']}"
    )
    for f in w["films"]:
        real = [
            f"{label} {f[k]:.1f} ({f[miss]:+.1f})"
            for label, k, miss in (("Whistle", "whistle", "miss"), ("IMDb", "imdb", "imdb_miss"))
            if f[k] is not None
        ]
        console.print(f"  {f['predicted']:4.1f}  {f['title']}: {', '.join(real)}")
    from amm.services import watched_learning as wl

    with session_scope() as s:
        lessons = wl.status(s)
    console.print("\n[bold]Learned from watched films[/]")
    _print_lessons(lessons)
    console.print("\n[bold]Starting level[/]: guesses for films nobody here has watched")
    console.print(f"{d['scored']} scored films, {d['new_since_fit']} not in the calibration")
    if d["calibration"] is None:
        console.print("Never fitted: run `amm whistle fit`")
        return
    rep = d["calibration"]["report"]
    console.print(f"[bold]{d['calibration']['version']}[/] {d['calibration']['status']}")
    console.print(f"  {rep['why']}")
    for f in sorted(rep.get("films") or [], key=lambda f: abs(f["miss"])):
        console.print(
            f"  {f['predicted']:4.1f} vs {f['whistle']:4.1f}  {f['miss']:+.2f}  "
            f"{f['title']} [dim]({f['language']})[/]"
        )


dataset_app = typer.Typer(
    help="Training data for a rating model (P26d): what is captured, and the tables to train on.",
    no_args_is_help=True,
)
app.add_typer(dataset_app, name="dataset")


def _print_readiness(d: dict[str, Any]) -> None:
    console.print(
        f"[bold]{d['labelled']}[/] of {d['watched']} watched film(s) have a Whistle "
        f"({d['first_test']} for a first test, {d['target']} is the goal)"
    )
    for k, v in d["languages"].items():
        console.print(f"  {k}: {v['films']}{'' if v['enough'] else ' [dim](few)[/]'}")
    console.print("  scores: " + ", ".join(f"{k} {v}" for k, v in d["scores"].items()))
    if d["unfilled"]:
        console.print(f"  often not measured: {', '.join(d['unfilled'])}")
    for w in [*d["warnings"], *d.get("problems", [])]:
        console.print(f"  [yellow]•[/] {w}")


@dataset_app.command("status")
def dataset_status() -> None:
    """How many films a model could learn from, what is missing, and the room on the disk."""
    from amm.core.db import _session_factory
    from amm.services import training_data as td

    d = td.status(_session_factory())
    _print_readiness(d)
    for k, v in d["history"].items():
        console.print(f"  {k} history: {v['days']} day(s), {v['films']} films")
    if d["not_captured"]:
        console.print(f"  [yellow]•[/] not captured: movies {d['not_captured']}")
    if q := td.disk(get_settings().amm_data_dir):
        console.print(
            f"  disk: {q['per_film_gb']} GB per film, {q['free_gb']} GB free: room for "
            f"about {q['room_for']} more films"
        )


@dataset_app.command("build")
def dataset_build() -> None:
    """Capture every analysed film and write the training tables (parquet)."""
    from amm.core.db import _session_factory
    from amm.services import training_data as td

    d = td.build(
        _session_factory(),
        get_settings().amm_data_dir,
        progress=lambda m: console.print(f"  [dim]{m}[/]"),
    )
    console.print(f"[green]✓[/] {d['dir']}")
    console.print("  " + ", ".join(f"{k} {n}" for k, n in d["rows"].items()))
    _print_readiness(d)


@persona_app.command("schedule")
def persona_schedule() -> None:
    """Queue what is due now (what the API does daily): a rebuild for stale personas, else a
    text-signal capture when the last one is older than personas.yaml `capture.every_hours`."""
    from amm.core.db import _session_factory
    from amm.services import personas as ps

    res = ps.schedule(_session_factory())
    if res.get("queued") and res.get("capture"):
        console.print(f"[green]✓[/] queued text-signal capture job #{res['queued']}")
    elif res.get("queued"):
        console.print(
            f"[green]✓[/] queued job #{res['queued']} for {[x['persona'] for x in res['stale']]}"
        )
    elif res.get("active_job"):
        console.print(f"[yellow]•[/] job #{res['active_job']} is already queued / running")
    else:
        console.print(
            f"[green]✓[/] every enabled persona is current; last capture {res['last_capture']}"
        )


@persona_app.command("capture")
def persona_capture(
    no_llm: bool = typer.Option(False, "--no-llm", help="Keyword signals only, no LLM tags."),
) -> None:
    """Capture what personas derive from post text (names, keywords, LLM tags, bursts) for every
    post that still has its text. The source deletes text after 28 days; run at least weekly
    (the scheduler queues it daily)."""
    from amm.core.db import _session_factory
    from amm.services import personas as ps

    res = ps.capture(_session_factory(), tag_provider=None if no_llm else "auto")
    t = res["llm_tagger"]
    console.print(
        f"[green]✓[/] captured {res['saved']} posts with text; "
        f"{res['from_capture']} text-less posts have captured signals, "
        f"{res['text_lost_uncaptured']} lost their text before any capture; "
        f"LLM tags: {t.get('tagged_now', 0)} new, {t.get('cached', 0)} cached, "
        f"${t.get('cost_usd', 0)}"
    )


# --------------------------------------------------------------------------------------------
# Film archetypes and freshness (P24)
# --------------------------------------------------------------------------------------------
archetypes_app = typer.Typer(
    help="Film archetypes and freshness (P24): tagging, overrides, validation.",
    no_args_is_help=True,
)
app.add_typer(archetypes_app, name="archetypes")


@archetypes_app.command("tag")
def archetypes_tag(
    movie: int | None = typer.Option(
        None, "--movie", help="Tag one analysed film from its synthesis (default: the history)."
    ),
    limit: int | None = typer.Option(None, "--limit", help="At most this many new films."),
    retag: str | None = typer.Option(
        None, "--retag", help="Film keys to ask about again, comma-separated."
    ),
    force: bool = typer.Option(False, "--force", help="With --movie: ignore the cached tag."),
) -> None:
    """Tag films with archetypes. Cached per film and taxonomy version: a second run is free."""
    import logging

    from amm.core.db import _session_factory
    from amm.services import archetype_tags as at
    from amm.services import persona_freshness as pf
    from amm.services import personas as ps
    from amm.services.persona_llm import resolve_provider
    from amm.taxonomy.archetypes import load_archetypes
    from amm.taxonomy.personas import load_personas

    configure_logging(get_settings())
    for name in ("httpx", "httpx2"):  # one line per request: thousands here
        logging.getLogger(name).setLevel(logging.WARNING)
    sf, tax, atax = _session_factory(), load_personas(), load_archetypes()
    if movie is not None:
        prov = resolve_provider(tax, "movie_archetypes")
        if prov is None:
            console.print("[red]✗[/] no LLM provider is configured")
            raise typer.Exit(1)
        try:
            res = at.tag_movie(sf, movie, atax, prov, force=force)
        except ValueError as exc:
            console.print(f"[red]✗[/] {exc}")
            raise typer.Exit(2) from None
        console.print(f"[bold]movie {movie}[/]: {res['status']}, ${res['cost_usd']:.4f}")
        for t in res["archetypes"]:
            console.print(
                f"  {atax.label(t['id'])} {t['weight']:.0%} "
                f"(confidence {t['confidence']:.2f}): {t['reason']}"
            )
        return

    def progress(frac: float, msg: str) -> None:
        console.print(f"  [dim]{frac:4.0%}[/] {msg}")

    h = pf.load(
        sf,
        tax,
        ps.today(),
        tag=True,
        limit=limit,
        retag=[x.strip() for x in (retag or "").split(",") if x.strip()],
        progress=progress,
        atax=atax,
    )
    t = h.stats["tagging"]
    console.print(
        f"[green]✓[/] {t.get('films', 0)} films: {t.get('cached', 0)} cached, "
        f"{t.get('tagged_now', 0)} tagged now ({t.get('empty', 0)} fit no archetype), "
        f"{t.get('untagged', 0)} untagged, {t.get('calls', 0)} calls, "
        f"${t.get('cost_usd', 0):.4f} ({t.get('model')})"
    )
    for e in t.get("errors", []):
        console.print(f"  [yellow]![/] {e}")
    if t.get("errors"):
        raise typer.Exit(1)


@archetypes_app.command("override")
def archetypes_override(
    film: str = typer.Argument(..., help="Film key (tt…) or movie:<id>."),
    set_: str | None = typer.Option(
        None, "--set", help="id:weight,id:weight (weights are normalised). Empty = none fit."
    ),
    clear: bool = typer.Option(False, "--clear", help="Go back to the automatic tag."),
    note: str | None = typer.Option(None, "--note", help="Why."),
) -> None:
    """Correct a film's archetypes by hand. Overrides win over every tag and survive re-tags."""
    from amm.core.db import session_scope
    from amm.services import archetype_tags as at
    from amm.taxonomy.archetypes import load_archetypes

    if clear == (set_ is not None):
        console.print("[red]✗[/] give either --set or --clear")
        raise typer.Exit(2)
    try:
        tags = None
        if set_ is not None:
            tags = []
            for part in filter(None, (x.strip() for x in set_.split(","))):
                aid, _, w = part.partition(":")
                tags.append({"id": aid.strip(), "weight": float(w or 1)})
        mid = int(film.split(":", 1)[1]) if film.startswith("movie:") else None
        with session_scope() as s:
            row = at.set_override(s, film, tags, load_archetypes(), note=note, movie_id=mid)
            out = [f"{t['id']} {t['weight']:.0%}" for t in row.archetypes] if row else None
    except ValueError as exc:
        console.print(f"[red]✗[/] {exc}")
        raise typer.Exit(2) from None
    console.print(
        f"[green]✓[/] {film}: " + ("override cleared" if out is None else ", ".join(out) or "none")
    )


@archetypes_app.command("validate")
def archetypes_validate(
    persona: str | None = typer.Option(None, "--persona", help="One persona (default: all)."),
    top: int = typer.Option(5, "--top", help="Image-break rows per persona."),
) -> None:
    """Does freshness predict ratings and hits? Validation, spot checks and image breaks, computed
    now from the tagged history (nothing is stored)."""
    from amm.core.db import _session_factory
    from amm.services import persona_freshness as pf
    from amm.services import personas as ps
    from amm.services.freshness import freshness_trait
    from amm.services.image_break import image_break_trait
    from amm.taxonomy.archetypes import load_archetypes
    from amm.taxonomy.personas import load_personas

    tax, atax = load_personas(), load_archetypes()
    h = pf.load(_session_factory(), tax, ps.today(), atax=atax)
    t = Table("persona", "target", "n", "effect", "95% CI", "adjusted", "weight", "verdict")
    rest = []
    for p in ps.targets(tax, persona):
        tr = freshness_trait(h, p, tax, atax, ps.today())
        for tgt, v in tr["validation"].items():
            ok = v["status"] == "ok"
            t.add_row(
                p.id,
                tgt,
                str(v["n"]),
                f"{v['effect']:+.3f}" if ok else "-",
                f"{v['ci_low']:+.3f} to {v['ci_high']:+.3f}" if ok else "-",
                f"{v['adjusted_effect']:+.3f}" if ok else "-",
                f"{v['weight']:.3f}",
                v["reason"],
            )
        rest += [f"[bold]{p.label}[/]: {tr['note']}"]
        for c in tr["spot_checks"]:
            if c["status"] != "ok":
                rest.append(f"  {c['title']}: {c['status']}")
                continue
            arch = "; ".join(
                f"{a['label']} {a['weight']:.0%} ({a['status']}, index {a['index']}, last hit "
                f"{(a['last_hit'] or {}).get('title')}, {a['gap_months']} mo)"
                for a in c["archetypes"]
            )
            rest.append(
                f"  {c['title']} ({c['release']}): freshness {c['index']}, "
                f"overdue={c['overdue']}. {arch}"
            )
        ib = image_break_trait(h, p, atax)
        rest += [f"  image break: {r['rationale']}" for r in ib["rows"][:top]]
    console.print(t)
    for line in rest:
        console.print(line)
