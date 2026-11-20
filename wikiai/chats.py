"""Saved conversations: one JSON file per chat in the app data folder."""

import json
import os
import re
import threading
import time
import uuid

from wikiai import prompts
from wikiai.paths import app_data_dir

_lock = threading.Lock()


def chats_dir():
    d = app_data_dir() / "chats"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _path(chat_id):
    if not re.fullmatch(r"[0-9a-f]{32}", chat_id or ""):
        raise KeyError(chat_id)
    return chats_dir() / f"{chat_id}.json"


def _write(chat):
    p = _path(chat["id"])
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(chat, ensure_ascii=False), "utf-8")
    os.replace(tmp, p)


def make_title(question):
    t = re.sub(r"\s+", " ", question).strip()
    return t if len(t) <= 70 else t[:67].rstrip() + "..."


def create(question):
    now = time.time()
    chat = {"id": uuid.uuid4().hex, "title": make_title(question), "created": now, "updated": now, "turns": []}
    with _lock:
        _write(chat)
    return chat


def load(chat_id):
    p = _path(chat_id)
    if not p.exists():
        raise KeyError(chat_id)
    return json.loads(p.read_text("utf-8"))


def list_chats():
    out = []
    for f in chats_dir().glob("*.json"):
        try:
            c = json.loads(f.read_text("utf-8"))
        except (OSError, ValueError):
            continue
        if not c.get("turns"):
            continue  # a chat whose first answer never finished
        out.append({"id": c["id"], "title": c.get("title") or "Untitled", "updated": c.get("updated", 0),
                    "turns": len(c.get("turns", [])),
                    "text": " ".join(t.get("question", "") for t in c.get("turns", []))[:2000]})
    out.sort(key=lambda c: c["updated"], reverse=True)
    return out


def append_turn(chat_id, turn):
    with _lock:
        chat = load(chat_id)
        chat["turns"].append(turn)
        chat["updated"] = time.time()
        _write(chat)


def rename(chat_id, title):
    with _lock:
        chat = load(chat_id)
        chat["title"] = make_title(title) or chat["title"]
        _write(chat)
        return chat


def delete(chat_id):
    with _lock:
        p = _path(chat_id)
        if p.exists():
            p.unlink()


def history_for_model(chat):
    """
    Earlier questions and answers for the model. Where it gave no real answer the answer is "": the app's notice is
    never sent back, and the question is kept only so a follow-up like "when was she born?" knows who "she" is.
    """
    return [{"q": t["question"], "a": prompts.answer_for_history(t.get("answer") or "")}
            for t in chat.get("turns", []) if t.get("question")]
