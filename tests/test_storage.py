import sqlite3

import pytest

from pygram import Client
from pygram.errors import PygramError
from pygram.storage import EncryptedStorage


def test_roundtrip_all_types(tmp_path):
    st = EncryptedStorage("t", str(tmp_path), "pw")
    st.set("dc_id", 4)
    st.set("is_bot", False)
    st.set("auth_key", b"\x01\x02\xff" * 100)
    st.set("label", "kozhikode")
    st.set("neg", -7)
    assert st.get("dc_id") == 4
    assert st.get("is_bot") is False
    assert st.get("auth_key") == b"\x01\x02\xff" * 100
    assert st.get("label") == "kozhikode"
    assert st.get("neg") == -7
    assert st.get("missing") is None
    st.delete("label")
    assert st.get("label") is None
    st.close()


def test_nothing_plaintext_on_disk(tmp_path):
    secret = b"super-secret-auth-key-material"
    st = EncryptedStorage("t", str(tmp_path), "pw")
    st.set("auth_key", secret)
    st.set("user_id", 424242)
    st.close()
    db = sqlite3.connect(str(tmp_path / "t.session"))
    rows = db.execute("SELECT k, v, t FROM kv").fetchall()
    db.close()
    for k, v, t in rows:
        assert secret not in (bytes(v) if isinstance(v, (bytes, memoryview)) else str(v).encode())
        assert b"424242" not in str(v).encode()
    blob = next(v for k, v, t in rows if k == "auth_key")
    assert bytes(blob).startswith(b"PG1")
    salt_row = next(v for k, v, t in rows if k == "__kdf_salt__")
    assert len(bytes(salt_row)) == 16


def test_wrong_passphrase_rejected(tmp_path):
    st = EncryptedStorage("t", str(tmp_path), "right")
    st.set("user_id", 1)
    st.close()
    other = EncryptedStorage("t", str(tmp_path), "wrong")
    with pytest.raises(PygramError):
        other.get("user_id")
    other.close()


def test_reopen_with_same_passphrase(tmp_path):
    st = EncryptedStorage("t", str(tmp_path), "pw")
    st.set("auth_key", b"key" * 50)
    st.close()
    again = EncryptedStorage("t", str(tmp_path), "pw")
    assert again.get("auth_key") == b"key" * 50
    again.close()


def test_needs_a_passphrase(tmp_path):
    with pytest.raises(PygramError):
        EncryptedStorage("t", str(tmp_path), "")


def test_client_passphrase_builds_encrypted_storage(tmp_path):
    app = Client("enc", 1, "hash", workdir=str(tmp_path), passphrase="pw")
    assert isinstance(app.storage, EncryptedStorage)
    app.storage.set("user_id", 9)
    assert app.storage.get("user_id") == 9
