"""Pygram - an unofficial Telegram MTProto client library for Python."""

__version__ = "0.1.0"
__author__ = "Shamil Habeeb Nelli"

LAYER = 225  # the TL schema layer in pygram/raw/schema.tl

from .client import Client  # noqa: E402

__all__ = ["Client", "LAYER", "__version__"]
