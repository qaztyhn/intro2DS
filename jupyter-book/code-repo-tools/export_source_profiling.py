"""Run the repository profiler on local source bytes, read-only."""
import argparse
import csv
import hashlib
import json
import re
import stat
import subprocess
import sys
import time
import zipfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path, PurePosixPath

sys.dont_write_bytecode = True
parser=argparse.ArgumentParser(description=__doc__)
parser.add_argument('--code-repo',type=Path,required=True)
parser.add_argument('--source',action='append',required=True,help='MEMBER=source directory or ZIP')
parser.add_argument('--work',type=Path,required=True)
parser.add_argument('--output',type=Path,required=True)
args=parser.parse_args()
CODE=args.code_repo.resolve()
sys.path.insert(0, str(CODE))
from m2.src.parsing import profiling as P
from m1.src.schema import SOURCE_ASSET_POLICY, skipped_core_assets

OUT=args.work
SOURCES={member:Path(path) for member,path in (item.split('=',1) for item in args.source)}
if set(SOURCES)!={'24120027','24120046','24120058','24120085'}:
 raise ValueError('Supply one source for each of the four assigned ranges')

def sha(path):
 with Path(path).open('rb') as stream:return hashlib.file_digest(stream,'sha256').hexdigest()

def write(path,data):
 Path(path).write_text(json.dumps(data,ensure_ascii=False,indent=2,allow_nan=False)+'\n',encoding='utf-8',newline='\n')

def scan(member):
 path=SOURCES[member];ids=P.read_ids(CODE/f'm1/configs/team/ids_{member}.txt')
 papers=[];versions=[];errors=[];started=time.perf_counter()
 source=dict(path=str(path),kind='zip' if path.is_file() else 'directory')
 if path.is_file():
  source['sha256']=sha(path)
  archive=zipfile.ZipFile(path)
  index={}
  for entry in archive.infolist():
   if entry.is_dir():continue
   if entry.filename in index:raise ValueError('Duplicate ZIP member: '+entry.filename)
   index[entry.filename]=entry
  roots={name.split('/papers/',1)[0]+'/papers/' for name in index if '/papers/' in name}
  assert len(roots)==1,roots
  root=roots.pop()
  observed={}
  for name in index:
   match=re.match(re.escape(root)+r'([^/]+)/versions/v([1-9][0-9]*)/',name)
   if match:observed.setdefault(match[1],set()).add(int(match[2]))
  def read_json(name):
   info=index.get(name)
   if info is None:return None
   if info.file_size>32*2**20:raise ValueError('JSON too large: '+name)
   return json.loads(archive.read(info).decode('utf-8-sig'))
 else:
  archive=None
  repack=path/'repack_report.json'
  if repack.is_file():source['repack_report_sha256']=sha(repack)
 for position,identity in enumerate(ids,1):
  try:
   if archive is None:
    paper,records=P.profile_paper(path,identity)
   else:
    key=P.paper_key(identity);prefix=root+key+'/'
    meta=read_json(prefix+'metadata.json')
    found=key in observed or meta is not None
    if not found:
     paper,records=dict(arxiv_id=identity,status='missing_paper_dir'),[]
    else:
     declared_raw=(meta or {}).get('versions',[])
     declared={n for n in declared_raw if type(n) is int and n>0} if isinstance(declared_raw,list) else set()
     seen=observed.get(key,set());numbers=sorted(declared|seen)
     paper=dict(arxiv_id=identity,status='ok',metadata_present=meta is not None,
       n_versions=len(numbers),versions=numbers,version_mismatch=declared!=seen,
       references_json_present=prefix+'references.json' in index)
     records=[]
     for number in numbers:
      vprefix=prefix+f'versions/v{number}/';manifest=read_json(vprefix+'manifest.json')
      if manifest and 'skipped_core_assets' not in manifest and manifest.get('extract_status') in ('ok','empty'):
       for audit_name in ['source_assets_audit.json','recovery_provenance.json']:
        audit=read_json(vprefix+audit_name)
        if audit is None:continue
        if not isinstance(audit,dict) or audit.get('policy')!=SOURCE_ASSET_POLICY or audit.get('arxiv_id')!=identity or audit.get('version')!=number:break
        inventory=audit.get('inventory')
        if audit_name=='recovery_provenance.json' and isinstance(audit.get('extraction'),dict):inventory=audit['extraction'].get('asset_inventory')
        skipped=skipped_core_assets(inventory)
        if skipped:manifest=dict(manifest,extract_status='partial',error_code='CORE_ASSETS_SKIPPED',skipped_core_assets=skipped)
        break
      def reader(relative):
       if not isinstance(relative,str):return None
       rel=PurePosixPath(relative)
       if rel.is_absolute() or '..' in rel.parts or '\\' in relative:return None
       info=index.get(vprefix+'source/'+str(rel))
       if info is None or stat.S_ISLNK(info.external_attr>>16):return None
       with archive.open(info) as stream:raw=stream.read(P.MAX_READ_BYTES)
       return raw.decode('utf-8',errors='replace'),info.file_size
      records.append(P.profile_version_data(identity,number,manifest,reader))
   papers.append(paper);versions.extend(records)
   if paper['status']!='ok':errors.append(dict(arxiv_id=identity,stage='profiling',error=paper['status']))
  except Exception as exc:
   papers.append(dict(arxiv_id=identity,status='error'))
   errors.append(dict(arxiv_id=identity,stage='profiling',error=repr(exc)))
  if position%500==0:print('PROGRESS',member,position,'versions',len(versions),'errors',len(errors),flush=True)
 if archive:archive.close()
 result=dict(meta=dict(label=member,run_dir=str(path),n_ids=len(ids),elapsed_seconds=round(time.perf_counter()-started,3),source=source),
   papers=papers,versions=versions,errors=errors,summary=P.summarize(papers,versions),samples=P.select_samples(papers,versions))
 write(OUT/f'{member}.json',result)
 print('DONE',member,json.dumps(result['summary']['counts']),flush=True)
 return result

