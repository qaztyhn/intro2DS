"""Diagnostic train-only analysis of an available member feature handoff."""
import argparse
import hashlib
import json
import subprocess
import sys
from pathlib import Path
sys.dont_write_bytecode=True
parser=argparse.ArgumentParser(description=__doc__)
parser.add_argument('--code-repo',type=Path,required=True)
parser.add_argument('--input-dir',type=Path,required=True)
parser.add_argument('--predictions',type=Path,required=True)
parser.add_argument('--output',type=Path,required=True)
parser.add_argument('--member',choices=['24120027','24120046','24120058','24120085'],required=True)
args=parser.parse_args()
sys.path.insert(0,str(args.code_repo.resolve()))
import pyarrow.parquet as pq
import pyarrow.compute as pc
from m3.src.contracts import make_table,validate_table
from m3.src.tools.feature_analysis import analyze

ROOT=args.output;ROOT.mkdir(parents=True,exist_ok=True)
INPUT=args.input_dir
PRED=args.predictions

def sha(p):
 with Path(p).open('rb') as f:return hashlib.file_digest(f,'sha256').hexdigest()

keys=pq.read_table(INPUT/'pairs.parquet',columns=['arxiv_id','citation_key']).to_pandas().drop_duplicates()
ids=set(keys.arxiv_id)
assigned={line.strip() for line in (args.code_repo/f'm1/configs/team/ids_{args.member}.txt').read_text(encoding='utf-8').splitlines() if line.strip()}
assert ids<=assigned,'Input pairs contain publications outside the requested member range'
pred=pq.read_table(PRED).to_pandas();pred=pred[pred.arxiv_id.isin(ids)]
keyset=set(keys.itertuples(index=False,name=None));predset=set(pred[['arxiv_id','citation_key']].itertuples(index=False,name=None))
assert keyset==predset,('Pair/prediction query mismatch',len(keyset-predset),len(predset-keyset))
parts=pred[['arxiv_id','partition']].drop_duplicates()
assert len(parts)==parts.arxiv_id.nunique()
manual=set(pq.read_table(INPUT/'manual_publications.parquet')['arxiv_id'].to_pylist())
gold=pred[pred.groundtruth_arxiv_id.notna()]
labels=make_table('labels',[dict(arxiv_id=r.arxiv_id,citation_key=r.citation_key,
 groundtruth_arxiv_id=r.groundtruth_arxiv_id,label_source='manual' if r.arxiv_id in manual else 'auto',member_id=args.member)
 for r in gold.itertuples(index=False)])
splits=make_table('splits',parts.to_dict('records'))
validate_table('labels',labels);validate_table('splits',splits)
pq.write_table(labels,ROOT/'labels.parquet');pq.write_table(splits,ROOT/'splits.parquet')
train=set(parts[parts.partition.eq('train')].arxiv_id)
gt=gold[gold.arxiv_id.isin(train)]
train_pairs=pq.read_table(INPUT/'pairs.parquet',columns=['arxiv_id','citation_key'],filters=[('arxiv_id','in',sorted(train))]).to_pandas()
observed=train_pairs.merge(gt[['arxiv_id','citation_key']],on=['arxiv_id','citation_key'],how='inner')
provenance=dict(member=args.member,scope='Diagnostic analysis of the available local handoff pairs, restricted to train publications from the model predictions. Not independently verified as the exact pairs used for the group model.',
 code_commit=subprocess.check_output(['git','-C',str(args.code_repo),'rev-parse','HEAD'],text=True).strip(),analysis_tool_sha256=sha(args.code_repo/'m3/src/tools/feature_analysis.py'),
 pairs_path=str(INPUT/'pairs.parquet'),pairs_sha256=sha(INPUT/'pairs.parquet'),predictions_sha256=sha(PRED),
 labels_sha256=sha(ROOT/'labels.parquet'),splits_sha256=sha(ROOT/'splits.parquet'),
 labels_source='Only non-null groundtruth_arxiv_id from model predictions; no candidate prediction used as a label.',
 train_publications=len(train),train_publications_with_gt=gt.arxiv_id.nunique(),train_labeled_entries=len(gt),
 train_manual_entries=int(gt.arxiv_id.isin(manual).sum()),train_auto_entries=int((~gt.arxiv_id.isin(manual)).sum()),
 train_labeled_pairs=len(observed),positive_pairs=len(gt),negative_pairs=len(observed)-len(gt),
 original_group_pairs_verified=False)
print('PREFLIGHT',json.dumps(provenance,ensure_ascii=False),flush=True)
report=analyze(str(INPUT/'pairs.parquet'),str(ROOT/'labels.parquet'),str(ROOT/'splits.parquet'))
assert len(report)==23
(ROOT/'feature_analysis.json').write_text(json.dumps(report,ensure_ascii=False,indent=2,allow_nan=False)+'\n',encoding='utf-8',newline='\n')
manual_labels=labels.filter(pc.equal(labels['label_source'],'manual'))
pq.write_table(manual_labels,ROOT/'manual_labels.parquet')
manual_report=analyze(str(INPUT/'pairs.parquet'),str(ROOT/'manual_labels.parquet'),str(ROOT/'splits.parquet'))
(ROOT/'feature_analysis_manual.json').write_text(json.dumps(manual_report,ensure_ascii=False,indent=2,allow_nan=False)+'\n',encoding='utf-8',newline='\n')
provenance['manual_analysis_sha256']=sha(ROOT/'feature_analysis_manual.json')
provenance['feature_analysis_sha256']=sha(ROOT/'feature_analysis.json')
(ROOT/'feature_analysis.provenance.json').write_text(json.dumps(provenance,ensure_ascii=False,indent=2,allow_nan=False)+'\n',encoding='utf-8',newline='\n')
print('DONE',len(report),'features',flush=True)
