"""Typed ``callback_data`` for inline keyboard buttons.

Telegram caps callback data at 64 bytes, so a payload is a short prefix, a
colon, and the fields packed into a small binary record encoded with
base64url. A subclass declares its fields as annotations, and ``unpack``
checks a payload against that declaration before your handler sees it.
"""
from __future__ import annotations

import base64
import binascii
import enum
import re
import struct
import types as pytypes
from dataclasses import dataclass
from typing import Any, Callable, ClassVar, Dict, Optional, Tuple, Union, get_args, get_origin, get_type_hints

from .errors import CallbackDataError
from .raw import types as raw
from .types import CallbackQuery, Update

SEPARATOR = ":"
MAX_LENGTH = 64
PREFIX_PATTERN = re.compile(r"[A-Za-z0-9_-]{1,32}")

_KINDS = {int: "int", bool: "bool", str: "str", bytes: "bytes", float: "float"}
_BY_NAME = {"int": int, "bool": bool, "str": str, "bytes": bytes, "float": float}
_MISSING = object()


@dataclass
class _Rule:
    default: Any = _MISSING
    ge: Any = None
    le: Any = None
    pattern: Optional[str] = None
    check: Optional[Callable[[Any], Any]] = None

    def used(self) -> bool:
        return any(v is not None for v in (self.ge, self.le, self.pattern, self.check))


@dataclass
class _Field:
    name: str
    kind: str
    optional: bool = False
    required: bool = False
    default: Any = None
    enum: Any = None
    rule: Optional[_Rule] = None
    custom: Any = None


def field(default: Any = _MISSING, *, ge: Any = None, le: Any = None, pattern: Optional[str] = None,
          check: Optional[Callable[[Any], Any]] = None) -> Any:
    """Declare a field with a default and/or constraints::

        count: int = field(default=0, ge=0, le=100)
        code: str = field(pattern=r"[A-Z]{2}")
    """
    return _Rule(default, ge, le, pattern, check)


class CustomField:
    """A field type of your own, stored as a fixed number of bytes."""

    size: ClassVar[int] = 0
    check: ClassVar[Optional[Callable[[Any], Any]]] = None

    @staticmethod
    def encode(value: Any) -> bytes:
        raise NotImplementedError

    @staticmethod
    def decode(data: bytes) -> Any:
        raise NotImplementedError


def custom_type(name: str, size: int, encode: Callable[[Any], bytes], decode: Callable[[bytes], Any],
                check: Optional[Callable[[Any], Any]] = None) -> type:
    """Build a fixed-width field type from an encoder and a decoder::

        RGB = custom_type("RGB", 3, lambda v: bytes(v), lambda b: tuple(b))

        class Swatch(CallbackData):
            prefix = "swatch"
            colour: RGB
    """
    if size < 1:
        raise ValueError("a custom field type needs a size of at least one byte")
    return type(name, (CustomField,), {"size": size, "encode": staticmethod(encode),
                                       "decode": staticmethod(decode),
                                       "check": staticmethod(check) if check is not None else None})


def _hints(klass) -> Dict[str, Any]:
    names = klass.__dict__.get("__annotations__", {})
    try:
        resolved = get_type_hints(klass)
    except Exception:
        resolved = {}
    out = {}
    for name in names:
        hint = resolved.get(name, names[name])
        if isinstance(hint, str):
            hint = _BY_NAME.get(hint, hint)
        out[name] = hint
    return out


