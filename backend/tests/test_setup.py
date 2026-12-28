"""First-run checklist, model catalogue and downloads (no network: the child is a stand-in)."""

from __future__ import annotations

import sys
import time
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from amm.core.config import Settings, get_settings
from amm.pipeline.profiles import PROFILE_NAMES
from amm.services import setup


def fake_child(target: Path, *, fail: bool = False) -> list[str]:
    code = (
        "import sys,time,pathlib;"
        f"p=pathlib.Path({str(target)!r});p.parent.mkdir(parents=True,exist_ok=True);"
        "f=open(p.with_suffix('.part'),'wb');"
        "[(f.write(b'x'*500_000),f.flush(),time.sleep(0.4)) for _ in range(4)];f.close();"
        + ("print('no route to host',file=sys.stderr);sys.exit(1)" if fail
           else "p.with_suffix('.part').rename(p)")
    )  # fmt: skip
    return [sys.executable, "-c", code]


def wait(cond: Any, seconds: float = 15) -> None:
    end = time.monotonic() + seconds
    while not cond():
        assert time.monotonic() < end, "timed out"
        time.sleep(0.05)


@pytest.fixture
def client(settings: Settings, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Any:
    from amm.api.app import create_app

    mine = settings.model_copy(
        update={
            "amm_model_dir": tmp_path / "models",
            "anthropic_api_key": None,
            "amm_llm_provider": "claude",
        }
    )
    monkeypatch.setattr(setup, "installer", setup.Installer())
    app = create_app()
    app.dependency_overrides[get_settings] = lambda: mine
    return TestClient(app)


def test_catalogue_matches_the_code() -> None:
    from amm.ml import active_speaker, faces
    from amm.ml.audioset import PANNS_FILE

    cat = setup.catalog()
    assert all(m.hf or m.local for m in cat.values())
    assert all(set(m.profiles) <= set(PROFILE_NAMES) and m.profiles for m in cat.values())
    assert cat["panns"].local == [f"panns/{PANNS_FILE}"]
    assert cat["light-asd"].local == [f"light_asd/{active_speaker.WEIGHTS_FILE}"]
    assert faces.DET_FILE in cat["insightface"].local[0]
    from amm.pipeline import default_registry
    from amm.pipeline.profiles import load_pipeline_config

    cfg = load_pipeline_config()
    repos = {m.hf.repo: m for m in cat.values() if m.hf}
    for profile in PROFILE_NAMES:
        asr = cfg.stage_config(default_registry(), "asr", profile)
        speech = cfg.stage_config(default_registry(), "speech_emotion", profile)
        for repo in {asr.mlx_model, asr.lang_model or asr.mlx_model, speech.model}:
            assert profile in repos[repo].profiles, (repo, profile)


def test_checklist_says_what_is_missing(client: TestClient) -> None:
    d = client.get("/api/setup").json()
    items = {i["id"]: i for i in d["items"]}
    assert items["ffmpeg"]["ok"] and items["ffmpeg"]["required"]
    assert not items["llm"]["ok"] and "ANTHROPIC_API_KEY" in items["llm"]["fix"]
    faces = next(m for m in d["models"] if m["id"] == "insightface")
    assert faces["status"] == "missing" and faces["commercial"] is False
    assert not d["downloading"]
    c = client.get("/api/setup/config").json()
    assert [p["id"] for p in c["profiles"]] == list(PROFILE_NAMES)
    assert c["secrets_present"]["ANTHROPIC_API_KEY"] is False


def test_download_reports_progress_then_ready(
    client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    target = tmp_path / "models" / "light_asd" / "finetuning_TalkSet.model"
    monkeypatch.setattr(setup.Installer, "command", staticmethod(lambda i: fake_child(target)))
    assert client.post("/api/setup/models", json={"ids": ["light-asd"]}).json() == {
        "queued": ["light-asd"]
    }
    seen: list[float] = []

    def ready() -> bool:
        d = client.get("/api/setup").json()
        m = next(x for x in d["models"] if x["id"] == "light-asd")
        if m["progress"]:
            seen.append(m["progress"])
        return bool(m["status"] == "ready")

    wait(ready)
    assert seen and seen == sorted(seen) and 0 < seen[0] < 1


def test_failed_download_keeps_the_reason_and_can_retry(
    client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    target = tmp_path / "models" / "light_asd" / "finetuning_TalkSet.model"
    monkeypatch.setattr(
        setup.Installer, "command", staticmethod(lambda i: fake_child(target, fail=True))
    )
    client.post("/api/setup/models", json={"ids": ["light-asd"]})
    wait(lambda: not setup.installer.busy)
    assert setup.installer.state("light-asd") == {"status": "failed", "error": "no route to host"}
    monkeypatch.setattr(setup.Installer, "command", staticmethod(lambda i: fake_child(target)))
    client.post("/api/setup/models", json={"ids": ["light-asd"]})
    wait(lambda: not setup.installer.busy)
    assert setup.installer.state("light-asd") == {}


def test_stopping_and_bad_requests(
    client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert client.post("/api/setup/models", json={"ids": ["nope"]}).status_code == 422
    assert client.post("/api/setup/models", json={"profile": "best"}).status_code == 422
    target = tmp_path / "models" / "x" / "y"
    monkeypatch.setattr(setup.Installer, "command", staticmethod(lambda i: fake_child(target)))
    client.post("/api/setup/models", json={"ids": ["light-asd", "panns"]})
    wait(lambda: setup.installer._child is not None)
    assert client.delete("/api/setup/models").status_code == 204
    wait(lambda: not setup.installer.busy)
    assert setup.installer.state("light-asd")["error"] == "Stopped"
    assert setup.installer.state("panns") == {}  # never started


def test_the_language_model_setting_reaches_every_stage(monkeypatch: pytest.MonkeyPatch) -> None:
    from types import SimpleNamespace

    from amm.llm import provider as lp
    from amm.services import persona_llm
    from amm.stages import _llm, credits_parse, translate
    from amm.taxonomy.personas import load_personas

    def choose(setting: str, key: str | None, has_ollama: bool) -> tuple[str, str, str, bool]:
        st = SimpleNamespace(
            amm_llm_provider=setting, anthropic_api_key=key, ollama_base_url="x", ollama_max_ctx=1
        )
        for m in (_llm, credits_parse, translate):
            monkeypatch.setattr(m, "get_settings", lambda: st)
        monkeypatch.setattr("amm.core.config.get_settings", lambda: st)
        monkeypatch.setattr(lp, "_ollama_has", lambda *_: has_ollama)
        cfg: Any = SimpleNamespace(provider="auto")
        persona = (
            persona_llm.resolve_provider(load_personas(), "persona_tags") if key is None else 1
        )
        return (
            _llm.resolve("auto"),
            translate.resolve_provider(cfg),
            credits_parse.resolve_parser("auto"),
            persona is not None,
        )

    assert choose("none", "k", True)[:3] == ("none", "whisper", "rules")  # off is off, key or not
    assert choose("none", None, True) == ("none", "whisper", "rules", False)
    assert choose("claude", "k", False)[:3] == ("claude", "claude", "claude")
    assert choose("claude", None, True) == ("ollama", "whisper", "rules", True)
    # a newcomer with neither: those parts are skipped, the film does not fail
    assert choose("claude", None, False) == ("none", "whisper", "rules", False)
    assert choose("ollama", None, False)[:3] == ("ollama", "ollama", "rules")
