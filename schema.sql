PRAGMA foreign_keys = ON;
CREATE TABLE IF NOT EXISTS boards (
  id TEXT PRIMARY KEY, name TEXT NOT NULL, country TEXT NOT NULL DEFAULT 'India'
);
CREATE TABLE IF NOT EXISTS classes (
  board_id TEXT NOT NULL REFERENCES boards(id), class_number INTEGER NOT NULL CHECK(class_number BETWEEN 1 AND 12),
  state TEXT NOT NULL DEFAULT 'not_started' CHECK(state IN ('not_started','in_progress','complete')),
  curriculum_status TEXT NOT NULL DEFAULT 'incomplete' CHECK(curriculum_status IN ('incomplete','verified')),
  curriculum_evidence TEXT NOT NULL DEFAULT '',
  curriculum_subjects_complete INTEGER NOT NULL DEFAULT 0 CHECK(curriculum_subjects_complete IN (0,1)),
  PRIMARY KEY(board_id, class_number)
);
CREATE TABLE IF NOT EXISTS production_runs (
  board_id TEXT PRIMARY KEY REFERENCES boards(id), active_class INTEGER NOT NULL DEFAULT 12 CHECK(active_class BETWEEN 1 AND 12),
  state TEXT NOT NULL DEFAULT 'active' CHECK(state IN ('active','complete'))
);
CREATE TABLE IF NOT EXISTS subjects (
  id INTEGER PRIMARY KEY, board_id TEXT NOT NULL, class_number INTEGER NOT NULL, name TEXT NOT NULL,
  required INTEGER NOT NULL DEFAULT 1 CHECK(required IN (0,1)),
  FOREIGN KEY(board_id,class_number) REFERENCES classes(board_id,class_number), UNIQUE(board_id,class_number,name)
);
CREATE TABLE IF NOT EXISTS chapters (
  id INTEGER PRIMARY KEY, subject_id INTEGER NOT NULL REFERENCES subjects(id) ON DELETE CASCADE,
  chapter_number INTEGER NOT NULL, title TEXT NOT NULL, source_note TEXT NOT NULL DEFAULT 'Development sample; verify against current official syllabus',
  required INTEGER NOT NULL DEFAULT 1 CHECK(required IN (0,1)), UNIQUE(subject_id,chapter_number)
);
CREATE TABLE IF NOT EXISTS episodes (
  id INTEGER PRIMARY KEY, chapter_id INTEGER NOT NULL UNIQUE REFERENCES chapters(id), title TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'queued' CHECK(status IN ('queued','producing','quality_review','verified','blocked')),
  created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS episode_scripts (
  episode_id INTEGER PRIMARY KEY REFERENCES episodes(id) ON DELETE CASCADE,
  content TEXT NOT NULL, version INTEGER NOT NULL DEFAULT 1, generated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
  generated_by TEXT NOT NULL DEFAULT 'local-template'
);
CREATE TABLE IF NOT EXISTS app_settings (
  key TEXT PRIMARY KEY, value TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS episode_assets (
  id INTEGER PRIMARY KEY, episode_id INTEGER NOT NULL REFERENCES episodes(id) ON DELETE CASCADE,
  kind TEXT NOT NULL, relative_path TEXT NOT NULL, size_bytes INTEGER NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, UNIQUE(episode_id,kind,relative_path)
);
CREATE TABLE IF NOT EXISTS stages (
  episode_id INTEGER NOT NULL REFERENCES episodes(id) ON DELETE CASCADE,
  stage TEXT NOT NULL CHECK(stage IN ('script','visuals','narration','animation','render')),
  status TEXT NOT NULL DEFAULT 'pending' CHECK(status IN ('pending','ready','running','complete','failed')),
  notes TEXT NOT NULL DEFAULT '', updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY(episode_id,stage)
);
CREATE TABLE IF NOT EXISTS quality_checks (
  id INTEGER PRIMARY KEY, episode_id INTEGER NOT NULL REFERENCES episodes(id) ON DELETE CASCADE,
  check_type TEXT NOT NULL CHECK(check_type IN ('syllabus','scientific')),
  status TEXT NOT NULL DEFAULT 'pending' CHECK(status IN ('pending','passed','failed')),
  evidence TEXT NOT NULL DEFAULT '', reviewed_at TEXT,
  UNIQUE(episode_id,check_type)
);
CREATE TABLE IF NOT EXISTS manual_publications (
  episode_id INTEGER PRIMARY KEY REFERENCES episodes(id) ON DELETE CASCADE,
  video_url TEXT NOT NULL DEFAULT '', marked_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