def _make_field(name: str, hint: Any, default: Any) -> _Field:
    optional = False
    origin = get_origin(hint)
    if origin is Union or origin is pytypes.UnionType:
        args = get_args(hint)
        inner = [a for a in args if a is not type(None)]
        if len(args) != 2 or len(inner) != 1:
            raise TypeError(f"callback field {name!r} needs a single type, optionally with None")
        hint = inner[0]
        optional = True
    kind = _KINDS.get(hint)
    enum_type = None
    custom_type_class = None
    if kind is None and isinstance(hint, type) and issubclass(hint, enum.IntEnum):
        kind = "enum"
        enum_type = hint
    if kind is None and isinstance(hint, type) and issubclass(hint, CustomField):
        kind = "custom"
        custom_type_class = hint
    if kind is None:
        raise TypeError(f"callback field {name!r} is {hint!r}; use int, bool, str, bytes, float, an IntEnum "
                        "or a custom_type()")
    rule = default if isinstance(default, _Rule) else None
    if rule is not None:
        default = rule.default
        if (rule.ge is not None or rule.le is not None) and kind not in ("int", "float", "enum"):
            raise TypeError(f"callback field {name!r} takes ge and le only when it is a number")
        if rule.pattern is not None and kind != "str":
            raise TypeError(f"callback field {name!r} takes pattern only when it is a str")
    if default is _MISSING:
        built = _Field(name, kind, optional, not optional, None, enum_type, rule, custom_type_class)
    elif default is None:
        if not optional:
            raise TypeError(f"callback field {name!r} is not optional, so its default cannot be None")
        built = _Field(name, kind, True, False, None, enum_type, rule, custom_type_class)
    else:
        built = _Field(name, kind, optional, False, default, enum_type, rule, custom_type_class)
        _check_value(built, default)
        _check_rule(built, default)
    return built


def _check_value(field: _Field, value: Any) -> None:
    if field.kind == "enum":
        if isinstance(value, field.enum):
            return
        try:
            field.enum(value)
        except ValueError:
            names = ", ".join(member.name for member in field.enum)
            raise CallbackDataError(f"{field.name} must be one of {names}, got {value!r}") from None
        return
    if field.kind == "custom":
        _run_check(field.name, field.custom.check, value)
        return
    ok = {
        "int": isinstance(value, int) and not isinstance(value, bool),
        "bool": isinstance(value, bool),
        "str": isinstance(value, str),
        "bytes": isinstance(value, (bytes, bytearray, memoryview)),
        "float": isinstance(value, (int, float)) and not isinstance(value, bool),
    }[field.kind]
    if not ok:
        raise CallbackDataError(f"{field.name} must be {field.kind}, got {type(value).__name__}")


def _run_check(name: str, check: Optional[Callable[[Any], Any]], value: Any) -> None:
    if check is None:
        return
    try:
        passed = check(value)
    except Exception as error:
        raise CallbackDataError(f"{name}: {error}") from None
    if not passed:
        raise CallbackDataError(f"{name} did not pass its check")


def _check_rule(field: _Field, value: Any) -> None:
    rule = field.rule
    if rule is None:
        return
    if rule.ge is not None and value < rule.ge:
        raise CallbackDataError(f"{field.name} is {value}, the smallest allowed is {rule.ge}")
    if rule.le is not None and value > rule.le:
        raise CallbackDataError(f"{field.name} is {value}, the largest allowed is {rule.le}")
    if rule.pattern is not None and not re.fullmatch(rule.pattern, value):
        raise CallbackDataError(f"{field.name} does not match {rule.pattern!r}")
    _run_check(field.name, rule.check, value)


def _write_varint(out: bytearray, number: int) -> None:
    while True:
        byte = number & 0x7F
        number >>= 7
        if number:
            out.append(byte | 0x80)
        else:
            out.append(byte)
            return


def _read_varint(body: bytes, pos: int) -> Tuple[int, int]:
    shift = 0
    value = 0
    while True:
        if pos >= len(body):
            raise CallbackDataError("the payload ends in the middle of a number")
        byte = body[pos]
        pos += 1
        value |= (byte & 0x7F) << shift
        if not byte & 0x80:
            return value, pos
        shift += 7
        if shift > 70:
            raise CallbackDataError("a number in the payload is longer than the schema allows")


def _write(out: bytearray, field: _Field, value: Any) -> None:
    if field.kind in ("int", "enum"):
        number = int(value)
        _write_varint(out, number * 2 if number >= 0 else -number * 2 - 1)
    elif field.kind == "float":
        out += struct.pack(">d", float(value))
    elif field.kind == "custom":
        data = field.custom.encode(value)
        if len(data) != field.custom.size:
            raise CallbackDataError(f"{field.name} encoded to {len(data)} bytes, "
                                    f"{field.custom.__name__} is {field.custom.size}")
        out += data
    else:
        data = value.encode() if field.kind == "str" else bytes(value)
        _write_varint(out, len(data))
        out += data


