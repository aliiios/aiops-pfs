"""Verify preserved archival receipts offline; never contact or modify servers."""
from pathlib import Path
import hashlib
import json

ROOT = Path(__file__).resolve().parent
UUID = 'ad39e3fc-4a61-4342-9b0b-4b6a662692b5'

def main():
    for line in (ROOT/'SHA256SUMS').read_text().splitlines():
        sha,name=line.split('  ',1)
        assert Path(name).name==name
        assert hashlib.sha256((ROOT/name).read_bytes()).hexdigest()==sha,name
    receipt=json.loads((ROOT/'receipt.json').read_text())
    assert receipt['source_absent'] and receipt['file_metadata_and_bytes_preserved']
    assert receipt['operation']=='renameat2 RENAME_NOREPLACE, same filesystem'
    assert receipt['source']=='/srv/aiops/data/runs/'+UUID
    assert receipt['destination']=='/srv/aiops/data/run-audit/'+UUID
    assert receipt['before']['files']==receipt['after']['files']
    assert len(receipt['before']['files'])==2
    for field in ['uid','gid','mode','device','inode','mtime_ns','atime_ns']:
        assert receipt['before']['directory'][field]==receipt['after']['directory'][field],field
    assert receipt['before']['directory']['device']==2081
    assert not receipt['references']['active_references']
    assert json.loads((ROOT/'postgresql-readonly.json').read_text())['legacy_experiment_runs']==0
    total=0
    for host in ['node0','node1']:
        data=json.loads((ROOT/(host+'-references.json')).read_text())
        assert len(data['datasets'])==2
        for dataset in data['datasets'].values():
            assert dataset['verified_files']==8 and not dataset['uuid_references']
            total+=dataset['verified_files']
    assert total==32
    assert not json.loads((ROOT/'node2-admission-after.json').read_text())['findings']
    node0=json.loads((ROOT/'node0-post-status.json').read_text())
    node2=json.loads((ROOT/'node2-post-status.json').read_text())
    assert not node2['source_present'] and node2['archive_present']
    for data,unit in [(node0,'aiops-m2-ground-truth-import.timer'),(node2,'aiops-m2-sync.timer')]:
        assert data['units'][unit]['ActiveState']=='inactive'
        assert data['units'][unit]['UnitFileState']=='disabled'
    assert node2['units']['aiops-traffic.service']['ActiveState']=='active'
    print('PASS: 2 evidence files preserved; 32 dataset checksums; SQL absence; clear admission; traffic active; timers disabled.')

if __name__=='__main__':main()
