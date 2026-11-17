-- VKR: empty target schema for global equities and Russian funds.
-- Version 2026-11-13. SQLite-compatible DDL; not a populated database or ETL.
-- Raw numbers use TEXT with canonical decimal strings, never SQLite REAL/NUMERIC.
-- Parse raw_value_text/value_decimal_text using Python Decimal or an equivalent
-- exact decimal implementation; retain unit, currency and scale. NULL is unknown.
-- Dates: YYYY-MM-DD; timestamps: normalized UTC YYYY-MM-DDTHH:MM:SSZ.
-- available_at is historical public availability; ingested_at is collection time.
-- Unknown availability must retain its status; do not fabricate publication dates.
-- SQLite REAL is binary64, not a native float32 type. REAL is used ONLY below for
-- model features, which may hold a widened float32 value. Actual float32 arrays
-- are materialized outside SQLite. Raw prices, financials, weights and labels
-- retain decimal strings. All examples are empty and require source validation.
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS data_sources (
    source_id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    base_url TEXT,
    terms_url TEXT,
    rights_status TEXT NOT NULL DEFAULT 'unverified',
    terms_checked_at TEXT,
    provenance_notes TEXT
);

CREATE TABLE IF NOT EXISTS issuers (
    issuer_id TEXT PRIMARY KEY,
    display_name TEXT NOT NULL,
    entity_type TEXT NOT NULL,
    existence_start TEXT,
    existence_end TEXT,
    identity_notes TEXT
);

CREATE TABLE IF NOT EXISTS securities (
    security_id TEXT PRIMARY KEY,
    issuer_id TEXT REFERENCES issuers(issuer_id),
    instrument_type TEXT NOT NULL,
    share_class TEXT,
    legal_start TEXT,
    legal_end TEXT,
    rights_description TEXT,
    identity_notes TEXT
);

CREATE TABLE IF NOT EXISTS listings (
    listing_id TEXT PRIMARY KEY,
    security_id TEXT NOT NULL REFERENCES securities(security_id),
    mic TEXT,
    exchange_name TEXT,
    quote_currency TEXT,
    quote_unit TEXT,
    timezone TEXT,
    listed_from TEXT,
    listed_to TEXT
);

-- Tickers and identifiers have validity intervals. ADR/local-share relationships
-- are not deduplicated by ticker, name or ISIN alone.
CREATE TABLE IF NOT EXISTS identifier_aliases (
    alias_id TEXT PRIMARY KEY,
    issuer_id TEXT REFERENCES issuers(issuer_id),
    security_id TEXT REFERENCES securities(security_id),
    listing_id TEXT REFERENCES listings(listing_id),
    identifier_type TEXT NOT NULL,
    identifier_value TEXT NOT NULL,
    valid_from TEXT,
    valid_to TEXT,
    available_at TEXT,
    availability_status TEXT NOT NULL DEFAULT 'unknown',
    source_id TEXT NOT NULL REFERENCES data_sources(source_id),
    ingested_at TEXT NOT NULL,
    CHECK ((issuer_id IS NOT NULL) + (security_id IS NOT NULL) +
           (listing_id IS NOT NULL) = 1)
);

CREATE TABLE IF NOT EXISTS security_relationships (
    relationship_id TEXT PRIMARY KEY,
    from_security_id TEXT NOT NULL REFERENCES securities(security_id),
    to_security_id TEXT NOT NULL REFERENCES securities(security_id),
    relationship_type TEXT NOT NULL,
    units_of_to_per_one_from_text TEXT,
    valid_from TEXT,
    valid_to TEXT,
    available_at TEXT,
    source_id TEXT NOT NULL REFERENCES data_sources(source_id),
    evidence_url TEXT
);