def _read(body: bytes, pos: int, field: _Field) -> Tuple[Any, int]:
    if field.kind in ("int", "enum"):
        number, pos = _read_varint(body, pos)
        value = (number >> 1) ^ -(number & 1)
        if field.kind == "int":
            return value, pos
        try:
            return field.enum(value), pos
        except ValueError:
            raise CallbackDataError(f"{field.name} is {value}, which is not a {field.enum.__name__}") from None
    if field.kind == "float":
        if pos + 8 > len(body):
            raise CallbackDataError(f"{field.name} needs 8 bytes, the payload has {len(body) - pos}")
        return struct.unpack(">d", body[pos:pos + 8])[0], pos + 8
    if field.kind == "custom":
        size = field.custom.size
        if pos + size > len(body):
            raise CallbackDataError(f"{field.name} needs {size} bytes, the payload has {len(body) - pos}")
        try:
            return field.custom.decode(body[pos:pos + size]), pos + size
        except Exception as error:
            raise CallbackDataError(f"{field.name}: {error}") from None
    size, pos = _read_varint(body, pos)
    if pos + size > len(body):
        raise CallbackDataError(f"{field.name} needs {size} bytes, the payload has {len(body) - pos}")
    chunk = body[pos:pos + size]
    pos += size
    if field.kind == "bytes":
        return chunk, pos
    try:
        return chunk.decode(), pos
    except UnicodeDecodeError:
        raise CallbackDataError(f"{field.name} is not valid UTF-8") from None


