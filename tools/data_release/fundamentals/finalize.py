"""Freeze the checked fundamental component, with hashes and explicit contracts."""
from pathlib import Path
import json,hashlib,argparse
import pandas as pd
ROOT=Path(__file__).resolve().parents[3]
def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def write(p,v):p.write_text(json.dumps(v,ensure_ascii=False,indent=2,allow_nan=False)+'\n',encoding='utf8')
def main(build_id):
    base=ROOT/'data/release_v1/fundamentals';data=base/build_id;report=ROOT/'research/data_release_v1/fundamentals'/build_id
    verification=json.loads((report/'verification.json').read_text(encoding='utf8'));assert verification['status']=='PASS'
    contract=json.loads((report/'field_contract.json').read_text(encoding='utf8'))
    contract.update(derived_admission='Exact reported tag first; a derived candidate requires at least one same-issuer/same-feature exact reconciliation filed no later than the candidate and no earlier/equal-filed reconciliation conflict. ADM/CAT permanent parent equity separately admitted by exact concept scope and primary statement check.',annual_instant_gate='The same accession/end must contain at least one annual USD target flow of330-400days, preventing interim instants embedded in10-K from being called annual.',security_link_gate='Both signal date and fact available_date must lie in the same admitted issuer link interval; successor/predecessor data not blindly concatenated.',source_collection='Every issuer in every admitted identity interval has a saved CompanyFacts JSON; zero source_not_collected CIKs.',SIC='currentSIC quarantined, no historically dated SIC layer admitted',training_support='Numeric view retains every security/date. Future target availability is never consulted. No imputation or missingness predictors; experiment support/transformations require separate past-only protocol.')
    write(report/'field_contract.json',contract)
    absence={
      'identity_unresolved_or_outside_admitted_interval':'Identity diagnostic; no admissible issuer interval for signal. Not a model predictor.',
      'outside_observed_source_or_issuer_interval_asof':'No eligible annual feature observation was observable within the issuer link by signal. Does not prove company failed to file.',
      'no_exact_concept_or_coherent_context_observable_asof':'Other annual observations exist as of signal but this exact concept/coherent context is unavailable. No future tag existence is consulted.',
      'stale_reporting_period_over_550_days':'Latest available coherent reporting period is older than fixed550day limit.',
      'ambiguous_latest_filing_or_annual_context':'Latest same-day candidates disagree in value or annual start.',
      'unverified_or_prior_conflicting_derived_identity':'Exact requested tag unavailable and candidate derivation not admitted using evidence already filed by its own date.'}
    write(report/'absence_contract.json',dict(reasons=absence,not_filed_status='Not assigned: modern snapshot cannot establish economic nonfiling. No-exact-tag and no-observed-vintage are diagnostic bounds.',source_not_collected_admitted_CIK_count=0,research_mask_allowed=False,default_predictor=False))
    primary=[dict(issuer='ADM',url='https://d18rn0p25nwr6d.cloudfront.net/CIK-0000007084/74c8bf73-a2a1-4aeb-a268-a120810a3ac4.pdf',accession='0000007084-21-000008',read_sections='Consolidated balance sheet p60 and equity statement p63; 2020 period',evidence='USDm: total permanent equity20022, permanent NCI22, parent permanent equity20000. Temporary/redeemable equity stays separate. Consolidated profit1782 minus NCI10 equals parent1772.',local_pdf_sha256=sha(base/'primary_filings/ADM_2020_10K.pdf'),status='primary_statement_read_and_CompanyFacts_arithmetic_verified'),dict(issuer='CAT',url='https://www.sec.gov/Archives/edgar/data/18230/000001823021000063/cat-20201231.htm',accession='0000018230-21-000063',read_sections='2020 Consolidated financial position and income statements',evidence='USDm: permanent total equity15378 minus NCI47 equals parent15331; consolidated+affiliated profit3003 minus NCI5 equals parent2998. Profit of consolidated companies2989 alone is not the same scope.',status='primary_statement_read_and_CompanyFacts_arithmetic_verified'),dict(issuer='TGT',url='https://www.sec.gov/Archives/edgar/data/27419/000002741921000010/tgt-20210130.htm',accession='0000027419-21-000010',read_sections='Annual financial statement source located and raw exact concepts audited',evidence='Absent exact NetIncomeLoss and absent explicit NCI do not justify inferring parent NI as consolidated ProfitLoss. ParentNI remains unavailable; consolidated profit is its own feature.',status='source_located_raw_concepts_audited_no_parent_scope_substitution')]
    write(report/'primary_scope_evidence.json',primary)
    summary=json.loads((report/'security_summary.json').read_text(encoding='utf8'));assert not summary['missing_admitted_CIKs']
    summary.update(status='PASS_data_component_with_explicit_source_limits',verification=verification,source_first_vintage_proven=False,economic_nonfiling_inferred=False,targets_read=False)
    write(report/'admission.json',summary)
    files=[]
    for p in sorted(list(data.glob('*'))+list(report.glob('*'))+[ROOT/'research/data_release_v1/fundamentals/README.md']):
        if not p.is_file():continue
        item=dict(path=p.relative_to(ROOT).as_posix(),bytes=p.stat().st_size,sha256=sha(p))
        if p.suffix=='.parquet':
            import pyarrow.parquet as pq
            meta=pq.ParquetFile(p);item.update(rows=meta.metadata.num_rows,schema=[dict(name=f.name,type=str(f.type)) for f in meta.schema_arrow])
        files.append(item)
    code=[]
    for p in sorted((ROOT/'tools/data_release/fundamentals').glob('*')):
        if p.is_file():code.append(dict(path=p.relative_to(ROOT).as_posix(),sha256=sha(p)))
    mainfiles={key:(data/name).relative_to(ROOT).as_posix() for key,name in dict(values='security_numeric_view.parquet',fundmonthly='security_monthly_values_and_reasons.parquet',annual='security_annual_versions.parquet',issuer_annual='annual_feature_versions.parquet',fact_components='annual_fact_components.parquet',identity_eligibility='identity_eligibility_diagnostic.parquet').items()}
    mainfiles.update(field_contracts=(report/'field_contract.json').relative_to(ROOT).as_posix(),missing_reasons=(report/'absence_contract.json').relative_to(ROOT).as_posix(),coverage=(report/'coverage_by_signal.csv').relative_to(ROOT).as_posix(),verification=(report/'verification.json').relative_to(ROOT).as_posix(),source_register=(report/'source_register.json').relative_to(ROOT).as_posix())
    manifest=dict(component='fundamentals',release_version='v1',canonical_build_id=build_id,status='PASS',main=mainfiles,files=files,code=code,source_CIK_count=summary['raw_CIKs'],source_not_collected_admitted_CIKs=[],identity_master_sha256=summary['identity_master_sha256'],issuer_links_sha256=summary['issuer_links_sha256'],feature_schema_version=contract['feature_schema_version'],models_fitted=0,targets_read=False,first_vintage_history_proven=False,legacy_attempts='Root fundamental files and issuer_layer_v2/v3/v4 preserved as superseded development attempts; excluded from canonical release pointers.')
    write(base/'component_manifest.json',manifest);print(json.dumps(dict(status='PASS',manifest=str(base/'component_manifest.json'),files=len(files),source_CIKs=summary['raw_CIKs'])))
if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--build-id',default='issuer_layer_v5');main(p.parse_args().build_id)
