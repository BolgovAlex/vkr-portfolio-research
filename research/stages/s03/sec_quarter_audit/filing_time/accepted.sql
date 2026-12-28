SELECT
    k.accession AS adsh,
    s.cik,
    s.form,
    strftime(s.period, '%Y%m%d') AS period,
    strftime(s.filed, '%Y%m%d') AS filed,
    CAST(s.accepted AS VARCHAR) AS accepted
FROM bridge_keys AS k
LEFT JOIN sec.submissions AS s ON s.adsh = k.accession
ORDER BY k.accession
