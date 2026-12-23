# PAI Capsule contract v1 (Track A)

A **capsule** is one person's PAI memory, kept apart from the PAI core code. It holds:
- the claim register (facts and decisions, with supersession over time);
- the spine (work items);
- the boot card;
- the cabinet registry;
- optional rooms.

A **bundle** is the portable, checksummed export of one capsule. Every PAI tool exchanges, imports, backs up and migrates a capsule through this bundle. Core code must never contain capsule data, and a bundle must never contain core code.

- Schema: `capsule.schema.v1.json`. It uses only a stdlib subset of JSON Schema 2020-12.
- Tool:
  - `pai capsule validate|export|import` (today: `python -m packages.onecore.cli capsule ...`);
  - or `python packages/capsule/capsule.py`.

## 1. Bundle layout
```
manifest.json               required: schema, version, rights, settings, files
claims/events.jsonl         required  claim-register event log, copied byte for byte (canonical)
records/claims.jsonl        required  claim view = fold(events), derived, checked
spine/spine.sql             required  sqlite text dump of the spine (canonical)
records/items.jsonl         required  spine item view, derived from spine.sql, checked
registry/registry.jsonl     required  cabinet registry (hash-chained MINT/LINK lines)
boot/l0_card.md             required  boot card source (L0 pack)
boot/agents.md              optional  seat roster card
rooms/rooms.jsonl           optional  memory rooms (keeper protocol), one room per line
```
- No other file may appear on disk. Every listed file carries `sha256`, `bytes` and `records` in `manifest.files`.
- Canonical files hold the truth. A derived file is a convenience for readers that do not run the fold. The validator recomputes every derived file and rejects the bundle if it differs.

## 2. Records
- **Claim event** (`claim_event`):
  - `ADMIT {at, writer, claim{id C-NNNN, type, entity, claim, status, source, privacy?, valid_from?}}`;
  - `INVALIDATE {at, id, by|null, note, reason?}`;
  - `LINK`/`UNLINK {at, cabinet_id, ...}`.
  - Extra fields are kept as they are. Any other event name makes the bundle invalid in v1.
- **Claim view** (`claim_view`): `ref, id, type, entity, text, valid_from, valid_to, superseded_by, state, level, source, is_decision`.
- **Decision**: a claim whose `type` is in `settings.decision_types` (default INTENT, DECISION).
- **Supersession**:
  - `INVALIDATE{id: old, by: new}` sets `old.state=superseded`, `old.superseded_by=claim-register:new` and `old.valid_to=<event at>`.
  - `by: null` with `reason: forget` sets `state=forgotten` and `text=null`. The text is dropped from the view; the event log keeps its own record. `pai forget C-… --purge --yes` also rewrites that record to `[purged]` and reports any file that still holds the text.
- **Who said it (optional fields on an admitted claim).** `trust` is one of `user, curated, tool, model, external`; `origin` holds `writer`, `from` (claims it was derived from) and `proposed_by` (who wrote it before the person approved it). A claim without `trust` reads as unknown: protected like the person's own, and worth no more than `model` as a source. Readers that do not know the fields may ignore them. An imported capsule keeps the tiers its owner gave: importing somebody else's capsule means trusting that person. Free recall and PAI Lite leave out current claims marked `model`, `external` or an unrecognised tier; recall reports how many matched (`unapproved`). `include_unapproved` or config `trust.recall_unapproved` shows them. Rules of the write gate: `packages/capsule/trust.py`.
- **Standing rules** are ordinary decision claims whose entity starts with `rule:`. The boot card shows up to 8 of them, newest first, until they are closed; other decisions leave the card after `decision_window_days`.
  - Any other `by: null` sets `state=invalidated`.
  - A claim is admitted once. An INVALIDATE or `by` that points at an unknown claim makes the bundle invalid.
  - `valid_to` is never earlier than `valid_from`.
