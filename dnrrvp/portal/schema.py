"""Create checkpoint tables and retain compatibility with earlier crawls."""

SCHEMA = """
CREATE TABLE IF NOT EXISTS portal_jobs(seq INTEGER PRIMARY KEY, id TEXT UNIQUE,
  section TEXT, params TEXT, status TEXT DEFAULT 'pending', next_page INTEGER DEFAULT 1,
  expected_records INTEGER, expected_pages INTEGER, error TEXT, attempts INTEGER DEFAULT 0,
  priority INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS portal_pages(job TEXT,page INTEGER,raw_path TEXT,sha256 TEXT,
  records INTEGER,total INTEGER,count INTEGER,fetched_at TEXT,PRIMARY KEY(job,page));
CREATE TABLE IF NOT EXISTS portal_items(job TEXT,page INTEGER,ordinal INTEGER,payload TEXT,
  PRIMARY KEY(job,page,ordinal));
CREATE TABLE IF NOT EXISTS portal_details(url TEXT PRIMARY KEY,status TEXT,raw_path TEXT,
  sha256 TEXT,data TEXT,error TEXT);
CREATE TABLE IF NOT EXISTS portal_attempts(id INTEGER PRIMARY KEY,job TEXT,page INTEGER,
  error TEXT,raw_path TEXT,sha256 TEXT,fetched_at TEXT);
CREATE TABLE IF NOT EXISTS portal_empty_checks(job TEXT PRIMARY KEY,proof TEXT);
CREATE TABLE IF NOT EXISTS portal_nested(url TEXT PRIMARY KEY,parent_url TEXT,root TEXT,
  method TEXT,status TEXT DEFAULT 'pending',next_page INTEGER DEFAULT 1,error TEXT);
CREATE TABLE IF NOT EXISTS portal_nested_discovered(parent_url TEXT PRIMARY KEY);
CREATE TABLE IF NOT EXISTS portal_nested_pages(url TEXT,page INTEGER,raw_path TEXT,
  sha256 TEXT,data TEXT,count INTEGER,PRIMARY KEY(url,page));
CREATE TABLE IF NOT EXISTS portal_plan_cache(key TEXT PRIMARY KEY,job_count INTEGER,summary TEXT);
"""


def initialize_schema(db):
    db.executescript(SCHEMA)
    if "priority" not in {row["name"] for row in db.execute("PRAGMA table_info(portal_jobs)")}:
        db.execute("ALTER TABLE portal_jobs ADD COLUMN priority INTEGER DEFAULT 0")
    db.execute("CREATE INDEX IF NOT EXISTS portal_ready ON portal_jobs(status,priority DESC,seq)")
    with db:
        for row in list(
            db.execute(
                "SELECT * FROM portal_nested WHERE instr(url,'<d=')>0 AND status!='superseded'"
            )
        ):
            fixed = row["url"].replace("<d=", "&ltd=")
            db.execute(
                "INSERT OR IGNORE INTO portal_nested(url,parent_url,root,method) VALUES(?,?,?,?)",
                (fixed, row["parent_url"], row["root"], row["method"]),
            )
            db.execute("UPDATE portal_nested SET status='superseded' WHERE url=?", (row["url"],))
