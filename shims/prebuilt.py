"""Guest-only compiler outputs shared by source and packaged launches."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parent
JAVA = ('LabCheck', 'TechnisatFrame', 'TechnisatDsi', 'DelphiVehicle', 'VwComfort',
        'DiagnosticBridge', 'TouchBridge', 'GemStore', 'SwdlPreview',
        'MmxStartup', 'AudiStartup')


def read(key):
    """A packaged backend must never silently fall back to a local toolchain."""
    prefix = os.environ.get('MIBLAB_PREBUILT')
    if prefix is None:
        return None
    root = Path(prefix)
    index = json.loads((root / 'guest.json').read_text())
    if key not in index:
        raise ValueError('Missing prebuilt guest artifact ' + key)
    data = (root / key).read_bytes()
    if hashlib.sha256(data).hexdigest() != index[key]:
        raise ValueError('Changed prebuilt guest artifact ' + key)
    return data


def java(*names):
    """Return class bytes in the J9 Foundation 1.1 classfile format."""
    if not names or any(name not in JAVA for name in names):
        raise ValueError('Unknown guest class')
    if 'MIBLAB_PREBUILT' in os.environ:
        return {name: read('java/' + name + '.class') for name in names}
    with tempfile.TemporaryDirectory() as tmp:
        directory = Path(tmp)
        sources = {}
        for name in names:
            if name == 'TechnisatFrame':
                name = 'LabCheck'
            if name == 'MmxStartup':
                path = directory / 'MmxStartup.java'
                path.write_bytes((ROOT / 'mmx_startup.java').read_bytes())
            else:
                path = ROOT / 'guest' / (name + '.java')
            sources[name] = path
        subprocess.run(['/opt/homebrew/opt/openjdk@21/bin/javac', '--release', '8',
                        '-Xlint:-options', '-g:none', '-d', directory, *sources.values()], check=True)
        classes = {}
        for path in sorted(directory.glob('*.class')):
            if path.stem not in JAVA:
                raise ValueError('Unexpected extra J9 class ' + path.name)
            body = path.read_bytes()
            if body[:8] != bytes.fromhex('cafebabe00000034') or b'StringBuilder' in body:
                raise ValueError('Incompatible J9 class ' + path.name)
            classes[path.stem] = body[:6] + bytes([0, 48]) + body[8:]
        return {name: classes[name] for name in names}
