from contextlib import contextmanager
from pathlib import Path
import sqlite3
from typing import Iterator

from app.config import settings


SCHEMA_SQL = """
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS notes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    image_filename TEXT NOT NULL,
    source_tag TEXT NOT NULL DEFAULT '未分類',
    custom_hint TEXT NOT NULL DEFAULT '',
    extractor_mode TEXT NOT NULL DEFAULT 'demo',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS cards (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    term TEXT NOT NULL,
    normalized_term TEXT NOT NULL,
    pos TEXT NOT NULL DEFAULT '',
    phonetic TEXT NOT NULL DEFAULT '',
    meaning_zh TEXT NOT NULL,
    handwritten_note TEXT NOT NULL DEFAULT '',
    context_sentence TEXT NOT NULL DEFAULT '',
    cloze_sentence TEXT NOT NULL DEFAULT '',
    synonyms TEXT NOT NULL DEFAULT '',
    ceec_level TEXT NOT NULL DEFAULT '',
    study_strategy TEXT NOT NULL DEFAULT '',
    secondary_meaning TEXT NOT NULL DEFAULT '',
    word_family TEXT NOT NULL DEFAULT '',
    confusable_words TEXT NOT NULL DEFAULT '',
    collocations TEXT NOT NULL DEFAULT '',
    is_essay_vocab INTEGER NOT NULL DEFAULT 0,
    essay_template TEXT NOT NULL DEFAULT '',
    error_reason TEXT NOT NULL DEFAULT '',
    source_tags TEXT NOT NULL DEFAULT '',
    encounter_count INTEGER NOT NULL DEFAULT 1,
    repetitions INTEGER NOT NULL DEFAULT 0,
    interval_days REAL NOT NULL DEFAULT 0,
    ease_factor REAL NOT NULL DEFAULT 2.5,
    lapses INTEGER NOT NULL DEFAULT 0,
    due_at TEXT NOT NULL,
    last_reviewed_at TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS note_card_links (
    note_id INTEGER NOT NULL,
    card_id INTEGER NOT NULL,
    created_at TEXT NOT NULL,
    PRIMARY KEY (note_id, card_id),
    FOREIGN KEY (note_id) REFERENCES notes(id) ON DELETE CASCADE,
    FOREIGN KEY (card_id) REFERENCES cards(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    google_sub TEXT UNIQUE NOT NULL,
    email TEXT NOT NULL,
    name TEXT NOT NULL DEFAULT '',
    picture TEXT NOT NULL DEFAULT '',
    gemini_api_key TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS review_logs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    card_id INTEGER NOT NULL,
    rating INTEGER NOT NULL,
    reviewed_at TEXT NOT NULL,
    interval_before REAL NOT NULL,
    interval_after REAL NOT NULL,
    FOREIGN KEY (card_id) REFERENCES cards(id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_cards_due_at ON cards(due_at);
CREATE INDEX IF NOT EXISTS idx_cards_normalized ON cards(normalized_term);
"""

CARD_MIGRATIONS: list[tuple[str, str]] = [
    ("ceec_level", "TEXT NOT NULL DEFAULT ''"),
    ("study_strategy", "TEXT NOT NULL DEFAULT ''"),
    ("secondary_meaning", "TEXT NOT NULL DEFAULT ''"),
    ("word_family", "TEXT NOT NULL DEFAULT ''"),
    ("confusable_words", "TEXT NOT NULL DEFAULT ''"),
    ("collocations", "TEXT NOT NULL DEFAULT ''"),
    ("is_essay_vocab", "INTEGER NOT NULL DEFAULT 0"),
    ("essay_template", "TEXT NOT NULL DEFAULT ''"),
    ("error_reason", "TEXT NOT NULL DEFAULT ''"),
    ("user_id", "INTEGER"),
]


def init_db(db_path: Path | None = None) -> None:
    target = db_path or settings.db_path
    target.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(str(target)) as conn:
        conn.executescript(SCHEMA_SQL)
        existing_cols = {
            row[1] for row in conn.execute("PRAGMA table_info(cards)").fetchall()
        }
        for col_name, col_def in CARD_MIGRATIONS:
            if col_name not in existing_cols:
                conn.execute(f"ALTER TABLE cards ADD COLUMN {col_name} {col_def}")
        note_cols = {
            row[1] for row in conn.execute("PRAGMA table_info(notes)").fetchall()
        }
        if "user_id" not in note_cols:
            conn.execute("ALTER TABLE notes ADD COLUMN user_id INTEGER")

        table_sql_row = conn.execute(
            "SELECT sql FROM sqlite_master WHERE type='table' AND name='cards'"
        ).fetchone()
        if table_sql_row and "normalized_term TEXT NOT NULL UNIQUE" in (table_sql_row[0] or ""):
            conn.execute("PRAGMA foreign_keys = OFF")
            cols = [row[1] for row in conn.execute("PRAGMA table_info(cards)").fetchall()]
            cols_csv = ", ".join(cols)
            new_ddl = table_sql_row[0].replace(
                "normalized_term TEXT NOT NULL UNIQUE",
                "normalized_term TEXT NOT NULL",
            )
            new_ddl = new_ddl.replace("CREATE TABLE cards", "CREATE TABLE cards_migrated", 1)
            new_ddl = new_ddl.replace('CREATE TABLE "cards"', 'CREATE TABLE "cards_migrated"', 1)
            conn.execute(new_ddl)
            conn.execute(f"INSERT INTO cards_migrated ({cols_csv}) SELECT {cols_csv} FROM cards")
            conn.execute("DROP TABLE cards")
            conn.execute("ALTER TABLE cards_migrated RENAME TO cards")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_cards_due_at ON cards(due_at)")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_cards_normalized ON cards(normalized_term)")
            conn.execute("PRAGMA foreign_keys = ON")

        conn.execute(
            "CREATE UNIQUE INDEX IF NOT EXISTS idx_cards_user_normalized ON cards(COALESCE(user_id, 0), normalized_term)"
        )
        conn.commit()


@contextmanager
def get_db(db_path: Path | None = None) -> Iterator[sqlite3.Connection]:
    target = db_path or settings.db_path
    conn = sqlite3.connect(str(target), check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
