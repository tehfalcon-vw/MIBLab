"""File-based input and local viewer for the QNX J9 adapters."""
import atexit
import os
from pathlib import Path
import subprocess
import tempfile

from .capture import publish

ROOT = Path(__file__).resolve().parents[2]
_sessions = {}


def enabled():
    return os.environ.get('MIBLAB_LIVE') == '1'


def touch_class(folder, name='TouchBridge'):
    from shims import prebuilt
    return folder+'/'+name+'.class',prebuilt.java(name)[name],''


def guest(audi=False):
    if not enabled():
        return []
    from storage import guest_client
    base = ROOT/'shims/guest'
    with tempfile.TemporaryDirectory() as tmp:
        client = guest_client(Path(tmp),base,'labkey')
    bridge=[] if audi else [touch_class('j9' if os.environ.get('MIBLAB_TS_GL')=='1' else 'labgl')]
    if not audi and os.environ.get('MIBLAB_TS_GL') != '1':
        bridge.append(touch_class('labgl','DelphiVehicle'))
        bridge.append(touch_class('labgl','VwComfort'))
    bridge.append(touch_class('j9' if os.environ.get('MIBLAB_TS_GL')=='1' else 'labgl', 'GemStore'))
    bridge.append(touch_class('j9' if os.environ.get('MIBLAB_TS_GL')=='1' else 'labgl', 'SwdlPreview'))
    return bridge+[
            ('labgl/labkey', client, ''),
            ('labgl/manual.sh', (base/'manual.sh').read_bytes(), '')]


def viewer(folder, platform):
    exe = folder/'MIBLab'
    subprocess.run(['/usr/bin/swiftc',ROOT/'scripts/Viewer.swift','-o',exe],check=True)
    return subprocess.Popen([exe,folder,platform])


def stop(child):
    if child is not None and child.poll() is None:
        child.terminate()
        child.wait(timeout=5)


def tick(result):
    if not enabled():
        return
    folder=Path(result)
    if folder not in _sessions:
        if os.environ.get('MIBLAB_WINDOW') == '1':
            child=viewer(folder,os.environ.get('MIBLAB_PLATFORM','Delphi'))
            atexit.register(stop,child)
        _sessions[folder]=None
    _sessions[folder]=publish(folder,_sessions[folder])
