"""Built-in stages. Importing this package registers them in DAG order (a stage's dependencies
must be registered before it, so keep this order):

    ingest ─┬─ proxy ─┬─ thumbnails
            │         └─ shots ─┬─ shot_embeddings ─┐
            │                   ├─ credit_regions ──┴─ scenes
            └─ audio ── waveform
"""

# isort: off
from amm.stages import ingest  # noqa: F401
from amm.stages import proxy  # noqa: F401
from amm.stages import audio  # noqa: F401
from amm.stages import thumbnails  # noqa: F401
from amm.stages import waveform  # noqa: F401
from amm.stages import shots  # noqa: F401
from amm.stages import shot_embeddings  # noqa: F401
from amm.stages import credit_regions  # noqa: F401
from amm.stages import scenes  # noqa: F401

# isort: on
