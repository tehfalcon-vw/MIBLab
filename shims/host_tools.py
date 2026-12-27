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
    # The input plugin removes live.ready on quit, before unmount.
    # Once closing starts only the shutdown deadline applies.
    if stop.exists():
        # An early Nav station change can precede J9's first native
        # persistence batch by 55,000 J5 ticks. Only a deferred quit
        # gets extra time. Never publish a partial profile on timeout.
        radio = (folder/'pq-radio-saving').is_file()
        if time.time()-stop.stat().st_mtime <= (180 if radio else 90):
            return False
        if radio and (folder/'live.ready').exists():
            print('Native radio save timed out. Retaining previous checkpoint.', flush=True)
        else:
            print('Guest shutdown timed out. Retaining previous checkpoint.', flush=True)
        return True
    if time.monotonic()-started > 300 and not all((folder/item).exists() for item in ('live.ready','live.png')):
        print('No interactive display after five minutes. Try restoring default coding.', flush=True)
        return True
    return False
