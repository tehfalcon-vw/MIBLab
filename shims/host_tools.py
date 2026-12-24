"""Resolve tools relative to the installed local app, or use CLI defaults."""
from pathlib import Path

resources = Path(__file__).resolve().parents[2]
runtime = resources / 'Runtime'
bundled = resources.name == 'Resources' and runtime.is_dir()
seven = str(runtime / 'bin/7zz') if bundled else '/opt/homebrew/bin/7zz'
qemu = str(runtime / 'bin/qemu-system-arm') if bundled else '/opt/homebrew/bin/qemu-system-arm'
lzo = str(runtime / 'lib/liblzo2.dylib') if bundled else '/opt/homebrew/opt/lzo/lib/liblzo2.dylib'


def firmware(name):
    import os
    if bundled:
        return resources/'Firmware'/name
    return Path(os.environ.get('MIBLAB_ARCHIVES', Path.home()/'Downloads')) / name


def session_expired(folder, started):
    """Bound failed app boots and stuck shutdowns, never healthy live sessions."""
    if not bundled:
        return False
    import time
    stop = folder/'closing'
    # The input plugin removes live.ready on quit, before QNX4 is flushed.
    # Once closing starts only the shutdown deadline applies.
    if stop.exists():
        if time.time()-stop.stat().st_mtime <= 90:
            return False
        print('Guest shutdown timed out. Retaining previous checkpoint.', flush=True)
        return True
    if time.monotonic()-started > 300 and not all((folder/item).exists() for item in ('live.ready','live.png')):
        print('No interactive display after five minutes. Try restoring default coding.', flush=True)
        return True
    return False
