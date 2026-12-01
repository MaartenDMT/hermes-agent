"""Focused tests for active_pr respawn guard unblock lift and stuck-warning suppression."""

from __future__ import annotations

import sqlite3
import time

from hermes_cli import kanban_db_dispatch as kbd


def _make_db() -> sqlite3.Connection:
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    conn.executescript(
        """
        CREATE TABLE tasks (
            id TEXT PRIMARY KEY,
            last_failure_error TEXT
        );
        CREATE TABLE task_runs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            task_id TEXT NOT NULL,
            outcome TEXT,
            ended_at INTEGER,
            metadata TEXT
        );
        CREATE TABLE task_events (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            task_id TEXT NOT NULL,
            kind TEXT NOT NULL,
            payload TEXT,
            created_at INTEGER NOT NULL
        );
        CREATE TABLE task_comments (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            task_id TEXT NOT NULL,
            body TEXT NOT NULL,
            created_at INTEGER NOT NULL
        );
        """
    )
    return conn


def test_active_pr_lifted_by_unblocked_event_strictly_after_pr_comment() -> None:
    now = int(time.time())
    conn = _make_db()
    conn.execute("INSERT INTO tasks (id, last_failure_error) VALUES (?, NULL)", ("t_abc12345",))
    conn.execute(
        "INSERT INTO task_comments (task_id, body, created_at) VALUES (?, ?, ?)",
        ("t_abc12345", "Opened https://github.com/MaartenDMT/maos-mission-control/pull/305", now - 60),
    )

    # Guarded before any handoff/unblock event.
    assert kbd.check_respawn_guard(conn, "t_abc12345") == "active_pr"

    # Same-second tie stays guarded (fail closed).
    conn.execute(
        "INSERT INTO task_events (task_id, kind, payload, created_at) VALUES (?, ?, ?, ?)",
        ("t_abc12345", "unblocked", "{}", now - 60),
    )
    assert kbd.check_respawn_guard(conn, "t_abc12345") == "active_pr"

    # Explicit unblock strictly after the PR comment lifts active_pr immediately.
    conn.execute(
        "INSERT INTO task_events (task_id, kind, payload, created_at) VALUES (?, ?, ?, ?)",
        ("t_abc12345", "unblocked", "{}", now - 30),
    )
    assert kbd.check_respawn_guard(conn, "t_abc12345") is None


def test_active_pr_only_held_distinguishes_pure_pr_wait_from_real_stalls() -> None:
    pure = kbd.DispatchResult(respawn_guarded=[("t_030d63ce", "active_pr")])
    assert kbd.active_pr_only_held([pure]) == ["t_030d63ce"]

    # Mixed respawn guard reasons must stay in the stuck warning path.
    mixed = kbd.DispatchResult(
        respawn_guarded=[("t_030d63ce", "active_pr"), ("t_11111111", "recent_success")]
    )
    assert kbd.active_pr_only_held([mixed]) == []

    # Any other hold (unassigned, locked, rate-limited, memory pressure) returns empty.
    with_unassigned = kbd.DispatchResult(
        respawn_guarded=[("t_030d63ce", "active_pr")],
        skipped_unassigned=["t_22222222"],
    )
    assert kbd.active_pr_only_held([with_unassigned]) == []

    empty = kbd.DispatchResult()
    assert kbd.active_pr_only_held([empty]) == []
