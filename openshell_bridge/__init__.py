"""Bounded literature tools. The default call uses recorded fixtures."""

__all__ = ["Bridge", "BridgeError", "Transport", "call"]


def __getattr__(name):
    if name in __all__:
        from . import bridge
        return getattr(bridge, name)
    raise AttributeError(name)
