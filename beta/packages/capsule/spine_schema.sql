CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE producers (producer_id TEXT PRIMARY KEY, last_seq INTEGER NOT NULL DEFAULT 0, last_seen_at TEXT);
CREATE TABLE tasks (task_id TEXT PRIMARY KEY, title TEXT, brief_ref TEXT, brief_sha256 TEXT, owner_surface TEXT, parent_task_id TEXT, program TEXT, state TEXT NOT NULL, deadline_at TEXT, heartbeat_due_s INTEGER, last_beat_at TEXT, context_pack_id TEXT, budget_class TEXT, registration_class TEXT NOT NULL DEFAULT 'native', created_at TEXT NOT NULL, closed_at TEXT, privacy TEXT NOT NULL DEFAULT 'house');
CREATE TABLE attempts (attempt_id TEXT PRIMARY KEY, task_id TEXT NOT NULL, n INTEGER NOT NULL, executor TEXT, started_at TEXT, ended_at TEXT, exit_kind TEXT, receipt_ref TEXT, receipt_sha256 TEXT);
CREATE TABLE results (result_id TEXT PRIMARY KEY, task_id TEXT NOT NULL, attempt_id TEXT, status TEXT NOT NULL, summary TEXT, proof_line TEXT, recorded_at TEXT NOT NULL);
CREATE TABLE result_evidence (result_id TEXT NOT NULL, level TEXT NOT NULL, ref TEXT NOT NULL, sha256 TEXT, PRIMARY KEY (result_id, level, ref));
CREATE TABLE events (seq INTEGER PRIMARY KEY AUTOINCREMENT, at TEXT NOT NULL, task_id TEXT, kind TEXT NOT NULL, actor TEXT, payload_json TEXT);
CREATE TABLE envelopes (producer_id TEXT NOT NULL, envelope_id TEXT NOT NULL, producer_seq INTEGER, kind TEXT, task_id TEXT, received_at TEXT NOT NULL, disposition TEXT NOT NULL, reason TEXT, ack_json TEXT, PRIMARY KEY (producer_id, envelope_id));
INSERT INTO meta VALUES ('schema', 'spine-slice0-v1');
