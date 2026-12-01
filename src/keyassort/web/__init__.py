"""Web UI package for keyassort-oss.

The application lives in :mod:`keyassort.web.app`; this module stays import
free of side effects so ``python -m keyassort.web.app`` and programmatic
``create_app()`` use behave identically.
"""

__all__ = ["create_app", "main"]


def __getattr__(name):  # pragma: no cover - lazy re-export
    if name in __all__:
        from keyassort.web import app as _app

        return getattr(_app, name)
    raise AttributeError(name)
