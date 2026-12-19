"""Wake word training pipeline for household custom models.

This package implements the local-only training/evaluation/packaging pipeline
that consumes the household wake-voice recording store/export, optionally
augments with locally generated child-like synthetic positives, trains a
microWakeWord streaming model, evaluates it, and produces validated HomeHub
custom wake model files ready to upload/install on household Echo satellites.
"""

__version__ = "0.1.0"
