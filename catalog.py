"""Import the four known archives and compute per-profile static dependency closure."""
import csv
import subprocess
from pathlib import Path
from collections import defaultdict

ARCHIVES = {
    'MST2_US_VW_PQ_P0478T_3G0919360JP.7z': ['*/cpu*/*/20/default/*.tar.gz'],
    'MST2_US_VW_P0867D_MU0867.7z': ['*/MMC01/EXTBIN_APPS/1/default/EXTBIN_APPS.bin',
                                   '*/AP_*/STDB/1/default/STDB.bin'],
    'MHI2_US_VWG13_P3659_2 MU1126.7z': ['*/MMX2/app/*/default/app.img',
                                        '*/MMX2/mifs-stage2/*/default/mifs-stage2.img'],
    'MHI2_US_AUG22_K3347_MU1439 (A4-A5-Q5-Q7).7z': ['*/MMX2/app/*/default/app.img',
                                                     '*/MMX2/mifs-stage2/*/default/mifs-stage2.img']
}


def extract(downloads, root):
    missing = [name for name in ARCHIVES if not (downloads/name).is_file()]
    if missing:
        raise SystemExit('Missing archives: '+', '.join(missing))
    root.mkdir(parents=True,exist_ok=False)
    for name,patterns in ARCHIVES.items():
        subprocess.run(['/opt/homebrew/bin/7zz','x','-aos','-o'+str(root.resolve()),
                        str((downloads/name).resolve()),*patterns],check=True)


def closure(rows, start):
    """Follow all matching file candidates. A path may have multiple possible providers."""
    graph = defaultdict(list)
    for row in rows:
        graph[row['consumer']].append(row)
    queue = [start]
    visited = set()
    gaps = set()
    while queue:
        name = queue.pop()
        if name in visited:
            continue
        visited.add(name)
        for row in graph[name]:
            if row['status']=='unseen':
                gaps.add(row['requirement'])
            else:
                for candidate in row['candidates'].split(' | '):
                    queue.append(candidate.split(' -> ')[-1])
    return sorted(visited), sorted(gaps)


def trace(folder, profile, target):
    with (folder/'dependencies.csv').open() as f:
        rows=[r for r in csv.DictReader(f) if r['profile']==profile]
    if not any(r['consumer']==target for r in rows):
        raise SystemExit('No imports for that profile and consumer path.')
    seen, gaps = closure(rows,target)
    print('Possible providers and root')
    print(*seen,sep='\n')
    print('Unseen dependencies',len(gaps))
    if gaps:
        print(*gaps,sep='\n')
    return int(bool(gaps))


def review(folder,profile,member,edited,inspect):
    """Compare selected launch statements without shell parsing or expansion."""
    import difflib
    with (folder/'launch.csv').open() as f:
        original=[r['statement'] for r in csv.DictReader(f)
                  if r['profile']==profile and r['path']==member]
    if not original:
        raise SystemExit('Choose a launcher path from launch.csv')
    with (folder/'inventory.csv').open() as f:
        hashes={r['sha256'] for r in csv.DictReader(f)
                if r['profile']==profile and r['path']==member}
    candidate=inspect(profile,'edit',member,edited.read_bytes(),'')
    if candidate['type']!='script':
        raise SystemExit('Expected a text script')
    statements=[line for _,line in candidate['launch']]
    print('Whole file:', 'identical' if candidate['sha256'] in hashes else 'changed')
    print('Selected launch statements only. No script was executed.')
    delta=difflib.unified_diff(original,statements,fromfile=member,tofile='local edit',lineterm='')
    print('\n'.join(delta) or 'No tracked statement changes')
