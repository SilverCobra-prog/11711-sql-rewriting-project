CREATE INDEX ix_artist_alias ON artist_alias(artist);

CREATE INDEX ix_artist_area ON artist (area);

CREATE INDEX ix_artist_credit_id ON artist_credit (id);

CREATE INDEX ix_artist_credit_name ON artist_credit_name (artist_credit);

CREATE INDEX ix_artist_name ON artist (name);

CREATE INDEX ix_medium_format_id on medium_format (id);

CREATE INDEX ix_medium_release ON medium (release);

CREATE INDEX ix_release_artist_credit ON release (artist_credit);

CREATE INDEX ix_release_id ON release (id);

CREATE INDEX ix_release_info_release ON release_info (release);

CREATE INDEX ix_work_name ON work (name);

CREATE INDEX ix_work_type ON work (type);

CREATE INDEX ix_work_type_name ON work_type (name);

CREATE TABLE [area] (
   [id] INTEGER,
   [name] TEXT,
   [comment] TEXT
);

CREATE TABLE [artist] (
   [id] INTEGER,
   [name] TEXT,
   [begin_date_year] INTEGER,
   [begin_date_month] INTEGER,
   [begin_date_day] INTEGER,
   [end_date_year] INTEGER,
   [end_date_month] INTEGER,
   [end_date_day] INTEGER,
   [type] INTEGER,
   [area] INTEGER,
   [gender] INTEGER,
   [comment] TEXT
);

CREATE TABLE [artist_alias] (
   [id] INTEGER,
   [artist] INTEGER,
   [name] TEXT
);

CREATE TABLE [artist_credit] (
   [id] INTEGER,
   [name] TEXT,
   [artist_count] INTEGER
);

CREATE TABLE [artist_credit_name] (
   [artist_credit] INTEGER,
   [position] INTEGER,
   [artist] INTEGER,
   [name] TEXT
);

CREATE TABLE [artist_type] (
   [id] INTEGER,
   [name] TEXT
);

CREATE TABLE [gender] (
   [id] INTEGER,
   [name] TEXT,
   [description] TEXT
);

CREATE TABLE [language] (
   [id] INTEGER,
   [name] TEXT
);

CREATE TABLE [medium] (
   [id] INTEGER,
   [release] INTEGER,
   [position] INTEGER,
   [format] INTEGER,
   [name] TEXT
);

CREATE TABLE [medium_format] (
   [id] INTEGER,
   [name] TEXT,
   [description] TEXT
);

CREATE TABLE [release] (
   [id] INTEGER,
   [name] TEXT,
   [artist_credit] INTEGER,
   [status] INTEGER,
   [language] INTEGER,
   [comment] TEXT
);

CREATE TABLE [release_info] (
   [release] INTEGER,
   [area] INTEGER,
   [date_year] INTEGER,
   [date_month] INTEGER,
   [date_day] INTEGER
);

CREATE TABLE [release_status] (
   [id] INTEGER,
   [name] TEXT,
   [description] TEXT
);

CREATE TABLE [work] (
   [id] INTEGER,
   [name] TEXT,
   [type] INTEGER,
   [comment] TEXT
);

CREATE TABLE [work_type] (
   [id] INTEGER,
   [name] TEXT,
   [description] TEXT
);
