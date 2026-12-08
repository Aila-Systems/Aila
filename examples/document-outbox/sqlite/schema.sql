PRAGMA foreign_keys = ON;
CREATE TABLE documents (
    id INTEGER PRIMARY KEY,
    warehouse INTEGER NOT NULL,
    units INTEGER NOT NULL CHECK (units > 0),
    approver INTEGER NOT NULL,
    approved INTEGER NOT NULL DEFAULT 0 CHECK (approved IN (0, 1)),
    posted INTEGER NOT NULL DEFAULT 0 CHECK (posted IN (0, 1))
);
CREATE TABLE stock (
    id INTEGER PRIMARY KEY,
    units INTEGER NOT NULL CHECK (units >= 0)
);
CREATE TABLE outbox (
    operation INTEGER PRIMARY KEY,
    document INTEGER NOT NULL REFERENCES documents(id),
    warehouse INTEGER NOT NULL,
    units INTEGER NOT NULL CHECK (units > 0),
    recipient INTEGER NOT NULL,
    attempts INTEGER NOT NULL DEFAULT 0,
    lease_until INTEGER NOT NULL DEFAULT 0,
    delivered INTEGER NOT NULL DEFAULT 0 CHECK (delivered IN (0, 1))
);
