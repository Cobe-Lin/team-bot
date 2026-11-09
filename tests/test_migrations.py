"""Migrations must keep data in tables that reference rebuilt tables."""

import sqlite3

from team_bot.migrate import upgrade

T = "2026-11-08 00:00:00"


def test_batch_rebuild_of_bots_keeps_chat_links(tmp_path):
    db = tmp_path / "m.db"
    url = f"sqlite:///{db}"
    upgrade(url, "0015")
    with sqlite3.connect(db) as c:
        c.execute(
            "insert into users (id, email, display_name, password_hash, is_admin, token_version,"
            " created_at) values (1, 'a@x.com', 'a', 'x', 1, 0, ?)",
            (T,),
        )
        c.execute(
            "insert into bots (id, owner_id, name, description, harness, visibility, allow_reference,"
            " danger_config, avatar_version, created_at, updated_at)"
            " values (7, 1, 'b', '', 'claude', 'private', 0, '{}', 0, ?, ?)",
            (T, T),
        )
        c.execute(
            "insert into chats (id, kind, title, created_at, updated_at) values (1, 'dm', '', ?, ?)",
            (T, T),
        )
        c.execute(
            "insert into chat_members (chat_id, bot_id, repo_ids, env_var_ids,"
            " last_seen_message_id, created_at) values (1, 7, '[]', '[]', 0, ?)",
            (T,),
        )
        c.execute(
            "insert into messages (chat_id, bot_id, kind, content, meta, status, created_at,"
            " updated_at) values (1, 7, 'text', 'hi', '{}', 'done', ?, ?)",
            (T, T),
        )
    upgrade(url)  # 0016 rebuilds the bots table in batch mode
    with sqlite3.connect(db) as c:
        assert c.execute("select bot_id from chat_members").fetchall() == [(7,)]
        assert c.execute("select bot_id from messages").fetchall() == [(7,)]
