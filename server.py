#!/usr/bin/env python3
"""
Hermes Session Manager — browse, trim, and save Hermes session chats.
Serves a web UI at http://localhost:3015
"""

import json
import os
import sqlite3
import re
import time
import hashlib
from pathlib import Path
from http.server import HTTPServer, BaseHTTPRequestHandler
from urllib.parse import urlparse, parse_qs

SESSION_DIR = Path(os.path.expanduser("~/.hermes/sessions"))
DB_PATH = SESSION_DIR.parent / "state.db"
PORT = 3015
THIS_DIR = Path(__file__).parent.resolve()

def _get_db():
    """Connect to state.db (read-only, WAL mode safe). Returns None if unavailable."""
    if not DB_PATH.exists():
        return None
    conn = sqlite3.connect(str(DB_PATH))
    conn.row_factory = sqlite3.Row
    return conn

def _generate_session_id():
    """Generate timestamp + random hex suffix like hermes does."""
    ts = time.strftime("%Y%m%d_%H%M%S")
    h = hashlib.md5(f"{ts}{os.urandom(4).hex()}".encode()).hexdigest()[:6]
    return f"session_{ts}_{h}"

class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        pass  # quiet

    def _send_json(self, data, code=200):
        body = json.dumps(data).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()
        self.wfile.write(body)

    def _send_static(self, path, ct="text/html"):
        try:
            content = (THIS_DIR / path).read_bytes()
        except FileNotFoundError:
            self.send_response(404)
            self.end_headers()
            self.wfile.write(b"Not found")
            return
        self.send_response(200)
        self.send_header("Content-Type", ct)
        self.send_header("Content-Length", str(len(content)))
        self.end_headers()
        self.wfile.write(content)

    def do_GET(self):
        parsed = urlparse(self.path)
        route = parsed.path
        qs = parse_qs(parsed.query)

        if route == "/" or route == "/index.html":
            self._send_static("index.html")
        elif route == "/style.css":
            self._send_static("style.css", "text/css")
        elif route == "/app.js":
            self._send_static("app.js", "application/javascript")
        elif route == "/api/sessions":
            self._serve_sessions()
        elif route == "/api/session":
            self._serve_session(qs)
        elif route == "/api/session/meta":
            self._serve_session_meta(qs)
        elif route == "/api/search":
            self._serve_search(qs)
        else:
            self.send_response(404)
            self.end_headers()
            self.wfile.write(b"Not found")

    def do_POST(self):
        parsed = urlparse(self.path)
        route = parsed.path

        content_len = int(self.headers.get("Content-Length", 0))
        raw = self.rfile.read(content_len) if content_len else b"{}"
        body = json.loads(raw.decode("utf-8"))

        if route == "/api/save":
            self._serve_save(body)
        elif route == "/api/delete":
            self._serve_delete(body)
        else:
            self.send_response(404)
            self.end_headers()
            self.wfile.write(b"Not found")

    # ── Session list (merged DB + JSON) ──

    def _serve_sessions(self):
        """Return merged session list from state.db + JSON files.
        DB is the primary source. JSON files add metadata and fill in missing sessions.
        """
        seen = set()  # short session IDs
        sessions = []

        # === 1. Read from state.db (primary source) ===
        db = _get_db()
        if db:
            from datetime import datetime
            try:
                rows = db.execute("""
                    SELECT id, source, model, title, message_count, started_at, parent_session_id
                    FROM sessions
                    ORDER BY started_at DESC
                """).fetchall()
                for row in rows:
                    sid = row["id"]
                    seen.add(sid)
                    entry = {
                        "session_id": sid,
                        "source": "db",
                        "model": row["model"] or "?",
                        "message_count": row["message_count"] or 0,
                        "session_name": row["title"] or "",
                        "session_start": "",
                        "last_updated": "",
                        "file_size": 0,
                        "preview": "",
                        "db_only": False,
                    }
                    if row["started_at"]:
                        dt = datetime.fromtimestamp(row["started_at"])
                        entry["session_start"] = dt.isoformat()
                    sessions.append(entry)
            finally:
                db.close()

        # === 2. Read JSON files (enrich DB sessions + add JSON-only ones) ===
        json_files = sorted(
            SESSION_DIR.glob("session_*.json"),
            key=lambda p: p.stat().st_mtime,
            reverse=True,
        )
        for f in json_files:
            filename_stem = f.stem  # e.g. "session_20260519_234047_fd1a94"
            short_id = filename_stem[len("session_"):] if filename_stem.startswith("session_") else filename_stem
            try:
                data = json.loads(f.read_text())
                preview = ""
                messages = data.get("messages", [])
                for m in messages:
                    if m.get("role") == "user":
                        content = str(m.get("content", ""))
                        first_sentence = content.split(".")[0].strip()
                        preview = (first_sentence or content)[:120]
                        break
                if short_id in seen:
                    # Enrich existing DB entry
                    for s in sessions:
                        full_sid = s["session_id"]
                        if full_sid == short_id or (full_sid.startswith("session_") and full_sid[len("session_"):] == short_id) or ("session_" + full_sid) == short_id:
                            s["session_id"] = filename_stem  # canonical long ID
                            s["source"] = "both"
                            s["model"] = data.get("model", s["model"])
                            s["session_name"] = s["session_name"] or data.get("session_name", "")
                            s["preview"] = preview
                            s["file_size"] = f.stat().st_size
                            s["db_only"] = False
                            s["original_session_id"] = data.get("session_id", "") if data.get("session_id") != filename_stem else ""
                            js_start = data.get("session_start", "")
                            if js_start:
                                s["session_start"] = js_start
                            js_updated = data.get("last_updated", "")
                            if js_updated:
                                s["last_updated"] = js_updated
                            json_mc = data.get("message_count", len(messages))
                            if json_mc > s["message_count"]:
                                s["message_count"] = json_mc
                            break
                else:
                    # JSON-only session (no DB row)
                    seen.add(short_id)
                    sessions.append({
                        "session_id": filename_stem,
                        "source": "json",
                        "original_session_id": data.get("session_id", "") if data.get("session_id") != filename_stem else "",
                        "session_name": data.get("session_name", ""),
                        "model": data.get("model", "?"),
                        "platform": data.get("platform", "?"),
                        "session_start": data.get("session_start", ""),
                        "last_updated": data.get("last_updated", ""),
                        "message_count": data.get("message_count", len(messages)),
                        "file_size": f.stat().st_size,
                        "preview": preview,
                        "db_only": False,
                    })
            except Exception:
                if short_id not in seen:
                    seen.add(short_id)
                    sessions.append({
                        "session_id": filename_stem,
                        "source": "json",
                        "model": "?",
                        "message_count": 0,
                        "file_size": f.stat().st_size,
                        "preview": "",
                        "error": True,
                        "db_only": False,
                    })

        # === 3. Mark DB-only sessions (no JSON file) ===
        for s in sessions:
            if s.get("source") == "db":
                s["db_only"] = True
                s["session_id"] = "session_" + s["session_id"]

        # === 4. Sort: DB sessions sorted by started_at desc already,
        #         JSON-only by file mtime (glob sort above).
        #         Since sessions list is built DB-first then JSON, and DB
        #         entries are already DESC, we just need to append JSON-only.
        #         But JSON enrichments may have changed order — re-sort by
        #         a composite key: session_start if available, else "0"
        def _sort_key(s):
            st = s.get("session_start", "")
            return st if st else "0"
        sessions.sort(key=_sort_key, reverse=True)

        self._send_json(sessions)

    def _serve_search(self, qs):
        """Search messages via FTS5 and return matching session IDs."""
        query = qs.get("q", [""])[0].strip()
        if not query or len(query) < 2:
            self._send_json({"sessions": []})
            return

        db = _get_db()
        if not db:
            self._send_json({"sessions": []})
            return

        try:
            # Sanitize for FTS5: strip special chars, wrap phrases
            sanitized = query.replace(".", " ").replace("/", " ").replace("-", " ")
            sanitized = re.sub(r"\s+", " ", sanitized).strip()
            terms = sanitized.split()
            if not terms:
                db.close()
                self._send_json({"sessions": []})
                return
            fts_query = " AND ".join(terms)

            rows = db.execute("""
                SELECT DISTINCT m.session_id, COUNT(*) as match_count
                FROM messages_fts fts
                JOIN messages m ON m.id = fts.rowid
                WHERE messages_fts MATCH ?
                GROUP BY m.session_id
                ORDER BY match_count DESC
                LIMIT 50
            """, (fts_query,)).fetchall()
            db.close()

            results = [{"session_id": row["session_id"], "matches": row["match_count"]} for row in rows]
            self._send_json({"sessions": results})

        except Exception as e:
            try:
                db.close()
            except Exception:
                pass
            self._send_json({"sessions": [], "error": str(e)})

    def _serve_session(self, qs):
        sid = qs.get("id", [None])[0]
        if not sid:
            self._send_json({"error": "missing id"}, 400)
            return

        # Normalize: strip "session_" prefix for DB lookup
        short_id = sid[len("session_"):] if sid.startswith("session_") else sid
        fpath = SESSION_DIR / f"{sid}.json"

        # Fuzzy match on JSON files
        if not fpath.exists():
            for f in SESSION_DIR.glob(f"*{sid}*.json"):
                fpath = f
                break

        # Load JSON metadata if available (for model, platform, etc.)
        json_data = None
        if fpath.exists():
            try:
                json_data = json.loads(fpath.read_text())
            except Exception:
                pass

        # Always try DB first for messages — it's the live/canonical source.
        # Resumed sessions get new messages in the DB but the JSON file stays stale.
        db = _get_db()
        if db:
            try:
                row = db.execute(
                    "SELECT id, source, model, title, message_count, started_at FROM sessions WHERE id = ?",
                    (short_id,)
                ).fetchone()
                if not row:
                    # Fuzzy DB match
                    row = db.execute(
                        "SELECT id, source, model, title, message_count, started_at FROM sessions WHERE id LIKE ?",
                        (f"%{short_id}%",)
                    ).fetchone()
                if row:
                    # Read messages from DB (canonical live source)
                    db_messages = db.execute(
                        "SELECT role, content, timestamp FROM messages WHERE session_id = ? ORDER BY timestamp ASC",
                        (row["id"],)
                    ).fetchall()
                    messages = []
                    for m in db_messages:
                        content = m["content"] or ""
                        try:
                            content = json.loads(content)
                        except (json.JSONDecodeError, TypeError):
                            pass
                        messages.append({
                            "role": m["role"],
                            "content": content,
                        })
                    from datetime import datetime
                    started = ""
                    if row["started_at"]:
                        started = datetime.fromtimestamp(row["started_at"]).isoformat()
                    # Use JSON metadata where available, fall back to DB
                    result = {
                        "session_id": "session_" + row["id"],
                        "model": (json_data.get("model") if json_data else None) or row["model"] or "",
                        "platform": (json_data.get("platform") if json_data else None) or row["source"] or "cli",
                        "session_start": (json_data.get("session_start") if json_data else None) or started,
                        "last_updated": (json_data.get("last_updated") if json_data else None) or started,
                        "messages": messages,
                        "db_only": json_data is None,
                    }
                    db.close()
                    self._send_json(result)
                    return
            except Exception as e:
                pass
            finally:
                try:
                    db.close()
                except Exception:
                    pass

        # No DB row — fall back to JSON-only
        if json_data:
            messages = json_data.get("messages", [])
            result = {
                "session_id": json_data.get("session_id", sid),
                "model": json_data.get("model", ""),
                "platform": json_data.get("platform", ""),
                "session_start": json_data.get("session_start", ""),
                "last_updated": json_data.get("last_updated", ""),
                "messages": messages,
            }
            self._send_json(result)
            return

        self._send_json({"error": f"session not found: {sid}"}, 404)

    def _serve_session_meta(self, qs):
        """Lighter endpoint — just metadata, no messages (for initial list load)."""
        sid = qs.get("id", [None])[0]
        if not sid:
            self._send_json({"error": "missing id"}, 400)
            return
        fpath = SESSION_DIR / f"{sid}.json"
        if not fpath.exists():
            self._send_json({"error": "not found"}, 404)
            return
        try:
            data = json.loads(fpath.read_text())
            self._send_json({
                "session_id": data.get("session_id", sid),
                "model": data.get("model", ""),
                "session_start": data.get("session_start", ""),
                "message_count": data.get("message_count", len(data.get("messages", []))),
            })
        except Exception as e:
            self._send_json({"error": str(e)}, 500)

    def _serve_delete(self, body):
        """Delete a session — JSON file + DB record."""
        sid = body.get("session_id", "").strip()
        if not sid:
            self._send_json({"error": "missing session_id"}, 400)
            return

        short_id = sid[len("session_"):] if sid.startswith("session_") else sid

        # Delete JSON file
        fpath = SESSION_DIR / f"{sid}.json"
        if not fpath.exists():
            # Try short form
            fpath = SESSION_DIR / f"session_{short_id}.json"
        deleted_file = False
        if fpath.exists():
            fpath.unlink()
            deleted_file = True

        # Delete from state.db
        deleted_db = False
        db = _get_db()
        if db:
            try:
                db.execute("DELETE FROM sessions WHERE id = ?", (short_id,))
                db.execute("DELETE FROM messages WHERE session_id = ?", (short_id,))
                db.commit()
                db.close()
                deleted_db = True
            except Exception as e:
                try:
                    db.close()
                except Exception:
                    pass
                print(f"DB delete warning: {e}", flush=True)

        self._send_json({
            "success": True,
            "deleted_file": deleted_file,
            "deleted_db": deleted_db,
        })

    def _serve_save(self, body):
        """Save trimmed messages as a new session."""
        session_name = body.get("name", "").strip()
        messages = body.get("messages", [])
        source_sid = body.get("source_session_id", "")

        if not messages:
            self._send_json({"error": "no messages to save"}, 400)
            return

        new_id = _generate_session_id()
        now_iso = time.strftime("%Y-%m-%dT%H:%M:%S.%f")
        now_epoch = time.time()

        # Short ID for DB (strip "session_" prefix)
        short_id = new_id[len("session_"):] if new_id.startswith("session_") else new_id

        # Load source session for metadata if available
        model = "unknown"
        platform = "cli"
        system_prompt = ""
        tools = []
        parent_short_id = None
        if source_sid:
            src = SESSION_DIR / f"{source_sid}.json"
            if src.exists():
                try:
                    src_data = json.loads(src.read_text())
                    model = src_data.get("model", model)
                    platform = src_data.get("platform", platform)
                    system_prompt = src_data.get("system_prompt", "")
                    tools = src_data.get("tools", [])
                    # Extract parent short ID
                    parent_sid = src_data.get("session_id", source_sid)
                    parent_short_id = parent_sid[len("session_"):] if parent_sid.startswith("session_") else parent_sid
                except Exception:
                    pass

        # Generate title: session_name > first user message > fallback
        title = session_name or ""
        if not title:
            for m in messages:
                if m.get("role") == "user":
                    content = str(m.get("content", ""))
                    first_sentence = content.split(".")[0].strip()[:80]
                    title = first_sentence or content[:80]
                    break
        if not title:
            title = "Trimmed session"

        # Write JSON file
        session_data = {
            "session_id": new_id,
            "model": model,
            "base_url": "",
            "platform": platform,
            "session_start": now_iso,
            "last_updated": now_iso,
            "system_prompt": system_prompt,
            "tools": tools,
            "message_count": len(messages),
            "messages": messages,
        }
        if session_name:
            session_data["session_name"] = session_name

        out_path = SESSION_DIR / f"{new_id}.json"
        out_path.write_text(json.dumps(session_data, indent=2, ensure_ascii=False))

        # Register in Hermes state DB so 'hermes sessions list' finds it
        # AND insert all messages so 'hermes --resume' can load the conversation
        db = _get_db()
        if db:
            try:
                # NOTE: Do NOT set parent_session_id — Hermes filters out
                # sessions with a parent that isn't a "branch" (end_reason='branched').
                # Trimmed copies are standalone sessions.
                db.execute("""
                    INSERT INTO sessions (id, source, model, system_prompt,
                                          started_at, message_count, title)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                """, (short_id, platform, model, system_prompt,
                      now_epoch, len(messages), title))

                # Insert all messages into messages table so Hermes can resume the session
                base_ts = now_epoch
                for i, m in enumerate(messages):
                    role = m.get("role", "user")
                    content = m.get("content", "") or ""
                    if isinstance(content, list):
                        # Some messages have content as a list of parts
                        content = json.dumps(content)
                    ts = base_ts + (i * 0.001)  # micro-increment for ordering
                    db.execute("""
                        INSERT INTO messages (session_id, role, content, timestamp)
                        VALUES (?, ?, ?, ?)
                    """, (short_id, role, str(content), ts))

                db.commit()
                db.close()
            except Exception as e:
                try:
                    db.close()
                except Exception:
                    pass
                print(f"DB insert warning: {e}", flush=True)
        else:
            print("DB insert skipped: state.db not found", flush=True)

        self._send_json({
            "success": True,
            "session_id": new_id,
            "path": str(out_path),
        })

def main():
    server = HTTPServer(("0.0.0.0", PORT), Handler)
    print(f"Hermes Session Manager → http://localhost:{PORT}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nShutting down.")
        server.shutdown()

if __name__ == "__main__":
    main()
