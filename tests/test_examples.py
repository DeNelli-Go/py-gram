import importlib.util
import pathlib

from pygram.secret import SecretMessage
from pygram.secret.wire import Media

EXAMPLES = pathlib.Path(__file__).resolve().parent.parent / "examples"


def load(name):
    path = EXAMPLES / f"{name}.py"
    spec = importlib.util.spec_from_file_location(f"example_{name}", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_every_example_compiles():
    files = sorted(EXAMPLES.glob("*.py"))
    assert files
    for path in files:
        compile(path.read_text(), str(path), "exec")


def test_secret_file_example_describes_a_text_message():
    mod = load("secret_file")
    m = SecretMessage(chat_id=1, random_id=2, date=0, text="hello")
    assert mod.describe(m) == "hello"


def test_secret_file_example_describes_a_file():
    mod = load("secret_file")
    media = Media(kind="document", key=b"k" * 32, iv=b"i" * 32, size=2048, file_name="notes.pdf")
    m = SecretMessage(chat_id=1, random_id=2, date=0, has_media=True, media=media)
    text = mod.describe(m)
    assert "notes.pdf" in text
    assert "2048 bytes" in text


def test_secret_file_example_describes_a_service_message():
    from pygram.secret import Action

    mod = load("secret_file")
    m = SecretMessage(chat_id=1, random_id=2, date=0, service=Action("typing", typing=True))
    assert mod.describe(m) == "service typing"


def test_secret_file_example_parses_its_flags(monkeypatch):
    import sys

    mod = load("secret_file")
    monkeypatch.setattr(sys, "argv", ["secret_file.py", "--peer", "someone", "--file", "a.txt",
                                      "--caption", "hi", "--ttl", "10"])
    args = mod.parse_args()
    assert args.peer == "someone"
    assert args.file == "a.txt"
    assert args.caption == "hi"
    assert args.ttl == 10
