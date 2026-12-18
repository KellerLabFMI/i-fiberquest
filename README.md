# FiberQuest
UI for multisite fiber photometry and opto stimulation acquisition

## Setup

The environment is managed with [uv](https://docs.astral.sh/uv/).

```
uv sync                    # development computer (simulated devices)
uv sync --extra hardware   # rig computer (adds PyVCAM)
uv run pytest
```

On the rig you also need the NI-DAQmx driver and the Photometrics PVCAM runtime.

The full specification is in [docs/specification.md](docs/specification.md).