CREATE TABLE IF NOT EXISTS filings (
    filing_id TEXT PRIMARY KEY,
    issuer_id TEXT REFERENCES issuers(issuer_id),
    fund_security_id TEXT REFERENCES securities(security_id),
    source_id TEXT NOT NULL REFERENCES data_sources(source_id),
    source_document_id TEXT,
    document_type TEXT NOT NULL,
    period_start TEXT,
    period_end TEXT,
    filed_at TEXT,
    accepted_at TEXT,
    available_at TEXT,
    availability_status TEXT NOT NULL DEFAULT 'unknown',
    availability_method TEXT,
    supersedes_filing_id TEXT REFERENCES filings(filing_id),
    is_amendment INTEGER NOT NULL DEFAULT 0 CHECK(is_amendment IN (0,1)),
    source_url TEXT NOT NULL,
    raw_sha256 TEXT,
    raw_byte_count INTEGER CHECK(raw_byte_count IS NULL OR raw_byte_count >= 0),
    raw_storage_path TEXT,
    ingested_at TEXT NOT NULL,
    CHECK(issuer_id IS NOT NULL OR fund_security_id IS NOT NULL)
);

-- One observation/version/context/unit per row. Do not replace older filings.
-- YTD, quarterly, half-year, annual and instant values remain distinguishable.
-- value_decimal_text is already normalized to the recorded canonical unit.
-- scale_power10 documents the ORIGINAL source scale; do not apply it again to
-- value_decimal_text. raw_value_text preserves the original reported literal.
CREATE TABLE IF NOT EXISTS fundamental_facts (
    fact_id TEXT PRIMARY KEY,
    issuer_id TEXT NOT NULL REFERENCES issuers(issuer_id),
    filing_id TEXT NOT NULL REFERENCES filings(filing_id),
    taxonomy TEXT NOT NULL,
    taxonomy_version TEXT,
    source_tag TEXT NOT NULL,
    canonical_metric TEXT,
    context_fingerprint TEXT,
    dimensions_json TEXT,
    period_start TEXT,
    period_end TEXT NOT NULL,
    period_kind TEXT NOT NULL,
    unit TEXT NOT NULL,
    currency TEXT,
    raw_value_text TEXT,
    value_decimal_text TEXT,
    scale_power10 INTEGER NOT NULL DEFAULT 0,
    reported_decimals TEXT,
    accounting_standard TEXT,
    consolidation_scope TEXT,
    common_equity_scope TEXT,
    quality_status TEXT NOT NULL,
    extraction_method TEXT NOT NULL,
    source_locator TEXT,
    ingested_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS prices (
    price_id TEXT PRIMARY KEY,
    listing_id TEXT NOT NULL REFERENCES listings(listing_id),
    session_date TEXT NOT NULL,
    session_close_at TEXT,
    source_id TEXT NOT NULL REFERENCES data_sources(source_id),
    source_symbol TEXT,
    open_decimal_text TEXT,
    high_decimal_text TEXT,
    low_decimal_text TEXT,
    close_decimal_text TEXT,
    volume_decimal_text TEXT,
    currency TEXT NOT NULL,
    quote_unit TEXT NOT NULL,
    volume_unit TEXT,
    price_basis TEXT NOT NULL,
    volume_basis TEXT NOT NULL,
    adjustment_vintage_at TEXT,
    available_at TEXT,
    availability_status TEXT NOT NULL DEFAULT 'unknown',
    quality_status TEXT NOT NULL,
    raw_sha256 TEXT,
    ingested_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS corporate_actions (
    action_id TEXT PRIMARY KEY,
    security_id TEXT NOT NULL REFERENCES securities(security_id),
    action_type TEXT NOT NULL,
    announced_at TEXT,
    ex_date TEXT,
    record_date TEXT,
    effective_date TEXT,
    payment_date TEXT,
    available_at TEXT,
    availability_status TEXT NOT NULL DEFAULT 'unknown',
    event_status TEXT NOT NULL,
    supersedes_action_id TEXT REFERENCES corporate_actions(action_id),
    source_id TEXT NOT NULL REFERENCES data_sources(source_id),
    filing_id TEXT REFERENCES filings(filing_id),
    evidence_url TEXT,
    ingested_at TEXT NOT NULL
);

-- Multiple legs allow a spin-off/merger to create cash and/or new securities.
-- Unknown cash is NULL with leg_status='unknown', never silently zero.
-- This is event reference data, not a complete portfolio accounting ledger.
CREATE TABLE IF NOT EXISTS corporate_action_legs (
    action_id TEXT NOT NULL REFERENCES corporate_actions(action_id),
    leg_number INTEGER NOT NULL,
    leg_type TEXT NOT NULL,
    recipient_security_id TEXT REFERENCES securities(security_id),
    units_per_entitled_unit_text TEXT,
    cash_per_entitled_unit_text TEXT,
    currency TEXT,
    payment_or_delivery_date TEXT,
    entitlement_basis TEXT NOT NULL,
    leg_status TEXT NOT NULL,
    PRIMARY KEY(action_id, leg_number)
);

CREATE TABLE IF NOT EXISTS industry_taxonomies (
    taxonomy_id TEXT NOT NULL,
    taxonomy_version TEXT NOT NULL,
    code TEXT NOT NULL,
    label TEXT NOT NULL,
    parent_code TEXT,
    terms_url TEXT,
    PRIMARY KEY(taxonomy_id, taxonomy_version, code)
);

CREATE TABLE IF NOT EXISTS industry_assignments (
    assignment_id TEXT PRIMARY KEY,
    issuer_id TEXT NOT NULL REFERENCES issuers(issuer_id),
    taxonomy_id TEXT NOT NULL,
    taxonomy_version TEXT NOT NULL,
    code TEXT NOT NULL,
    valid_from TEXT,
    valid_to TEXT,
    available_at TEXT,
    availability_status TEXT NOT NULL DEFAULT 'unknown',
    assignment_method TEXT NOT NULL,
    source_id TEXT NOT NULL REFERENCES data_sources(source_id),
    evidence_url TEXT,
    ingested_at TEXT NOT NULL,
    FOREIGN KEY(taxonomy_id, taxonomy_version, code)
      REFERENCES industry_taxonomies(taxonomy_id, taxonomy_version, code)
);

-- NAV, AUM, units, fees, duration, yields, issuer domicile and other dated
-- reference metrics. Numeric values remain decimal strings with units/method.
CREATE TABLE IF NOT EXISTS instrument_observations (
    observation_id TEXT PRIMARY KEY,
    security_id TEXT NOT NULL REFERENCES securities(security_id),
    metric_code TEXT NOT NULL,
    observation_date TEXT NOT NULL,
    valid_to TEXT,
    value_decimal_text TEXT,
    value_category_text TEXT,
    unit TEXT,
    currency TEXT,
    methodology TEXT,
    available_at TEXT,
    availability_status TEXT NOT NULL DEFAULT 'unknown',
    filing_id TEXT REFERENCES filings(filing_id),
    source_id TEXT NOT NULL REFERENCES data_sources(source_id),
    quality_status TEXT NOT NULL,
    ingested_at TEXT NOT NULL,
    CHECK((value_decimal_text IS NOT NULL)+(value_category_text IS NOT NULL)<=1)
);

CREATE TABLE IF NOT EXISTS fx_rates (
    fx_id TEXT PRIMARY KEY,
    base_currency TEXT NOT NULL,
    local_currency TEXT NOT NULL,
    observed_at TEXT NOT NULL,
    base_units_per_local_unit_text TEXT NOT NULL,
    rate_type TEXT NOT NULL,
    available_at TEXT,
    source_id TEXT NOT NULL REFERENCES data_sources(source_id),
    ingested_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS fund_holding_snapshots (
    snapshot_id TEXT PRIMARY KEY,
    fund_security_id TEXT NOT NULL REFERENCES securities(security_id),
    portfolio_as_of TEXT NOT NULL,
    published_at TEXT,
    available_at TEXT,
    availability_status TEXT NOT NULL DEFAULT 'unknown',
    filing_id TEXT REFERENCES filings(filing_id),
    source_id TEXT NOT NULL REFERENCES data_sources(source_id),
    total_nav_decimal_text TEXT,
    currency TEXT,
    source_url TEXT,
    raw_sha256 TEXT,
    quality_status TEXT NOT NULL,
    ingested_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS fund_holdings (
    position_id TEXT PRIMARY KEY,
    snapshot_id TEXT NOT NULL REFERENCES fund_holding_snapshots(snapshot_id),
    security_id TEXT REFERENCES securities(security_id),
    listing_id TEXT REFERENCES listings(listing_id),
    asset_class TEXT NOT NULL,
    raw_identifier TEXT,
    raw_name TEXT,
    quantity_decimal_text TEXT,
    quantity_unit TEXT,
    market_value_decimal_text TEXT,
    valuation_currency TEXT,
    weight_fraction_decimal_text TEXT,
    notional_value_decimal_text TEXT,
    source_price_decimal_text TEXT,
    identification_status TEXT NOT NULL,
    quality_status TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS feature_definitions (
    feature_id TEXT NOT NULL,
    feature_version TEXT NOT NULL,
    name TEXT NOT NULL,
    formula TEXT NOT NULL,
    unit TEXT NOT NULL,
    logical_dtype TEXT NOT NULL CHECK(logical_dtype IN ('float32','category','boolean')),
    applies_to TEXT NOT NULL,
    pit_rule TEXT NOT NULL,
    specification_json TEXT,
    PRIMARY KEY(feature_id,feature_version)
);

CREATE TABLE IF NOT EXISTS features (
    security_id TEXT NOT NULL REFERENCES securities(security_id),
    decision_at TEXT NOT NULL,
    feature_id TEXT NOT NULL,
    feature_version TEXT NOT NULL,
    value_numeric REAL,
    value_category TEXT,
    unit TEXT NOT NULL,
    value_status TEXT NOT NULL,
    missing_reason TEXT,
    last_input_available_at TEXT,
    lineage_json TEXT NOT NULL,
    computed_at TEXT NOT NULL,
    PRIMARY KEY(security_id,decision_at,feature_id,feature_version),
    FOREIGN KEY(feature_id,feature_version)
      REFERENCES feature_definitions(feature_id,feature_version),
    CHECK((value_numeric IS NOT NULL)+(value_category IS NOT NULL)<=1),
    CHECK(last_input_available_at IS NULL OR last_input_available_at <= decision_at)
);

CREATE TABLE IF NOT EXISTS target_definitions (
    target_id TEXT NOT NULL,
    target_version TEXT NOT NULL,
    name TEXT NOT NULL,
    return_and_currency_convention TEXT NOT NULL,
    horizon_definition TEXT NOT NULL,
    terminal_event_policy TEXT NOT NULL,
    PRIMARY KEY(target_id,target_version)
);

-- Future labels are separate from features. A training row requires both
-- feature decision-time validity and target.available_at <= training cutoff.
CREATE TABLE IF NOT EXISTS targets (
    security_id TEXT NOT NULL REFERENCES securities(security_id),
    decision_at TEXT NOT NULL,
    target_id TEXT NOT NULL,
    target_version TEXT NOT NULL,
    horizon_start_at TEXT NOT NULL,
    horizon_end_at TEXT NOT NULL,
    available_at TEXT,
    value_decimal_text TEXT,
    unit TEXT NOT NULL,
    currency TEXT,
    outcome_status TEXT NOT NULL,
    unresolved_event_reason TEXT,
    lineage_json TEXT NOT NULL,
    computed_at TEXT NOT NULL,
    PRIMARY KEY(security_id,decision_at,target_id,target_version),
    FOREIGN KEY(target_id,target_version)
      REFERENCES target_definitions(target_id,target_version),
    CHECK(horizon_end_at >= horizon_start_at)
);

CREATE INDEX IF NOT EXISTS idx_alias_lookup
 ON identifier_aliases(identifier_type,identifier_value,valid_from,valid_to);
CREATE INDEX IF NOT EXISTS idx_filing_asof ON filings(issuer_id,available_at,period_end);
CREATE INDEX IF NOT EXISTS idx_fact_lookup ON fundamental_facts(issuer_id,canonical_metric,period_end);
CREATE INDEX IF NOT EXISTS idx_price_lookup ON prices(listing_id,session_date,source_id,ingested_at);
CREATE INDEX IF NOT EXISTS idx_action_dates ON corporate_actions(security_id,effective_date,ex_date);
CREATE INDEX IF NOT EXISTS idx_industry_asof ON industry_assignments(issuer_id,valid_from,valid_to,available_at);
CREATE INDEX IF NOT EXISTS idx_snapshot_asof ON fund_holding_snapshots(fund_security_id,available_at,portfolio_as_of);
CREATE INDEX IF NOT EXISTS idx_feature_asof ON features(decision_at,feature_id);
CREATE INDEX IF NOT EXISTS idx_target_available ON targets(available_at,horizon_end_at);

-- Deliberately outside this starter: entity resolution, unit/taxonomy mapping,
-- filings parser, exchange calendars, action cash ledger, decimal calculations,
-- as-of joins, interval-overlap checks, license enforcement and strategy code.
