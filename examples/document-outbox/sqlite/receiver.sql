CREATE TABLE received (
    operation INTEGER PRIMARY KEY,
    document INTEGER NOT NULL,
    warehouse INTEGER NOT NULL,
    units INTEGER NOT NULL,
    recipient INTEGER NOT NULL
);
CREATE TABLE attempts (
    operation INTEGER NOT NULL,
    attempt INTEGER NOT NULL
);
