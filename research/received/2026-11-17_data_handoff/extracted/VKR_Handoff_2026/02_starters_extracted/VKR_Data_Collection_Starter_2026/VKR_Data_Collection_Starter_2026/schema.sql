-- Proposed warehouse schema. No historical panels are populated by this file.
-- Store timestamps in ISO-8601 with timezone. Monetary fields use declared units.
PRAGMA foreign_keys=ON;
CREATE TABLE IF NOT EXISTS source_registry (
 source_id TEXT PRIMARY KEY, name TEXT NOT NULL, urls_json TEXT NOT NULL,
 coverage TEXT, access TEXT, license TEXT, limitations TEXT, verification TEXT);
CREATE TABLE IF NOT EXISTS issuers (
 issuer_id TEXT PRIMARY KEY, legal_name TEXT, country TEXT, evidence_source TEXT);
CREATE TABLE IF NOT EXISTS securities (
 security_id TEXT PRIMARY KEY, issuer_id TEXT REFERENCES issuers(issuer_id),
 share_class TEXT, instrument_type TEXT, currency TEXT, listed_at TEXT,
 delisted_at TEXT, identity_status TEXT NOT NULL DEFAULT 'unresolved');
CREATE TABLE IF NOT EXISTS security_aliases (
 alias_id INTEGER PRIMARY KEY, security_id TEXT REFERENCES securities(security_id),
 provider TEXT, alias_type TEXT, alias TEXT, valid_from TEXT, valid_to TEXT,
 available_at TEXT, evidence_source TEXT, evidence_status TEXT);
CREATE TABLE IF NOT EXISTS index_memberships (
 membership_id INTEGER PRIMARY KEY, index_id TEXT, security_id TEXT REFERENCES securities(security_id),
 announced_at TEXT, effective_from TEXT, effective_to TEXT, source_id TEXT, status TEXT);
CREATE TABLE IF NOT EXISTS fund_holdings (
 holding_id INTEGER PRIMARY KEY, fund_id TEXT, security_id TEXT REFERENCES securities(security_id),
 holdings_date TEXT, available_at TEXT, quantity REAL, market_value REAL, weight REAL,
 currency TEXT, source_id TEXT, source_row_id TEXT);
CREATE TABLE IF NOT EXISTS prices (
 price_id INTEGER PRIMARY KEY, security_id TEXT REFERENCES securities(security_id),
 timestamp TEXT, session TEXT, provider TEXT, version TEXT, currency TEXT,
 open_raw REAL, high_raw REAL, low_raw REAL, close_raw REAL, volume_raw REAL,
 price_basis TEXT, available_at TEXT, retrieved_at TEXT, source_row_id TEXT,
 UNIQUE(security_id,timestamp,session,provider,version));
CREATE TABLE IF NOT EXISTS corporate_actions (
 event_id TEXT PRIMARY KEY, security_id TEXT REFERENCES securities(security_id),
 action_type TEXT, declared_at TEXT, ex_date TEXT, record_date TEXT, payable_date TEXT,
 effective_at TEXT, cash_per_unit REAL, ratio_numerator REAL, ratio_denominator REAL,
 successor_security_id TEXT, currency TEXT, source_id TEXT, evidence_status TEXT);
CREATE TABLE IF NOT EXISTS filings (
 accession TEXT PRIMARY KEY, issuer_id TEXT REFERENCES issuers(issuer_id),
 form TEXT, period_end TEXT, filed_at TEXT, accepted_at TEXT, available_at TEXT,
 availability_basis TEXT, source_url TEXT, sha256 TEXT, retrieved_at TEXT);
CREATE TABLE IF NOT EXISTS fundamental_facts (
 fact_id TEXT PRIMARY KEY, accession TEXT REFERENCES filings(accession),
 taxonomy TEXT, tag TEXT, context_id TEXT, dimensions_json TEXT, unit TEXT,
 period_start TEXT, period_end TEXT, fiscal_year TEXT, fiscal_period TEXT,
 value_text TEXT, numeric_value REAL, available_at TEXT, normalization_version TEXT,
 missing_reason TEXT, source_row_id TEXT);
CREATE TABLE IF NOT EXISTS feature_snapshots (
 snapshot_id TEXT PRIMARY KEY, security_id TEXT REFERENCES securities(security_id),
 decision_time TEXT, feature_name TEXT, feature_version TEXT, value REAL,
 input_fact_ids_json TEXT, input_price_ids_json TEXT, availability_rule TEXT, missing_reason TEXT);
CREATE TABLE IF NOT EXISTS coverage_provenance (
 check_id TEXT PRIMARY KEY, object_type TEXT, object_id TEXT, source_id TEXT,
 check_version TEXT, checked_at TEXT, status TEXT, findings_json TEXT);
