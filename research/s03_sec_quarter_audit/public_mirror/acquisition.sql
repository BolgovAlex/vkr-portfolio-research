-- Открытие зафиксированной публичной копии только для чтения
LOAD httpfs;
SET threads = 4;

ATTACH 'https://huggingface.co/datasets/erlenbusch/sec-edgar/resolve/75008a0c4943e108944d0bc3982a12ab699ad70a/sec_edgar.duckdb'
AS sec (READ_ONLY);

CREATE TEMP TABLE bridge_keys AS
SELECT issuer_cik AS cik,
       accession,
       period_end,
       min(source_filed) AS source_filed,
       count(*) AS provenance_rows,
       count(DISTINCT source_filed) AS filed_versions
FROM read_parquet('research/s03_bridge/provenance_development.parquet')
WHERE accession IS NOT NULL
  AND source_filed >= '2009-10-01'
  AND source_filed < '2022-01-01'
GROUP BY 1, 2, 3;

COPY (
    SELECT s.adsh, s.cik, s.form,
           strftime(s.period, '%Y%m%d') AS period,
           strftime(s.filed, '%Y%m%d') AS filed
    FROM sec.submissions s
    SEMI JOIN bridge_keys k ON s.adsh = k.accession
    ORDER BY s.adsh, s.cik, s.filed
) TO 'sub.csv' (HEADER, DELIMITER ',', NULL '');

COPY (
    SELECT n.adsh, n.tag, n.version,
           strftime(n.ddate, '%Y%m%d') AS ddate,
           CAST(n.qtrs AS VARCHAR) AS qtrs,
           n.uom, n.segments, n.coreg,
           CAST(n.value AS VARCHAR) AS "value"
    FROM sec.numbers n
    SEMI JOIN bridge_keys k ON n.adsh = k.accession
    WHERE n.tag IN ('Assets', 'NetCashProvidedByUsedInOperatingActivities')
      AND starts_with(n.version, 'us-gaap/')
    ORDER BY n.adsh, n.tag, n.version, n.ddate, n.qtrs, n.uom, n.segments, n.coreg, n.value
) TO 'num.csv' (HEADER, DELIMITER ',', NULL '');
