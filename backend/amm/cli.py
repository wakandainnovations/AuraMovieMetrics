"""`amm` command line: serve, worker, db upgrade, doctor."""

from __future__ import annotations

from pathlib import Path

import typer
from rich.console import Console
from rich.table import Table

from amm.core.config import get_settings
from amm.core.logging import configure_logging

app = typer.Typer(help="AuraMovieMetrics backend CLI.", no_args_is_help=True)
db_app = typer.Typer(help="Database commands.", no_args_is_help=True)
app.add_typer(db_app, name="db")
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
def worker() -> None:
    """Run a pipeline worker (stub until P03 adds the orchestrator)."""
    configure_logging(get_settings())
    console.print("[yellow]worker:[/] the job queue arrives in P03; nothing to do yet.")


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
