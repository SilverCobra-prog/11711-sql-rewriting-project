# MusicBrainz: Spring 2026

The active benchmark uses your submission from `~/Dropbox/15445/placeholder`.
Files were copied without changing their contents.

- SQL: [queries/spring2026](queries/spring2026/), 13 files covering 10 questions.
- Database: `data/musicbrainz-cmudb2026.db`, 865,153,024 bytes, SQLite format.
- Provenance, checksum, and table list: [database.json](database.json).
- Schema and indexes: [schema.sql](schema.sql).
- Assignment: [Spring 2026](https://15445.courses.cs.cmu.edu/spring2026/homework1/).

Q2, Q3, and Q4 have both SQLite and DuckDB versions. Q1 uses SQLite and Q5 through
Q10 use DuckDB. The catalog preserves these dialect labels. Earlier third-party
solutions under `upstream/` are archived and excluded from the active benchmark.

From this directory:

```sh
sqlite3 data/musicbrainz-cmudb2026.db < queries/spring2026/q1_sample.sqlite.sql
duckdb data/musicbrainz-cmudb2026.db < queries/spring2026/q5_oldest_releases.duckdb.sql
```

DuckDB uses its SQLite extension when opening the course database. SQLite
`PRAGMA quick_check` passed and Q1 returned the six artist types. The remaining
queries have not been checked against expected homework outputs here.

The database is stored locally and ignored by Git. The matching public compressed
snapshot is linked in the assignment and in [data_sources.json](../data_sources.json).