- **Spine item** (`spine_item`): `ref vm-spine:<task_id>, task_id, title, state, owner, program, created_at, closed_at, level`.
- **Room** (`room`): `room_id, title, members[refs], level?`.
- **L0 card**: markdown. The engine builds the boot card from its `## CARD:*` sections.

## 3. Rights
- Every claim and item has a `level`: `house`, `private` or `secret-pointer`. A secret-pointer holds a pointer, never a secret value.
- The level follows `read_api`. A record with no `privacy` field takes the namespace default, `house`. A record whose `privacy` is present but is not one of the three levels (for example null, a typo or `public`) is `unknown`. Nobody can read an unknown record, and no export ever ships one.
- **Export is deny-by-default.** `export --share` picks the levels that leave the machine:
  - `house`: the default;
  - `all`: a full private backup;
  - a comma list of levels.

  A record at a level that is not shared is dropped, together with:
  - every event about it;
  - spine rows keyed by its task (events, envelopes, attempts, results and their evidence);
  - registry links naming it (the kept registry events are re-chained).

  A kept claim that was superseded by a dropped one stays closed, as `invalidated` with no pointer. When nothing is dropped, the event log is copied byte for byte.
- `manifest.rights.scopes` lists every level the bundle contains. A record whose level is outside the scopes makes the bundle invalid.
- `rights.default_level` is `house`. `rights.excluded` lists what was left out on purpose: the levels the export did not share (always including `unknown`).
- Only engine stores go into a bundle. Personal folders such as `memory/` and `person/` are never part of one.
- Reading is deny-by-default and happens in the core (cabinet `read_api`): a session sees only the levels in its `level:*` rights. Import and `init` write a session with `level:house` only unless the caller asks for more.
- `tests/test_isolation.py` checks all of this on two synthetic capsules with planted private, secret-pointer and unknown records. It scans every exported file, every imported file, the trace log and every context: 0 leaks.
- A bundle is never allowed to contain secret values, credentials, tokens or `.env` content.

## 4. Settings
`manifest.settings` carries the engine settings that change what the data means:
- `decision_types`, `conflict_types`;
- `telemetry_producers`: their spine items are evidence, not open work;
- `critical_stores`, `stale_thresholds_s`.

Import restores them into the new config. Without them, open work and staleness would change after a round trip.

## 5. Versions and migration
- `schema_version` is `MAJOR.MINOR.PATCH`. This contract is **1.0.0**.
- A **minor** version only adds optional fields or optional files. A 1.x reader accepts any 1.y, keeps unknown optional fields and warns.
- A **major** version may rename or remove fields. A reader refuses any other major version: "needs migration" for an older one, "needs newer tool" for a newer one.
- A migration is a pure function from bundle N to bundle N+1, registered in `capsule.MIGRATIONS[N]`. It writes a new bundle and never edits one in place. It appends `"N->N+1"` to `manifest.migrations` and has its own golden round-trip test.

## 6. Round-trip guarantee
`export → validate → import → export` gives the same bytes for every canonical and derived file. On the imported config, the engine builds the same context for every question: `tests/test_capsule.py` runs this golden replay on a synthetic world.

Synthetic worlds only go into fixtures. House data never does.

## 7. A new capsule
`pai init [DIR]` (`python -m packages.onecore.cli init`) creates an empty capsule. DIR defaults to `$PAI_HOME`, else `~/.pai`. The capsule has:
- empty claim log and registry;
- a spine with the schema only (`spine_schema.sql`);
- boot cards to fill in;
- `config.json` with relative paths and a house-only session.

The CLI finds its one config in this order: `--config`, then `$PAI_ONECORE_CONFIG`, then `$PAI_HOME/config.json` when that file exists.

## 8. Retention (proposal only)
`retention_plan.py DIR --keep 7` lists the snapshot times it would keep and proposes moving older snapshots into `_quarantine_<day>/` beside DIR. It never moves or deletes anything.
