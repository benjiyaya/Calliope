"""``edit_timeline`` row access (one saved cut per project)."""

from __future__ import annotations

import json
from typing import Any

from calliope import config
from calliope.db import get_db


def load_timeline(project_id: int) -> dict[str, Any] | None:
    """The saved document plus the row's ``updated_at``, or None when the
    project never saved a cut (the export then uses the auto-seed)."""
    conn = get_db(config.settings.db_path)
    try:
        row = conn.execute(
            "SELECT doc_json, updated_at FROM edit_timeline WHERE project_id = ?",
            (project_id,),
        ).fetchone()
    finally:
        conn.close()
    if row is None:
        return None
    try:
        doc = json.loads(row["doc_json"] or "{}")
    except json.JSONDecodeError:
        return None
    if not isinstance(doc, dict):
        return None
    return {"timeline": doc, "updated_at": row["updated_at"]}


# CURRENT_TIMESTAMP has one-second resolution; two autosaves inside the same
# second must still get different tokens, so the row carries sub-second time.
_STAMP = "strftime('%Y-%m-%d %H:%M:%f', 'now')"


def save_timeline(project_id: int, doc: dict[str, Any]) -> str:
    """Upsert the document; returns the row's new ``updated_at`` (the
    optimistic-concurrency token clients echo back as ``base_updated_at``)."""
    conn = get_db(config.settings.db_path)
    try:
        conn.execute(
            f"""
            INSERT INTO edit_timeline (project_id, doc_json, updated_at)
            VALUES (?, ?, {_STAMP})
            ON CONFLICT(project_id) DO UPDATE SET
              doc_json = excluded.doc_json, updated_at = {_STAMP}
            """,
            (project_id, json.dumps(doc)),
        )
        conn.commit()
        row = conn.execute(
            "SELECT updated_at FROM edit_timeline WHERE project_id = ?", (project_id,)
        ).fetchone()
        return str(row["updated_at"]) if row else ""
    finally:
        conn.close()


def delete_timeline(project_id: int) -> bool:
    conn = get_db(config.settings.db_path)
    try:
        cur = conn.execute("DELETE FROM edit_timeline WHERE project_id = ?", (project_id,))
        conn.commit()
        return cur.rowcount > 0
    finally:
        conn.close()


def patch_timeline_doc(project_id: int, mutate) -> None:
    """Apply ``mutate(doc)`` to the saved document in place (best effort — a
    missing or unreadable row is left alone)."""
    saved = load_timeline(project_id)
    if saved is None:
        return
    doc = saved["timeline"]
    mutate(doc)
    save_timeline(project_id, doc)


def stamp_last_rendered(project_id: int, movie_path: str) -> None:
    """Record the movie an export produced, WITHOUT touching ``updated_at``:
    the stamp is informational, and re-dating the row would 409 an editor tab
    that has the same cut open."""
    conn = get_db(config.settings.db_path)
    try:
        row = conn.execute(
            "SELECT doc_json FROM edit_timeline WHERE project_id = ?", (project_id,)
        ).fetchone()
        if row is None:
            return
        try:
            doc = json.loads(row["doc_json"] or "{}")
        except json.JSONDecodeError:
            return
        if not isinstance(doc, dict):
            return
        doc["lastRenderedAssetPath"] = movie_path
        conn.execute(
            "UPDATE edit_timeline SET doc_json = ? WHERE project_id = ?",
            (json.dumps(doc), project_id),
        )
        conn.commit()
    finally:
        conn.close()