if __name__=='__main__':
 OUT.mkdir(parents=True,exist_ok=True)
 members=list(SOURCES)
 with ThreadPoolExecutor(max_workers=4) as pool:scans=list(pool.map(scan,members))
 merged=P.merge_scans(scans)
 merged['provenance']=dict(code_commit=subprocess.check_output(['git','-C',str(CODE),'rev-parse','HEAD'],text=True).strip(),profiler_sha256=sha(CODE/'m2/src/parsing/profiling.py'),
  adapter_sha256=sha(__file__),scope='Source-byte profiling of the listed local snapshots; independent of current M1/M2 QA snapshots.',max_read_bytes_per_file=P.MAX_READ_BYTES)
 merged['metric_labels']=P.RATE_LABELS
 merged['stat_labels']=P._STAT_TITLES
 merged['source_quality']=[dict(member=s['meta']['label'],
  publications_without_readable_metadata=sum(not p.get('metadata_present') for p in s['papers']),
  versions_without_manifest=sum(v['category']=='no_manifest' for v in s['versions']),
  versions_with_unreadable_listed_files=sum(v['listed_files_missing']>0 for v in s['versions']),
  unreadable_listed_files=sum(v['listed_files_missing'] for v in s['versions'])) for s in scans]
 args.output.parent.mkdir(parents=True,exist_ok=True)
 if any('PermissionError' in e.get('error','') for scan in scans for e in scan['errors']):raise ValueError('Input read permission errors: output not published')
 with args.output.with_name('profiling_source_issues.csv').open('w',encoding='utf-8',newline='') as stream:
  writer=csv.DictWriter(stream,fieldnames=['member','scope','arxiv_id','version','category','listed_files_unreadable'],lineterminator='\n')
  writer.writeheader()
  for scan in scans:
   for paper in scan['papers']:
    if not paper.get('metadata_present'):
     writer.writerow(dict(member=scan['meta']['label'],scope='publication',arxiv_id=paper['arxiv_id'],version='',category='metadata_unreadable',listed_files_unreadable=0))
   for row in scan['versions']:
    if row['category']=='no_manifest' or row['listed_files_missing']:
     writer.writerow(dict(member=scan['meta']['label'],scope='version',arxiv_id=row['arxiv_id'],version=row['version'],category=row['category'],listed_files_unreadable=row['listed_files_missing']))
 write(args.output,merged)
 print('MERGED',json.dumps(merged['overall']['counts']),flush=True)
