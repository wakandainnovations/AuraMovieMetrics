from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from amm.taxonomy import TaxonomyError, load_emotions, load_scene_types
from amm.taxonomy.loader import TAXONOMY_DIR, load_emotions_from, load_scene_types_from

PLAN_FAMILIES = {
    "joy", "love", "sadness", "fear", "anger", "surprise", "disgust",
    "heroism", "tension", "calm", "devotion", "boredom",
}  # fmt: skip


def test_emotions_match_plan() -> None:
    tax = load_emotions()
    assert set(tax.family_ids) == PLAN_FAMILIES
    assert tax.family_of("goosebumps") == "heroism"
    assert tax.family_of("realization") == "surprise"
    assert "excitement" in tax.family("joy").nuances
    assert tax.family("boredom").scope == "audience"
    assert "boredom" not in tax.expressed_families()


def test_scene_types_match_plan() -> None:
    tax = load_scene_types()
    for required in ("hero_intro", "interval_block", "climax", "song", "item_number", "flashback"):
        assert required in tax.scene_type_ids
    assert len(tax.scene_type_ids) == 24
    assert "mythological" in tax.genre_ids


def _mutated(src: str, tmp_path: Path, mutate: object) -> Path:
    data = yaml.safe_load((TAXONOMY_DIR / src).read_text())
    mutate(data)  # type: ignore[operator]
    out = tmp_path / src
    out.write_text(yaml.safe_dump(data))
    return out


@pytest.mark.parametrize(
    "mutate",
    [
        lambda d: d["families"][1]["nuances"].append("excitement"),  # nuance in two families
        lambda d: d["families"].append(dict(d["families"][0])),  # duplicate family
        lambda d: d["families"][0].update(color="amber"),
        lambda d: d["families"][0].update(color_light="#FFF"),
        lambda d: d["families"][0].update(valence=2),
        lambda d: d["families"][0].update(id="Joy"),
        lambda d: d["families"][0].update(unexpected=True),
        lambda d: d.update(version="1"),
    ],
)
def test_bad_emotions_rejected(tmp_path: Path, mutate: object) -> None:
    with pytest.raises(TaxonomyError):
        load_emotions_from(_mutated("emotions.yaml", tmp_path, mutate))


@pytest.mark.parametrize(
    "mutate",
    [
        lambda d: d["scene_types"].append({"id": "climax", "label": "x", "group": "structure"}),
        lambda d: d["scene_types"][0].update(group="nope"),
        lambda d: d["genres"].append({"id": "Bad Id", "label": "x"}),
    ],
)
def test_bad_scene_types_rejected(tmp_path: Path, mutate: object) -> None:
    with pytest.raises(TaxonomyError):
        load_scene_types_from(_mutated("scene_types.yaml", tmp_path, mutate))


def test_unparseable_yaml(tmp_path: Path) -> None:
    bad = tmp_path / "emotions.yaml"
    bad.write_text("families: [unclosed")
    with pytest.raises(TaxonomyError):
        load_emotions_from(bad)
