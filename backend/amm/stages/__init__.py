"""Built-in stages. Importing this package registers them in DAG order (a stage's dependencies
must be registered before it, so keep this order):

    ingest ─┬─ proxy ── thumbnails
            └─ audio ── waveform
"""

# isort: off
from amm.stages import ingest  # noqa: F401
from amm.stages import proxy  # noqa: F401
from amm.stages import audio  # noqa: F401
from amm.stages import thumbnails  # noqa: F401
from amm.stages import waveform  # noqa: F401

# isort: on
