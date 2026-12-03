#!/usr/bin/env python3
"""Refresh pygram/raw/schema.tl from Telegram's public TL schema.

Usage: python3 compiler/update_schema.py
Needs network access to core.telegram.org. Writes the MTProto service schema
first and the API schema after it, so API names win when both define one
(for example ``message``). Bump ``LAYER`` in pygram/__init__.py to the layer printed.
"""
import json
import os
import re
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, "pygram", "raw", "schema.tl")


def get(url):
    return json.load(urllib.request.urlopen(url))


def line(name, cid, params, typ):
    ps = " ".join(f"{p['name']}:{p['type']}" for p in params)
    return f"{name}#{int(cid) & 0xFFFFFFFF:08x} {ps + ' ' if ps else ''}= {typ};"


def main():
    api = get("https://core.telegram.org/schema/json")
    mt = get("https://core.telegram.org/schema/mtproto-json")
    types_, funcs = [], []
    for src in (mt, api):
        types_ += [line(c["predicate"], c["id"], c["params"], c["type"]) for c in src["constructors"]]
        funcs += [line(m["method"], m["id"], m["params"], m["type"]) for m in src["methods"]]
    with open(OUT, "w", encoding="utf-8") as f:
        f.write("---types---\n" + "\n".join(types_) + "\n\n---functions---\n" + "\n".join(funcs) + "\n")
    page = urllib.request.urlopen("https://core.telegram.org/schema").read().decode()
    print("constructors:", len(types_), "methods:", len(funcs), "layer:", re.findall(r"Layer (\d+)", page)[:1])


if __name__ == "__main__":
    main()
