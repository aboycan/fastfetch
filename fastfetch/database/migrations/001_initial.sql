CREATE TABLE downloads (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    url              TEXT    NOT NULL,
    normalized_url   TEXT    NOT NULL,
    final_url        TEXT,
    engine           TEXT    NOT NULL DEFAULT 'fastcore',
    filename         TEXT,
    user_filename    TEXT,
    dest_dir         TEXT    NOT NULL,
    final_path       TEXT,
    category         TEXT    NOT NULL DEFAULT 'Other Files',
    status           TEXT    NOT NULL,
    priority         INTEGER NOT NULL DEFAULT 0,
    queue_order      INTEGER NOT NULL DEFAULT 0,
    total_size       INTEGER,
    downloaded       INTEGER NOT NULL DEFAULT 0,
    connections      INTEGER NOT NULL DEFAULT 8,
    speed_limit      INTEGER NOT NULL DEFAULT 0,
    transfer_state   TEXT,
    headers          TEXT,
    expected_sha256  TEXT,
    sha256           TEXT,
    retry_count      INTEGER NOT NULL DEFAULT 0,
    auto_retries     INTEGER NOT NULL DEFAULT 0,
    last_error       TEXT,
    error_category   TEXT,
    media_options    TEXT,
    media_info       TEXT,
    extractor        TEXT,
    extractor_version TEXT,
    scheduled_start  REAL,
    scheduled_pause  REAL,
    created_at       REAL    NOT NULL,
    updated_at       REAL    NOT NULL,
    started_at       REAL,
    completed_at     REAL
);

CREATE INDEX idx_downloads_status ON downloads(status);
CREATE INDEX idx_downloads_normalized_url ON downloads(normalized_url);

CREATE TABLE download_events (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    download_id INTEGER NOT NULL REFERENCES downloads(id) ON DELETE CASCADE,
    ts          REAL    NOT NULL,
    level       TEXT    NOT NULL,
    message     TEXT    NOT NULL
);

CREATE INDEX idx_events_download ON download_events(download_id, id);
