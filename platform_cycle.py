"""Offline launcher banner cycles on fresh TechniSat and Harman guests."""
import json
from pathlib import Path
import re
import tempfile

from boot import WORK, digest
from cycle import write
from miblab import check_network

PATCHES = Path(__file__).resolve().parent / 'patches'
TS = '/tsd/hmi/runHMI.sh'
MMX = '/eso/hmi/lsd/lsd.sh'
# The TS launcher repeats its separator after J9 exits. Select the opening echo.
FOLLOWING = {TS: b'$J9VM  $VMOPTIONS ', MMX: b'      export BASE_DIR=$MOUNT_DIR/eso/hmi'}
STAGES = ('baseline', 'patched', 'reset')


def load_patch(name, target):
    if not re.fullmatch(r'[a-zA-Z0-9_-]+', name):
        raise ValueError('Use a patch name, not a path')
    path = PATCHES / (name + '.json')
    if path.is_symlink():
        raise ValueError('No symbolic patch links')
    spec = json.loads(path.read_text())
    if (not isinstance(spec, dict) or set(spec) != {'target', 'before', 'after'}
            or spec['target'] != target or target not in FOLLOWING):
        raise ValueError('Expected a banner manifest for ' + target)
    # Permit only plain banner text inside the existing shell double quotes.
    before, after = spec['before'], spec['after']
    if (not all(isinstance(s, str) and re.fullmatch(r'[A-Za-z0-9 ._!=-]+', s)
                for s in (before, after)) or len(before) != len(after) or before == after):
        raise ValueError('Use distinct, equal-length plain ASCII banners')
    return spec


def edit(body, spec, enabled):
    old, new = spec['before'].encode(), spec['after'].encode()
    prefix = b'echo "'
    anchor = prefix + old + b'"\n' + FOLLOWING[spec['target']]
    if body.count(anchor) != 1 or new in body:
        raise ValueError('Missing or ambiguous stock launcher banner')
    pos = body.index(anchor) + len(prefix)
    return (body[:pos] + new + body[pos+len(old):] if enabled else body), pos


def observe(text, spec, enabled):
    expected = spec['after' if enabled else 'before']
    observed = [line for line in text.splitlines() if line in (spec['before'], spec['after'])]
    return dict(expected=expected, observed=observed, verified=observed == [expected])


def stage(folder, label, spec, probe):
    folder.mkdir()
    enabled = label == 'patched'
    record = {}

    def overlay(target, body):
        if record or target != spec['target']:
            raise ValueError('Unexpected or repeated launcher overlay')
        edited, pos = edit(body, spec, enabled)
        record.update(enabled=enabled, manifest=spec, offset=pos,
                      before_sha256=digest(body), after_sha256=digest(edited))
        write(folder/'overlay.json', record)
        return edited

    check_network()
    rc = probe(result=folder, overlay=overlay)
    if not record:
        raise ValueError('Launcher was not staged')
    summary = json.loads((folder/'summary.json').read_text())
    evidence = observe((folder/'console.txt').read_text(errors='replace'), spec, enabled)
    return dict(**record, **evidence, ui_verified=summary.get('ui_verified',False),
                interaction_verified=summary.get('round_trip',False) or bool(summary.get('visual',{}).get('return')),
                original=summary['original'], guest=summary['guest'],
                checks=summary['checks'], probe_ok=rc == 0 and bool(summary['checks'])
                and all(summary['checks'].values()) and summary['network'] == 'denied')


def evaluate(stages):
    base, changed, reset = [stages[label] for label in STAGES]
    original = base['before_sha256']
    stable = all(stage['original'] == base['original'] and stage['before_sha256'] == original
                 for stage in stages.values())
    reversible = (base['after_sha256'] == reset['after_sha256'] == original
                  and changed['after_sha256'] != original
                  and base['guest'] == reset['guest'] != changed['guest'])
    markers = all(stage['verified'] for stage in stages.values())
    probes = all(stage['probe_ok'] for stage in stages.values())
    visually_checked = all(s.get('ui_verified') and s.get('interaction_verified') for s in stages.values())
    return dict(visual_cycle=visually_checked, stable_inputs=stable, reversible=reversible, markers=markers, probes=probes,
                passed=stable and reversible and markers and probes)


def run(platform, variant, patch=None):
    check_network()
    if platform == 'technisat' and variant in ('plus', 'nav'):
        from technisat import probe
        target, default, options = TS, 'ts-banner', {'hmi_mode': True}
    elif platform == 'harman' and variant == 'mmx':
        from harman import probe
        target, default, options = MMX, 'mmx-banner', {}
    else:
        raise ValueError('Expected TechniSat plus/nav or Harman mmx')
    name = default if patch is None else patch
    spec = load_patch(name, target)
    cache = WORK.parent / platform
    cache.mkdir(mode=0o700, parents=True, exist_ok=True)
    folder = Path(tempfile.mkdtemp(dir=cache, prefix=variant+'-cycle-'))
    print('Cycle evidence', folder, flush=True)
    stages = {}
    for label in STAGES:
        stages[label] = stage(folder/label, label, spec,
                              lambda **kwargs: probe(variant, **options, **kwargs))
        print(label, 'observed', stages[label]['observed'], flush=True)
    result = evaluate(stages)
    write(folder/'cycle.json', dict(platform=platform, variant=variant, patch=name,
                                    stages=stages, **result))
    from review import render
    print('Review',render(folder))
    print('Launcher cycle', result, 'Evidence', folder)
    return int(not result['passed'])
