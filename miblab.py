"""MIBLab offline firmware catalog and dependency checker."""
import argparse
import csv
import hashlib
import json
import re
import socket
import struct
import tarfile
from collections import Counter, defaultdict
from pathlib import Path
from catalog import extract, trace, review
from formats import elf, qnx6, ifs


def check_network():
    for host in ('127.0.0.1','192.0.2.1'):
        try:
            with socket.create_connection((host,9),timeout=1):
                pass
        except PermissionError:
            continue
        except OSError:
            pass
        raise SystemExit('Network denial not confirmed. Use ./miblab from macOS.')


def groups(root):
    profiles = defaultdict(list)
    for path in sorted(root.rglob('*')):
        if not path.is_file():
            continue
        rel = path.relative_to(root).as_posix()
        if rel.startswith('MST2_US_VW_PQ_P0478T_3G0919360JP/') and re.search(r'/cpu(plus)?/[^/]+/20/default/[^/]+\.tar\.gz$',rel):
            key='TS-0478-'+('Plus' if '/cpuplus/' in rel else 'Nav')
        elif path.name in ('EXTBIN_APPS.bin','STDB.bin') and rel.startswith(('STD2Nav_NAR_VW/','STD2Plus_NAR_VW/')):
            key='Delphi-0867-'+('Plus' if 'STD2Plus' in rel else 'Nav')
        elif rel.startswith(('MHI2_US_VWG13_P3659_2/', '(A4-A5-Q5-Q7) MHI2_US_AUG22_K3347_MU1439/')) and path.name in ('app.img','mifs-stage2.img') and '/MMX2/' in rel:
            key=('VW-3659-' if 'VWG13' in rel else 'Audi-3345-')+path.parts[-3]
        else:
            continue
        profiles[key].append(path)
    return profiles


def members(path):
    if path.name=='app.img':
        yield from qnx6(path)
    elif path.name in ('STDB.bin','mifs-stage2.img'):
        yield from ifs(path.read_bytes())
    else:
        with tarfile.open(path,'r|gz') as archive:
            for entry in archive:
                name='/'+entry.name.removeprefix('./').lstrip('/')
                if entry.isfile():
                    if entry.size>512<<20:
                        raise ValueError('Member too large')
                    yield name, archive.extractfile(entry).read(), ''
                elif entry.issym() or entry.islnk():
                    yield name,b'',entry.linkname


def write(folder,name,fields,rows):
    with (folder/(name+'.csv')).open('w',newline='') as handle:
        w=csv.DictWriter(handle,fieldnames=fields.split())
        w.writeheader()
        w.writerows(rows)


def expanded(path,source):
    for name,data,link in members(path):
        yield source,name,data,link
        if name.endswith('.ifs') and not link:
            for child,body,target in ifs(data):
                yield source+'!'+name,child,body,target
        if name=='/proc/boot/.script' and data.startswith(
                b'4\0\4\0../../proc/boot/libc.so.3\0/usr/lib/ldqnx.so.2\0'):
            yield source+'!'+name,'/usr/lib/ldqnx.so.2',b'','/proc/boot/libc.so.3'


def inspect(profile,source,path,data,link):
    record=dict(profile=profile,source=source,path=path,link=link,size=len(data),
                sha256='' if link else hashlib.sha256(data).hexdigest())
    if link:
        record['type']='link'
    elif data.startswith(b'\x7fELF'):
        try:
            record.update(elf(data))
            record['type']='ELF'
        except (ValueError,struct.error,StopIteration,KeyError) as exc:
            record.update(type='unparsed',error=repr(exc))
    elif path.endswith('.sh') or data.startswith(b'#!'):
        record['type']='script'
        if path.endswith(('/runHMI.sh','/lsd.sh','/runLSD.sh','/startup.sh')):
            record['launch']=[]
            for num,raw in enumerate(data.decode('utf8','replace').splitlines(),1):
                line=raw.strip()
                if not line.startswith('#') and re.search(r'J9|JAVA_HOME|MIBMain|HMI_LSD_SCRIPT|CLASSPATH|LD_LIBRARY_PATH|\.jxe|IFSDIR|/j9|mount |JXE|^\. |^exec ',line,re.I):
                    record['launch'].append((num,line))
    else:
        record['type']=Path(path).suffix.lower().lstrip('.') or 'other'
    return record


def providers(items):
    index=defaultdict(set)
    for obj in items:
        if obj.get('machine')=='ARM' and obj.get('kind')==3:
            for name in (obj['path'].split('/')[-1],obj['soname']):
                if name:
                    index[name].add(obj['path'])
    for obj in items:
        target=obj.get('link')
        if target and target in index.get(target.split('/')[-1],()):
            index[obj['path'].split('/')[-1]].add(obj['path']+' -> '+target)
    return index


def edges(items,index=None):
    if index is None:
        index=providers(items)
    for obj in items:
        if obj.get('machine')!='ARM':
            continue
        for role,reqs in [('PT_INTERP',[obj['interpreter']]),('DT_NEEDED',obj['needed'])]:
            for req in filter(None,reqs):
                matches=sorted(index.get(req.split('/')[-1],()))
                yield dict(profile=obj['profile'],source=obj['source'],consumer=obj['path'],
                           role=role,requirement=req,status='candidate' if matches else 'unseen',
                           candidates=' | '.join(matches))


