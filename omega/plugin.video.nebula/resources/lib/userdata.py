# -*- coding: utf-8 -*-
"""
Estado local del usuario (independiente del catálogo, sobrevive a cada reimportación):
progreso de reproducción / vistos, «Mi lista» e historial de búsquedas.

Sin dependencias de Kodi para poder probarlo fuera de Kodi.
"""

import sqlite3
import time

WATCHED_RATIO = 0.90  # a partir del 90 % se da por visto
MIN_RESUME_SEC = 60  # por debajo de un minuto no se guarda punto de reanudación
TAIL_SEC = 180  # en los últimos 3 minutos (créditos) también se da por visto


def movie_key(title_id):
    return f"m:{int(title_id)}"


def episode_key(title_id, season, episode):
    return f"e:{int(title_id)}:{int(season)}:{int(episode)}"


class UserData:
    def __init__(self, db_path):
        self.db_path = db_path
        with self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS progress (
                    key TEXT PRIMARY KEY,
                    title_id INTEGER NOT NULL,
                    media_type TEXT NOT NULL,
                    season INTEGER,
                    episode INTEGER,
                    position REAL NOT NULL DEFAULT 0,
                    total REAL NOT NULL DEFAULT 0,
                    watched INTEGER NOT NULL DEFAULT 0,
                    play_count INTEGER NOT NULL DEFAULT 0,
                    link_id INTEGER,
                    updated_at INTEGER NOT NULL
                );
                CREATE INDEX IF NOT EXISTS progress_title ON progress (title_id, media_type);
                CREATE TABLE IF NOT EXISTS favorites (
                    title_id INTEGER NOT NULL,
                    media_type TEXT NOT NULL,
                    added_at INTEGER NOT NULL,
                    PRIMARY KEY (title_id, media_type)
                );
                CREATE TABLE IF NOT EXISTS searches (
                    query TEXT PRIMARY KEY,
                    used_at INTEGER NOT NULL
                );
                CREATE TABLE IF NOT EXISTS hidden_continue (
                    title_id INTEGER NOT NULL,
                    media_type TEXT NOT NULL,
                    hidden_at INTEGER NOT NULL,
                    PRIMARY KEY (title_id, media_type)
                );
                """
            )

    def _connect(self):
        conn = sqlite3.connect(self.db_path, timeout=15)
        conn.row_factory = sqlite3.Row
        return conn

    # ------------------------------------------------------------ progreso
    def get(self, key):
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM progress WHERE key = ?", (key,)).fetchone()
            return dict(row) if row else None

    def for_title(self, title_id, media_type):
        """{key: fila} de un título (película o todos los episodios de una serie)."""
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM progress WHERE title_id = ? AND media_type = ?",
                (int(title_id), media_type),
            ).fetchall()
            return {r["key"]: dict(r) for r in rows}

    def all_for(self, media_type):
        with self._connect() as conn:
            rows = conn.execute("SELECT * FROM progress WHERE media_type = ?", (media_type,)).fetchall()
            return {r["key"]: dict(r) for r in rows}

    def record(self, key, title_id, media_type, position, total, season=None, episode=None, link_id=None, ended=False):
        """Guarda el progreso. Devuelve True si el título ha quedado como visto."""
        position = max(0.0, float(position or 0))
        total = max(0.0, float(total or 0))
        watched = bool(ended)
        if total > 0 and (position / total >= WATCHED_RATIO or (total - position) <= min(TAIL_SEC, total * 0.15)):
            watched = True
        now = time.time()
        prev = self.get(key)
        play_count = int(prev["play_count"]) if prev else 0
        was_watched = bool(prev and prev["watched"])

        if watched:
            store_pos = 0.0
            if not was_watched or (prev and prev["position"] > 0):
                play_count += 1
        elif position < MIN_RESUME_SEC:
            # Visto unos segundos: no se crea punto de reanudación, pero se recuerda la actividad.
            # Si ya había uno (p. ej. no se pudo saltar porque el debrid aún cacheaba), se conserva.
            store_pos = float(prev["position"]) if prev and not was_watched else 0.0
        else:
            store_pos = position

        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO progress (key, title_id, media_type, season, episode, position, total, watched,
                                      play_count, link_id, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(key) DO UPDATE SET
                    position = excluded.position,
                    total = CASE WHEN excluded.total > 0 THEN excluded.total ELSE progress.total END,
                    watched = CASE WHEN excluded.watched = 1 THEN 1 ELSE progress.watched END,
                    play_count = excluded.play_count,
                    link_id = COALESCE(excluded.link_id, progress.link_id),
                    updated_at = excluded.updated_at
                """,
                (
                    key,
                    int(title_id),
                    media_type,
                    season,
                    episode,
                    store_pos,
                    total,
                    1 if watched else 0,
                    play_count,
                    link_id,
                    now,
                ),
            )
            conn.execute(
                "DELETE FROM hidden_continue WHERE title_id = ? AND media_type = ?",
                (int(title_id), media_type),
            )
        return watched

    def set_watched(self, entries, watched):
        """entries: [(key, title_id, media_type, season, episode)]."""
        now = time.time()
        with self._connect() as conn:
            for key, title_id, media_type, season, episode in entries:
                if watched:
                    conn.execute(
                        """
                        INSERT INTO progress (key, title_id, media_type, season, episode, position, total, watched,
                                              play_count, updated_at)
                        VALUES (?, ?, ?, ?, ?, 0, 0, 1, 1, ?)
                        ON CONFLICT(key) DO UPDATE SET position = 0, watched = 1,
                            play_count = MAX(progress.play_count, 1), updated_at = excluded.updated_at
                        """,
                        (key, int(title_id), media_type, season, episode, now),
                    )
                else:
                    conn.execute("DELETE FROM progress WHERE key = ?", (key,))

    def continue_watching(self, limit=40):
        """Últimas actividades por título (la más reciente de cada uno), sin las ocultadas."""
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT p.* FROM progress p
                JOIN (
                    SELECT title_id, media_type, MAX(updated_at) AS mx FROM progress GROUP BY title_id, media_type
                ) last ON last.title_id = p.title_id AND last.media_type = p.media_type AND last.mx = p.updated_at
                WHERE NOT EXISTS (
                    SELECT 1 FROM hidden_continue h
                    WHERE h.title_id = p.title_id AND h.media_type = p.media_type AND h.hidden_at >= p.updated_at
                )
                ORDER BY p.updated_at DESC
                """
            ).fetchall()
        seen = set()
        out = []
        for r in rows:
            k = (r["title_id"], r["media_type"])
            if k in seen:
                continue
            seen.add(k)
            out.append(dict(r))
            if len(out) >= limit:
                break
        return out

    def hide_from_continue(self, title_id, media_type):
        with self._connect() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO hidden_continue (title_id, media_type, hidden_at) VALUES (?, ?, ?)",
                (int(title_id), media_type, time.time()),
            )

    def clear_progress(self):
        with self._connect() as conn:
            conn.execute("DELETE FROM progress")
            conn.execute("DELETE FROM hidden_continue")

    # ------------------------------------------------------------ Mi lista
    def is_favorite(self, title_id, media_type):
        with self._connect() as conn:
            return (
                conn.execute(
                    "SELECT 1 FROM favorites WHERE title_id = ? AND media_type = ?",
                    (int(title_id), media_type),
                ).fetchone()
                is not None
            )

    def favorite_ids(self, media_type=None):
        with self._connect() as conn:
            if media_type:
                rows = conn.execute(
                    "SELECT title_id FROM favorites WHERE media_type = ? ORDER BY added_at DESC", (media_type,)
                ).fetchall()
            else:
                rows = conn.execute("SELECT title_id FROM favorites ORDER BY added_at DESC").fetchall()
            return [int(r["title_id"]) for r in rows]

    def favorites(self):
        with self._connect() as conn:
            return [dict(r) for r in conn.execute("SELECT * FROM favorites ORDER BY added_at DESC").fetchall()]

    def toggle_favorite(self, title_id, media_type):
        """Devuelve True si ha quedado en la lista."""
        with self._connect() as conn:
            if self.is_favorite(title_id, media_type):
                conn.execute(
                    "DELETE FROM favorites WHERE title_id = ? AND media_type = ?", (int(title_id), media_type)
                )
                return False
            conn.execute(
                "INSERT INTO favorites (title_id, media_type, added_at) VALUES (?, ?, ?)",
                (int(title_id), media_type, time.time()),
            )
            return True

    # ------------------------------------------------------------ búsquedas
    def add_search(self, query):
        q = (query or "").strip()
        if not q:
            return
        with self._connect() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO searches (query, used_at) VALUES (?, ?)", (q, time.time())
            )
            conn.execute(
                "DELETE FROM searches WHERE query NOT IN (SELECT query FROM searches ORDER BY used_at DESC LIMIT 30)"
            )

    def searches(self, limit=15):
        with self._connect() as conn:
            return [
                r["query"]
                for r in conn.execute(
                    "SELECT query FROM searches ORDER BY used_at DESC LIMIT ?", (int(limit),)
                ).fetchall()
            ]

    def remove_search(self, query):
        with self._connect() as conn:
            conn.execute("DELETE FROM searches WHERE query = ?", (query,))

    def clear_searches(self):
        with self._connect() as conn:
            conn.execute("DELETE FROM searches")
