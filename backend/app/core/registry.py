"""Analyzer registry with auto-discovery.

Every module in app/analyzers/ that defines a subclass of Analyzer is
discovered at startup. Adding a new analyzer = adding one file.
"""
import importlib
import pkgutil

from app.analyzers.base import Analyzer

_registry: dict[str, Analyzer] = {}


def discover() -> dict[str, Analyzer]:
    """Import every module under app.analyzers and instantiate Analyzer subclasses."""
    global _registry
    if _registry:
        return _registry

    import app.analyzers as pkg

    for modinfo in pkgutil.iter_modules(pkg.__path__):
        if modinfo.name == "base":
            continue
        module = importlib.import_module(f"app.analyzers.{modinfo.name}")
        for obj in vars(module).values():
            if (
                isinstance(obj, type)
                and issubclass(obj, Analyzer)
                and obj is not Analyzer
            ):
                instance = obj()
                _registry[instance.id] = instance
    return _registry


def get(analyzer_id: str) -> Analyzer | None:
    return discover().get(analyzer_id)


def all_analyzers() -> list[Analyzer]:
    return list(discover().values())