def scan(root,out):
    groups_found=groups(root)
    if not groups_found:
        raise SystemExit('No supported payloads')
    out.mkdir(parents=True,exist_ok=True)
    all_edges,summary,launch,inventory=[],[],[],[]
    for profile,paths in sorted(groups_found.items()):
        items=[]
        for path in paths:
            source=path.relative_to(root).as_posix()
            for origin,name,data,link in expanded(path,source):
                obj=inspect(profile,origin,name,data,link)
                items.append(obj)
                for line,statement in obj.pop('launch',[]):
                    launch.append(dict(profile=profile,path=name,line=line,statement=statement))
        deps=list(edges(items))
        all_edges.extend(deps)
        inventory.extend(items)
        types=Counter(o['type'] for o in items)
        names={d['requirement'] for d in deps if d['role']=='DT_NEEDED'}
        unseen={d['requirement'] for d in deps if d['role']=='DT_NEEDED' and d['status']=='unseen'}
        row=dict(profile=profile,payloads=len(paths),members=len(items),elf=types['ELF'],
                 arm=sum(o.get('machine')=='ARM' for o in items),unparsed=types['unparsed'],
                 scripts=types['script'],libraries=len(names),candidate=len(names-unseen),
                 unseen=len(unseen),interpreters=' | '.join(sorted({o['interpreter'] for o in items if o.get('interpreter')})))
        print(row,flush=True)
        summary.append(row)
    write(out,'summary',' '.join(summary[0]),summary)
    write(out,'dependencies','profile source consumer role requirement status candidates',all_edges)
    write(out,'launch','profile path line statement',launch)
    fields='profile source path type size sha256 link machine kind interpreter soname search error'
    write(out,'inventory',fields,({k:o.get(k,'') for k in fields.split()} for o in inventory))
    matrix=defaultdict(dict)
    for d in all_edges:
        matrix[(d['role'],d['requirement'])][d['profile']]=d['status']
    write(out,'matrix','role requirement '+' '.join(sorted(groups_found)),
          (dict(role=r,requirement=n,**cells) for (r,n),cells in sorted(matrix.items())))


def check(folder,profile,app):
    with (folder/'inventory.csv').open() as fh:
        items=[o for o in csv.DictReader(fh) if o['profile']==profile]
    if not items:
        raise SystemExit('Unknown profile')
    for o in items:
        o['kind']=int(o['kind'] or 0)
    obj=inspect(profile,'local',app.name,app.read_bytes(),'')
    if obj.get('machine')!='ARM' or obj['kind'] not in (2,3):
        raise SystemExit('Expected an ARM ELF32 executable or shared object')
    deps=list(edges([obj],providers(items)))
    print(json.dumps(deps,indent=2))
    print('Direct imports only. Name matches do not establish runtime compatibility.')
    return int(any(d['status']=='unseen' for d in deps))


if __name__=='__main__':
    cli=argparse.ArgumentParser(description=__doc__)
    cmds=cli.add_subparsers(dest='action',required=True)
    scan_cmd=cmds.add_parser('scan')
    scan_cmd.add_argument('root',type=Path)
    scan_cmd.add_argument('out',type=Path)
    check_cmd=cmds.add_parser('check')
    check_cmd.add_argument('folder',type=Path)
    check_cmd.add_argument('profile')
    check_cmd.add_argument('app',type=Path)
    imp=cmds.add_parser('build',help='Extract the four known packages and scan')
    imp.add_argument('downloads',type=Path)
    imp.add_argument('root',type=Path)
    imp.add_argument('out',type=Path)
    graph=cmds.add_parser('trace',help='Trace one packaged executable by inventory path')
    graph.add_argument('folder',type=Path)
    graph.add_argument('profile')
    graph.add_argument('target')
    edit=cmds.add_parser('review',help='Compare an edited launcher against the static baseline')
    edit.add_argument('folder',type=Path)
    edit.add_argument('profile')
    edit.add_argument('member')
    edit.add_argument('edited',type=Path)
    vm=cmds.add_parser('boot',help='Run a bounded, offline Delphi P0867D boot')
    vm.add_argument('variant',choices=['nav','plus'])
    vm.add_argument('mode',choices=['stock','probe','script','j9','hmi'],default='stock',nargs='?')
    vm.add_argument('script',type=Path,nargs='?')
    vm.add_argument('--disk',help='Named QNX4 disk per variant, disposable if omitted')
    vm.add_argument('--display-test',action='store_true',help='Start Delphi Screen before J9 and capture its root buffers')
    args=cli.parse_args()
    check_network()
    if args.action=='boot':
        from boot import boot
        if (args.mode=='script') != (args.script is not None):
            cli.error('Supply a script file only in script mode')
        raise SystemExit(boot(args.variant,args.mode,args.script,args.disk,args.display_test))
    if args.action=='review':
        raise SystemExit(review(args.folder,args.profile,args.member,args.edited,inspect))
    if args.action=='trace':
        raise SystemExit(trace(args.folder,args.profile,args.target))
    if args.action=='build':
        extract(args.downloads,args.root)
    if args.action in ('scan','build'):
        scan(args.root,args.out)
    else:
        raise SystemExit(check(args.folder,args.profile,args.app))
