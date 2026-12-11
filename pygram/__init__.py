"""Pygram - an unofficial Telegram MTProto client library for Python."""

__version__ = "1.3.1"
__author__ = "Shamil Habeeb Nelli"

LAYER = 225  # the TL schema layer in pygram/raw/schema.tl

from .callbacks import CallbackData, CustomField, custom_type, field  # noqa: E402
from .client import Client  # noqa: E402
from .types import (Audio, CallbackQuery, Chat, Document, InlineKeyboardButton,  # noqa: E402
                    InlineKeyboardMarkup, Location, Message, MessageEntity, Photo, PhotoSize,
                    Update, User, Video, Voice)

__all__ = ["Client", "CallbackData", "CustomField", "custom_type", "field", "LAYER", "__version__", "User", "Chat", "Message", "MessageEntity", "Photo",
           "PhotoSize", "Document", "Video", "Audio", "Voice", "Location", "InlineKeyboardButton",
           "InlineKeyboardMarkup", "CallbackQuery", "Update"]