class CallbackData:
    """A typed callback payload.

    Give the class a prefix and declare its fields as annotations::

        class Menu(CallbackData):
            prefix = "menu"
            page: int
            item: Optional[str] = None
            shown: bool = False

        button = InlineKeyboardButton(text="Next", callback_data=Menu(page=2))

    ``pack`` returns the string for ``callback_data`` and raises when the
    result would not fit Telegram's 64 bytes. ``unpack`` reads it back and
    raises :class:`~pygram.errors.CallbackDataError` when the payload does not
    match the declaration. Call it on the base class to let the prefix pick
    the schema.
    """

    prefix: ClassVar[str] = ""
    _schema: ClassVar[Dict[str, _Field]] = {}
    _registry: ClassVar[Dict[str, type]] = {}

    def __init_subclass__(cls, **kwargs):
        super().__init_subclass__(**kwargs)
        prefix = cls.__dict__.get("prefix", "")
        if not isinstance(prefix, str) or not PREFIX_PATTERN.fullmatch(prefix):
            raise TypeError(f"{cls.__name__} needs a prefix of 1 to 32 letters, digits, _ or -")
        taken = CallbackData._registry.get(prefix)
        if taken is not None and taken is not cls:
            raise TypeError(f"the callback prefix {prefix!r} already belongs to {taken.__name__}")
        fields: Dict[str, _Field] = {}
        for klass in reversed(cls.__mro__):
            if klass is CallbackData or not issubclass(klass, CallbackData):
                continue
            for name, hint in _hints(klass).items():
                fields[name] = _make_field(name, hint, klass.__dict__.get(name, _MISSING))
        cls._schema = fields
        CallbackData._registry[prefix] = cls

    def __init__(self, **values: Any) -> None:
        schema = type(self)._schema
        for name in values:
            if name not in schema:
                raise CallbackDataError(f"{type(self).__name__} has no field {name!r}")
        for field in schema.values():
            if field.name in values:
                value = values[field.name]
                if value is None and field.optional:
                    setattr(self, field.name, None)
                    continue
                _check_value(field, value)
                _check_rule(field, value)
                setattr(self, field.name, self._convert(field, value))
            elif field.required:
                raise CallbackDataError(f"{type(self).__name__} needs a value for {field.name!r}")
            else:
                setattr(self, field.name, field.default)

    @staticmethod
    def _convert(field: _Field, value: Any) -> Any:
        if field.kind == "enum":
            return value if isinstance(value, field.enum) else field.enum(value)
        if field.kind == "float":
            return float(value)
        return value

    def _body(self) -> bytes:
        fields = list(type(self)._schema.values())
        bools = [f for f in fields if f.kind == "bool"]
        optionals = [f for f in fields if f.optional]
        bits = bytearray((len(bools) + 7) // 8 + (len(optionals) + 7) // 8)
        for i, item in enumerate(bools):
            if getattr(self, item.name):
                bits[i // 8] |= 1 << (i % 8)
        start = (len(bools) + 7) // 8
        for i, item in enumerate(optionals):
            if getattr(self, item.name) is not None:
                bits[start + i // 8] |= 1 << (i % 8)
        body = bytearray(bits)
        for item in fields:
            if item.kind == "bool":
                continue
            value = getattr(self, item.name)
            if value is None and item.optional:
                continue
            _write(body, item, value)
        return bytes(body)

    def pack(self) -> str:
        """Encode the fields into the string a button carries."""
        text = base64.urlsafe_b64encode(self._body()).decode().rstrip("=")
        data = f"{type(self).prefix}{SEPARATOR}{text}"
        if len(data) > MAX_LENGTH:
            raise CallbackDataError(f"{len(data)} bytes of callback data, Telegram allows {MAX_LENGTH}")
        return data

    def pack_bytes(self) -> bytes:
        """The packed record, without the prefix and the base64."""
        return self._body()

    def byte_size(self) -> int:
        """How many bytes this payload takes in ``callback_data``."""
        return len(self.pack())

    @classmethod
    def unpack(cls, data: Union[str, bytes]) -> "CallbackData":
        """Decode a payload, checking every field against the schema."""
        text = data.decode() if isinstance(data, (bytes, bytearray)) else data
        if not isinstance(text, str):
            raise CallbackDataError(f"cannot read callback data from {type(data).__name__}")
        schema: type = cls
        if cls is CallbackData:
            prefix, sep, rest = text.partition(SEPARATOR)
            if not sep:
                raise CallbackDataError(f"{text!r} carries no schema prefix")
            schema = cls._registry.get(prefix)
            if schema is None:
                raise CallbackDataError(f"no callback schema uses the prefix {prefix!r}")
            text = rest
        else:
            head = f"{cls.prefix}{SEPARATOR}"
            if not text.startswith(head):
                raise CallbackDataError(f"{text!r} is not a {cls.__name__} payload")
            text = text[len(head):]
        return schema._decode(text)

    @classmethod
    def try_unpack(cls, data: Union[str, bytes]) -> Optional["CallbackData"]:
        """Like :meth:`unpack`, but None when the payload does not fit."""
        try:
            return cls.unpack(data)
        except CallbackDataError:
            return None

    @classmethod
    def unpack_bytes(cls, data: Union[bytes, bytearray, memoryview]) -> "CallbackData":
        """Decode a record produced by :meth:`pack_bytes`."""
        return cls._from_body(bytes(data))

    @classmethod
    def _decode(cls, text: str) -> "CallbackData":
        padded = text + "=" * (-len(text) % 4)
        try:
            body = base64.b64decode(padded, altchars=b"-_", validate=True)
        except (binascii.Error, ValueError):
            raise CallbackDataError(f"{text!r} is not base64url") from None
        return cls._from_body(body)

    @classmethod
    def _from_body(cls, body: bytes) -> "CallbackData":
        fields = list(cls._schema.values())
        bools = [f for f in fields if f.kind == "bool"]
        optionals = [f for f in fields if f.optional]
        start = (len(bools) + 7) // 8
        size = start + (len(optionals) + 7) // 8
        if len(body) < size:
            raise CallbackDataError(f"the record is too short for {cls.__name__}")
        values: Dict[str, Any] = {}
        for i, item in enumerate(bools):
            values[item.name] = bool(body[i // 8] & (1 << (i % 8)))
        pos = size
        for i, item in enumerate(optionals):
            if not body[start + i // 8] & (1 << (i % 8)):
                values[item.name] = None
        for item in fields:
            if item.kind == "bool" or (item.optional and values.get(item.name, _MISSING) is None):
                continue
            values[item.name], pos = _read(body, pos, item)
        if pos != len(body):
            raise CallbackDataError(f"{cls.__name__} read {pos} of {len(body)} bytes, "
                                    "so the payload does not match the schema")
        return cls(**values)

    @classmethod
    def filter(cls, **match: Any) -> Callable[[Any], bool]:
        """A predicate for ``Client.on_update`` that matches this schema."""
        return callback_filter(cls, **match)

    @classmethod
    def from_update(cls, update: Any) -> "CallbackData":
        """Unpack the payload carried by a callback query update."""
        data = callback_data(update)
        if data is None:
            raise CallbackDataError("this update carries no callback data")
        return cls.unpack(data)

    @classmethod
    def from_dict(cls, values: Dict[str, Any]) -> "CallbackData":
        return cls(**values)

    def copy(self, **changes: Any) -> "CallbackData":
        values = self.to_dict()
        values.update(changes)
        return type(self)(**values)

    def to_dict(self) -> Dict[str, Any]:
        return {item.name: getattr(self, item.name) for item in type(self)._schema.values()}

    def __eq__(self, other: object) -> bool:
        return type(self) is type(other) and self.to_dict() == other.to_dict()  # type: ignore[attr-defined]

    def __hash__(self) -> int:
        return hash((type(self), tuple(self.to_dict().items())))

    def __repr__(self) -> str:
        parts = ", ".join(f"{k}={v!r}" for k, v in self.to_dict().items())
        return f"{type(self).__name__}({parts})"


def find_callback(update: Any) -> Optional[Tuple[Any, Tuple[Any, ...], Tuple[Any, ...]]]:
    """The callback query in an update, with the users and chats around it."""
    if isinstance(update, raw.UpdateBotCallbackQuery):
        return update, (), ()
    if isinstance(update, (raw.Updates, raw.UpdatesCombined)):
        for item in update.updates:
            if isinstance(item, raw.UpdateBotCallbackQuery):
                return item, tuple(update.users or ()), tuple(update.chats or ())
        return None
    if isinstance(update, Update):
        return find_callback(update.callback_query) if update.callback_query is not None else None
    if isinstance(update, CallbackQuery):
        return update, (), ()
    return None


def callback_data(update: Any) -> Optional[str]:
    """The payload string a callback query update carries, or None."""
    found = find_callback(update)
    if found is None:
        return None
    data = getattr(found[0], "data", None)
    if data is None:
        return None
    return data.decode(errors="replace") if isinstance(data, (bytes, bytearray)) else data


def parse_callback(update: Any) -> Tuple[Any, str]:
    """The high-level :class:`~pygram.types.CallbackQuery` and its payload."""
    found = find_callback(update)
    if found is None:
        raise CallbackDataError("this update carries no callback query")
    query, users, chats = found
    if not isinstance(query, CallbackQuery):
        query = CallbackQuery.from_raw(query, users, chats)
    return query, callback_data(update) or ""


def callback_filter(schema: Optional[type] = None, prefix: Optional[str] = None,
                    **match: Any) -> Callable[[Any], bool]:
    """A predicate for ``Client.on_update``, by schema, prefix or field values.

    With a schema it unpacks the payload and compares the fields named in
    ``match``. With a prefix it matches payloads that start with it. With
    neither it matches every callback query.
    """
    if schema is not None and prefix is not None:
        raise CallbackDataError("pass a schema or a prefix, not both")

    def predicate(update: Any) -> bool:
        data = callback_data(update)
        if data is None:
            return False
        if schema is not None:
            try:
                parsed = schema.unpack(data)
            except CallbackDataError:
                return False
            return all(getattr(parsed, name) == value for name, value in match.items())
        if prefix is not None:
            return data == prefix or data.startswith(prefix + SEPARATOR)
        return True

    return predicate
