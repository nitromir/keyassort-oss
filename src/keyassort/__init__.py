"""Open-source toolkit for KeyAssort ``.kap`` projects.

The public API is :class:`keyassort.kap.KapProject` plus the crypto helpers.
The CLI lives in :mod:`keyassort.cli`, the web UI in :mod:`keyassort.web`.
"""

from __future__ import annotations

from .crypto import decrypt, decrypt_text, encrypt
from .db import KapDatabaseError, KapError
from .kap import KapProject
from .models import Cluster, Group, Phrase, ProjectInfo

__version__ = "0.1.0"

__all__ = [
    "Cluster",
    "Group",
    "KapDatabaseError",
    "KapError",
    "KapProject",
    "Phrase",
    "ProjectInfo",
    "__version__",
    "decrypt",
    "decrypt_text",
    "encrypt",
]
