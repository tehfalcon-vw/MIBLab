#!/usr/bin/env python3
"""Recheck extended P0478T band-cycle runs and create a self-contained local report."""
import argparse
import base64
import contextlib
from html import escape
import io
import json
import os
from pathlib import Path
import re
import runpy
import sys
import tempfile

SUITE = runpy.run_path(str(Path(__file__).with_name('test-pq-audio.py')))
LABEL = {'nav': 'Nav', 'plus': 'Plus'}
TASKS = ('AudioOut', 'AudioAmpOut', 'AudioMost')


def sample_cadence(board):
    """Measure completed waits per CH36 frame after all three tasks start."""
    samples = [r for r in SUITE['CHECKER']['timing_samples'](board) if min(r[3:6]) > 0]
    if len(samples) < 2:
        raise ValueError('Missing steady-state DSP samples')
    counts = {}
    for i, task in enumerate(TASKS, 3):
        completed = samples[-1][i] - samples[0][i]
        if completed <= 0:
            raise ValueError(f'No steady-state {task} completions')
        counts[task] = completed
    return samples[-1][0] - samples[0][0], counts


def verify_commands(board, restored, sweeps):
    """Match ordered DSI requests to foreground commands, allowing HD repeats."""
    sequence = ([('selectStation', 'AM', 1170)] if restored else [
        ('selectStation', 'FM', 8830), ('selectStation', 'AM', 540),
        ('selectFrequency', 'AM', 1170)])
    sequence += [('selectStation', 'FM', 8830), ('selectStation', 'AM', 1170)] * sweeps
    pending = False
    index = 0
    for method, khz, band, tune in re.findall(
            r'PQ DSI AMFM (selectStation|selectFrequency) kHz=(\d+) tick=\d+\b'
            r'|PQ tuner 0x63 (FM|AM) tune=(\d+)\b', board):
        if index == len(sequence):
            if (method and khz != '1170') or (tune and (band, tune) != ('AM', '1170')):
                return False
            continue
        request, target, value = sequence[index]
        if method:
            pending = method == request and int(khz) == value * (10 if target == 'FM' else 1)
        elif pending and band == target and int(tune) == value:
            pending = False
            index += 1
    return index == len(sequence)


def captures(folder, variant, restored, sweeps, overlaps=()):
    menu = SUITE['MENU_ART'][variant]
    tuned, fm = SUITE['TUNED'], SUITE['FM_883']
    frames = [('resumed', '1170 AM before input', tuned)] if restored else []
    frames.append(('menu', 'Menu', menu))
    if not restored:
        frames += [('fm', '88.3 FM', fm), ('am', '540 AM', {SUITE['AM_540']}),
                   ('scale', 'Manual tuning from 540 AM', {SUITE['am_scale'](folder)[0]})]
    frames.append(('1170', '1170 AM after opening Radio' if restored else '1170 AM', tuned))
    for i, ticks in enumerate(overlaps, 1):
        frames += [(f'overlap-fm-{i}', f'88.3 FM · attempt {i} · {ticks} ms overlapping', fm),
                   (f'overlap-am-{i}', f'1170 AM · return {i}', tuned)]
    for i in range(1, sweeps+1):
        suffix = '' if i == 1 else f'-{i}'
        frames.append(('cycle-fm'+suffix, f'88.3 FM during scan {i}', fm))
        if i == 1 and (folder/'audio-held-fm.png').exists():
            frames.append(('held-fm', '88.3 FM after full background FM coverage', fm))
        frames.append(('cycle-am'+suffix, f'1170 AM during scan {i}', tuned))
    frames += [('retained', '1170 AM after scan', tuned), ('return', 'Return to menu', menu)]
    images = []
    for name, title, expected in frames:
        data = (folder/f'audio-{name}.png').read_bytes()
        region = 'menu_tiles' if name in ('menu', 'return') else 'fm_controls'
        if SUITE['live_regions'](data).get(region) not in expected:
            raise ValueError(f'{folder.name} unexpected pixels in {name}')
        images.append((title, base64.b64encode(data).decode('ascii')))
    return images


def inspect(root, variant, restored, sweeps):
    boot = 'restore' if restored else 'cold'
    log = (root/f'{variant}-{boot}.log').read_text(errors='replace')
    paths = re.findall(r'^Evidence (.+)$', log, re.M)
    if len(paths) != 1:
        raise ValueError(f'Expected one {variant} {boot} run')
    folder = Path(paths[0]).resolve()
    if folder.parent != root/variant/'technisat' or not folder.name.startswith(variant+'-'):
        raise ValueError(f'Unexpected evidence path for {variant} {boot}')
    saved = json.loads((folder/'audio-check.json').read_text())
    with contextlib.redirect_stdout(io.StringIO()):
        errors = SUITE['CHECKER']['check'](
            folder, factory=True, native_audio=True, extended=True, sweeps=sweeps,
            radio_cycle=not restored, expect_am=1170, expect_restored_am=1170 if restored else None)
    board = (folder/'j5.log').read_bytes()
    errors += SUITE['save_proof_errors'](board.decode(errors='replace'), log)
    overlaps = SUITE['overlap_evidence'](folder, board)
    cycles = sweeps + len(overlaps)
    if not verify_commands(board.decode(errors='replace'), restored, cycles):
        errors.append('incomplete DSI to tuner sequence')
    if 'J5 startup fallback' in log or b'MIBLAB-QNX6-TEST' not in (folder/'console.txt').read_bytes():
        errors.append('readiness or QNX6 patch failure')
    record = SUITE['audio_record'](folder, restored, errors)
    if 'board.dylib J5e.Radio FM timing' in (folder/'shims.json').read_text():
        if record.get('fm_foreground', {}).get('completions', 0) < cycles + int(not restored):
            errors.append('missing timing evidence for a foreground FM change')
    if (root/'audio-build.json').exists() and record != saved:
        errors.append('incomplete or altered audio record')
    if saved.get('errors') or any(record.get(k) != v for k, v in saved.items()):
        errors.append('failed or changed original run record')
    rate = re.search(r'J5 M3 ticks=(\d+) wall=([\d.]+)s rate=([\d.]+)x', log)
    # The host reports elapsed ticks since its first observation. M3
    # reports an absolute sample every 100 ticks, including shutdown.
    if not rate or abs(int(rate[1]) - record['ticks']) >= 100:
        errors.append('missing or mismatched clock sample')
    if errors:
        raise ValueError(f'{folder.name} ' + ', '.join(errors))
    return dict(record, variant=variant, name=folder.name, ticks=int(rate[1]),
                cadence=sample_cadence(board.decode(errors='replace')),
                seconds=float(rate[2]), rate=float(rate[3]), frames=captures(folder, variant, restored, sweeps, overlaps))


def confirm_build(roots, sweeps, app=None):
    """Do not aggregate runs across builds, settings or incomplete test invocations."""
    manifests = [p/'audio-build.json' for p in roots]
    if app is None and not any(m.exists() for m in manifests):
        return None  # Earlier runs have no file manifest.
    build = json.loads(manifests[0].read_text())
    if build['sweeps'] != sweeps or not build['extended'] or not build['band_cycle']:
        raise ValueError('Run settings differ from the requested extended band cycles')
    for m in manifests:
        finished = json.loads(m.with_name('audio-finished.json').read_text())
        if json.loads(m.read_text()) != build or finished != dict(build, passed=True):
            raise ValueError('Incomplete test or different app, firmware or test settings')
    if app and build['files'] != SUITE['build_files'](app/'Contents/Resources'):
        raise ValueError('Selected app differs from the tested build')
    return build


def gather(roots, sweeps, build=None):
    runs = []
    for variant in LABEL:
        found = [p for p in roots if (p/f'{variant}-cold.log').is_file()]
        if len(found) != 1:
            raise ValueError(f'Expected exactly one root for {variant}')
        for restored in (False, True):
            session = inspect(found[0], variant, restored, sweeps)
            if build and bool(session.get('overlap_ticks')) != build['overlap']:
                raise ValueError(f'Missing or unexpected overlap evidence for {variant}')
            if build and bool(session.get('fm_held_channels')) != bool(build.get('hold_fm')):
                raise ValueError(f'Missing or unexpected fixed-station evidence for {variant}')
            runs.append(session)
    return runs


def gather_all(roots, sweeps, app=None):
    """Require independent default boots of the same build for all three tests."""
    modes = {(False, False): ('Endurance', sweeps),
             (False, True): ('Fixed FM', 1),
             (True, False): ('Overlap', 1)}
    groups = {key: [] for key in modes}
    for root in roots:
        record = json.loads((root/'audio-build.json').read_text())
        mode = record['overlap'], record.get('hold_fm', False)
        if mode not in groups or record['opt_in']:
            raise ValueError('Expected separate band-cycle tests with the desktop defaults')
        groups[mode].append(root)
    manifests = []
    for key, (label, count) in modes.items():
        if not groups[key]:
            raise ValueError(f'Missing {label} evidence')
        build = confirm_build(groups[key], count, app if not manifests else None)
        if manifests and build['files'] != manifests[0]['files']:
            raise ValueError('Different application or firmware across the three tests')
        manifests.append(build)
    sessions = []
    seen = set()
    for (key, (label, count)), build in zip(modes.items(), manifests):
        for session in gather(groups[key], count, build):
            if session['name'] in seen:
                raise ValueError('Repeated guest session across tests')
            seen.add(session['name'])
            sessions.append(dict(session, test=label))
    return sessions, dict(files=manifests[0]['files'], opt_in=False)


def appkit_launches(home, build, count):
    """Resolve one independent guest for each launch in a single Swift session."""
    if json.loads((home/'build.json').read_text()) != build['files']:
        raise ValueError('AppKit test used a different application or firmware')
    launches = re.findall(r'^Launch (.+)$', (home/'app.log').read_text(), re.M)
    if len(launches) != count or len(set(launches)) != count:
        raise ValueError(f'Expected {count} independent AppKit launches')
    seen = set()
    variants = set()
    for path in launches:
        log = Path(path).resolve()
        if log.parent != home/'.miblab-desktop/logs':
            raise ValueError('Unexpected AppKit log location')
        locations = re.findall(r'^Evidence (.+)$', log.read_text(errors='replace'), re.M)
        if len(locations) != 1:
            raise ValueError('Expected one guest per AppKit launch')
        folder = Path(locations[0]).resolve()
        variant = folder.name.split('-')[0]
        if variant not in LABEL or folder.parent != home/'.miblab-desktop/work/technisat':
            raise ValueError('Unexpected AppKit session')
        variants.add(variant)
        if folder in seen or len(variants) != 1:
            raise ValueError('Unrelated or repeated AppKit session')
        seen.add(folder)
        saved = json.loads((folder/'swift-check.json').read_text())
        yield folder, log, variant, saved


def station_frame(folder, name, expected):
    frame = (folder/f'swift-{name}.png').read_bytes()
    region = SUITE['live_regions'](frame).get('fm_controls')
    guest = SUITE['live_regions']((folder/f'audio-{name}.png').read_bytes())
    if region not in expected or region != guest.get('fm_controls'):
        raise ValueError(f'{folder.name} AppKit and guest station pixels disagree')
    return base64.b64encode(frame).decode('ascii')


def inspect_restart(home, build, appkit):
    """Re-open an offscreen AppKit cold boot and early Restart from the same application."""
    sessions = []
    for restored, (folder, log, variant, saved) in enumerate(appkit_launches(home, build, 2)):
        fm = saved['expected_khz'] == 99700
        with contextlib.redirect_stdout(io.StringIO()):
            row = appkit['view_record'](folder, log, home, bool(restored), True, fm, saved.get('extended', False))
        if row != saved or row['errors']:
            raise ValueError(f'Failed or changed AppKit evidence in {folder.name}')
        if sessions and sessions[0]['expected_khz'] != row['expected_khz']:
            raise ValueError('Station changed during early Restart')
        name = ('fm-restored' if restored else 'fm-selected') if fm else ('resumed' if restored else '1170')
        expected = appkit['FM_997'] if fm else SUITE['TUNED']
        sessions.append(dict(row, variant=variant, name=folder.name, image=station_frame(folder, name, expected)))
    return sessions


def early_restarts(homes, build):
    if not homes:
        return []
    if not build or build['opt_in']:
        raise ValueError('Early Restart requires desktop defaults and a verified build')
    appkit = runpy.run_path(str(Path(__file__).with_name('test-pq-appkit.py')))
    pairs = [inspect_restart(home.resolve(), build, appkit) for home in homes]
    expected = {(v, f) for v in LABEL for f in (1170, 99700)}
    if len(pairs) != 4 or {(a['variant'], a['expected_khz']) for a, _ in pairs} != expected:
        raise ValueError('Expected AM and FM early restarts for both Nav and Plus')
    return pairs


def inspect_memory(home, build, appkit):
    """Replay all five handoffs, including the first four superseded disks."""
    sessions = []
    steps = appkit['MEMORY_STEPS']
    names = ('fm-selected', '1170', 'recalled-fm', 'recalled-am', 'resumed')
    messages = (home/'app.log').read_text()
    for i, (folder, log, variant, saved) in enumerate(appkit_launches(home, build, len(steps))):
        disk = folder.parent/'profiles'/variant/'desktop.qnx6'
        fs = json.loads((folder/'summary.json').read_text())['filesystem']
        if fs['path'] != str(disk) or fs['resumed'] != bool(i):
            raise ValueError('Station memory must use one fresh profile and four restarts')
        if i in (2, 3):
            launch = messages.partition(f'Launch {log}\n')[2].partition('\nLaunch ')[0]
            presses = re.findall(r'^Mouse (.+)$', launch, re.M)
            y = 305 if i == 2 else 365
            if presses != ['T0062043500620435', f'T0055{y:04d}0055{y:04d}']:
                raise ValueError('Band recall must use only the band button and the band selection')
        final = i == len(steps) - 1
        fm = steps[i][-1][1] == 99700
        with contextlib.redirect_stdout(io.StringIO()):
            row = appkit['view_record'](folder, log, home, bool(i), not final, fm,
                                        final and saved.get('extended', False), step=i, archived=not final)
        if row != saved or row['errors']:
            raise ValueError(f'Failed or changed station memory evidence in {folder.name}')
        if i:
            on_fm = steps[i][0][1] == 99700
            station_frame(folder, 'fm-restored' if on_fm else 'resumed',
                          appkit['FM_997'] if on_fm else SUITE['TUNED'])
        image = station_frame(folder, names[i], appkit['FM_997'] if fm else SUITE['TUNED'])
        sessions.append(dict(row, variant=variant, image=image))
    return sessions


def station_memory(homes, build):
    if not homes:
        return []
    if not build or build['opt_in']:
        raise ValueError('Station memory requires desktop defaults and a verified build')
    appkit = runpy.run_path(str(Path(__file__).with_name('test-pq-appkit.py')))
    runs = [inspect_memory(home.resolve(), build, appkit) for home in homes]
    if len(runs) != 2 or {rows[0]['variant'] for rows in runs} != set(LABEL):
        raise ValueError('Expected five boots each of Nav and Plus')
    return runs


def memory_section(runs):
    if not runs:
        return ''
    count = sum(row['accepted'] for run in runs for row in run)
    pages = [f'<section id="memory"><h2>Station memory across five boots</h2>'
             f'<p>Each unit used one QNX6 profile. The first two boots set the stations. '
             f'Boots three and four used Band without moving the tuning scale. '
             f'The last boot restored AM before any input. All ten saved disks agree with '
             f'the displayed stations and the tuner commands. These runs add {count:,} accepted '
             f'watchdog replies to the separate tests above.</p><div class="images">']
    stages = ('Select 99.7 FM', 'Select 1170 AM', 'Recall 99.7 FM', 'Recall 1170 AM', 'Restore 1170 AM')
    for i, stage in enumerate(stages):
        for run in runs:
            row = run[i]
            title = f"{LABEL[row['variant']]} · Boot {i+1} · {stage}"
            pages.append(f"""<figure><img loading="lazy" alt="{title}" src="data:image/png;base64,{row['image']}">
                         <figcaption>{title} · {row['accepted']} watchdog replies</figcaption></figure>""")
    return ''.join(pages) + '</div></section>'


def restart_section(pairs):
    if not pairs:
        return ''
    count = sum(r['accepted'] for pair in pairs for r in pair)
    captures = sum(len(r['swift_captures']) for pair in pairs for r in pair)
    pages = [f'<section id="restart"><h2>Early Restart from the desktop</h2>'
             f'<p>Eight additional boots used the Swift desktop view with no test patch. '
             f'The test selected a station with the mouse and requested Restart immediately. '
             f'The guest saved the station on every run. All {count:,} watchdog replies were accepted. '
             f'The images below come from {captures} checked AppKit captures. '
             'The totals above cover the extended tests separately.</p><div class="images">']
    for before, after in pairs:
        for row, stage in ((before, 'Selected with the mouse'), (after, 'After Restart, before input')):
            station = '99.7 FM' if row['expected_khz'] == 99700 else '1170 AM'
            title = f"{LABEL[row['variant']]} · {station} · {stage}"
            pages.append(f"""<figure><img loading="lazy" alt="{title}" src="data:image/png;base64,{row['image']}">
                         <figcaption>{title} · {row['accepted']} watchdog replies</figcaption></figure>""")
    return ''.join(pages) + '</div></section>'


def session_title(run):
    prefix = run['test'] + ' · ' if 'test' in run else ''
    return prefix + LABEL[run['variant']] + (' · restart' if run['boot'] == 'restore' else ' · cold boot')


STYLE = """
*{box-sizing:border-box}html{color-scheme:light;scroll-padding:24px}
body{margin:0 auto;padding:36px 5vw 72px;max-width:1260px;font:16px/1.48 -apple-system,BlinkMacSystemFont,Arial,sans-serif;background:#f4f6fa;color:#17243a}
header{border-top:4px solid #184cbe;padding:22px 0 12px}
h1,h2,p,figure{margin:0}h1{font-size:clamp(32px,5vw,54px);letter-spacing:-1.6px;line-height:1.1;margin:10px 0 14px}
h2{font-size:21px;margin-bottom:12px}small{color:#126449;font-weight:700;letter-spacing:1.6px}
p,figcaption{color:#4e5d72}p{max-width:88ch}a{color:#1647ab}section{padding:20px 0}
nav{display:flex;gap:10px 22px;flex-wrap:wrap;margin:12px 0 8px}nav a{text-underline-offset:3px}
.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(220px,100%),1fr));gap:12px}
.grid div{background:white;padding:16px;border-bottom:3px solid #168264;border-radius:7px}
strong{display:block;font-variant-numeric:tabular-nums;font-size:27px}table{width:100%;border-collapse:collapse;font-variant-numeric:tabular-nums}
th,td{padding:11px 10px;border-bottom:1px solid #dce2ed;text-align:right;white-space:nowrap}
th:first-child,td:first-child{text-align:left}th{font-size:14px;color:#4e5d72}td{background:white}
.scroll{overflow-x:auto;margin:10px 0 16px}meter{width:min(36vw,460px);accent-color:#14805e}
details{padding:16px 0;border-top:1px solid #ccd5e2}
summary{font-size:18px;font-weight:650;cursor:pointer}summary::marker{color:#1647ab}
.images{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(360px,100%),1fr));gap:20px 16px;margin-top:16px}
img{display:block;width:100%;border-radius:6px;aspect-ratio:5/3}figcaption{margin:5px 0}
footer{margin-top:26px}code{font-size:13px}details p{margin:8px 0}
@media print{body{padding:0;font-size:12px}figure{break-inside:avoid}.images{grid-template-columns:1fr 1fr}td,th{padding:4px}}
"""


def render(runs, build=None, restarts=(), memory=()):
    def total(field):
        return sum(r[field] for r in runs)
    def count(task):
        return sum(r['semaphores'][task]['waits'] for r in runs)
    waits = sum(map(count, TASKS))
    host_seconds = total('seconds')
    j5_rate = total('ticks') / (1000 * host_seconds)
    audio_seconds = total('ch36_frames') / 48000
    images = sum(len(r['frames']) for r in runs)
    slowest = max(r['semaphores'][t]['max_us'] for r in runs for t in TASKS)
    desktop_link = '<a href="#restart">Early Restart</a>' if restarts else ''
    if memory:
        desktop_link += '<a href="#memory">Station memory</a>'
    summary = f'Longest DSP wait {slowest / 1000:.3f} ms of 15 ms.'
    if all('fm_background' in r for r in runs):
        scan_count = sum(r['fm_background']['completions'] for r in runs)
        scan_max = max(r['fm_background']['max_ticks'] for r in runs)
        summary += f' The longest of {scan_count:,} background FM tunes took {scan_max} of 200 J5 ms.'
    if all('audio_client' in r for r in runs):
        queries = sum(r['audio_client']['requests'] for r in runs)
        maximum = max(r['audio_client']['max_ticks'] for r in runs)
        summary += f' The slowest of {queries:,} AudioClient requests took {maximum} of 1,000 J5 ms.'
    peak = max(r['longest_host_interval_ms'] for r in runs)
    retries = sum(len(r['audio_client_retries']) for r in runs)
    pages = [f"""<!doctype html><html lang="en"><meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; img-src data:">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>MIBLab · P0478T audio validation</title><style>{STYLE}</style>
<header><small>MIBLAB &nbsp; / &nbsp; TECHNISAT-PQ &nbsp; / &nbsp; P0478T</small>
<h1>Native audio validation</h1>
<p>Nav and Plus passed cold boot and restart. The test checked each live display against the J5 tuner commands, then switched bands during background scanning.</p></header>
<section class="grid">
<div><strong>{total('accepted'):,} / {total('responses'):,}</strong>Watchdog replies accepted</div>
<div><strong>{total('ccnt_total'):,}</strong>CCNT timeouts</div>
<div><strong>{waits:,}</strong>Waits below 15 ms</div>
<div><strong>{total('sweeps'):,}</strong>Full FM and AM sweeps</div></section>
<p>{summary}</p>
<nav aria-label="Report sections"><a href="#boots">Sessions</a><a href="#saved">Restored stations</a>
{desktop_link}<a href="#audio">DSP timing</a><a href="#frames">Live captures ({images})</a></nav>
<section id="boots"><h2>{len(runs)} guest sessions</h2><div class="scroll"><table>
<tr><th>Session</th><th>Host time</th><th>J5 rate</th><th>Watchdog</th><th>CH36 frames</th><th>Tuner waits</th><th>FM / AM passes</th></tr>"""]
    details = []
    resumed = []
    for r in runs:
        title = session_title(r)
        mins, sec = divmod(round(r['seconds']), 60)
        pages.append(f"""<tr><td>{title}</td><td>{mins}m {sec:02d}s</td><td>{r['rate']:.3f}×</td>
<td>{r['accepted']} / {r['responses']}</td><td>{r['ch36_frames']:,}</td>
<td>{r['tuner_waits']:,}</td><td>{r['fm_passes']} / {r['sweeps']}</td></tr>""")
        details.append(f"""<details><summary>{title}</summary>
<p>Evidence <code>{escape(r['name'])}</code> · {r['ticks']:,} J5 ticks · {r['tsch']} DSP low-word wraps</p><div class="images">""")
        for index, (label, encoded) in enumerate(r['frames']):
            before_input = r['boot'] == 'restore' and index == 0
            section = resumed if before_input else details
            caption = f'{title} · {label}' if before_input else label
            section.append(f'<figure><img alt="{title} {label}" src="data:image/png;base64,{encoded}"><figcaption>{caption}</figcaption></figure>')
        details.append('</div></details>')
    pages.append(f"""</table></div>
<p>All {total('timer_sets'):,} guest timer sets were observed. The longest host interval was {peak/1000:.3f} s.
There were {total('timer_expirations')} expirations, {total('tuner_timeouts')} tuner timeouts and {total('tune_errors')} tune errors.
AudioClient retried {retries} commands. No command exhausted its retries.</p></section>""")
    pages.append('<section id="saved"><h2>Saved station before input</h2><div class="images">'
                 + ''.join(resumed) + '</div><p>Both profiles loaded 1170 AM and the test startup hook after a QNX6 restart. '
                 'The original HMI requested the station and the foreground receiver tuned it.</p></section>')
    if all('amp_start_errors' in r and 'amp_end_errors' in r for r in runs):
        pages.append(f"<p>The amplifier reported {total('amp_start_errors') + total('amp_end_errors')} "
                     f"buffer mismatches. EDMA serviced {total('edma_dummy'):,} zero-byte events.</p>")
    pages.append(restart_section(restarts))
    pages.append(memory_section(memory))
    if all('intc' in r for r in runs):
        irq = {k: sum(r['intc'][k] for r in runs) for k in ('claims','spurious','late_release')}
        guard = ''
        if all('masked' in r['intc'] for r in runs):
            counts = {k: sum(r['intc'][k] for r in runs) for k in ('masked', 'nested', 'retired')}
            guard = (f"The A8 claimed {counts['masked']:,} masked interrupts and "
                     f"{counts['nested']:,} vectors before the previous acknowledgement. "
                     f"The controller retired {counts['retired']:,} late vectors.")
        if all('entries' in r['intc'] for r in runs):
            blocks = sum(r['intc']['refused'] for r in runs)
            guard += f" The controller blocked {blocks:,} pending requests at interrupt entry before QNX could claim them."
        pages.append(f"""<section><h2>A8 interrupt delivery</h2><p>The A8 claimed {irq['claims']:,}
                     valid vectors and read {irq['spurious']:,} spurious vectors. The line remained
                     asserted at the end of the short host release wait {irq['late_release']:,} times.
                     {guard} The tuner and watchdog counters measure guest timeouts separately.</p></section>""")
    if all('fm_background' in r and 'fm_foreground' in r for r in runs):
        pages.append('<section><h2>FM tuning during background scans</h2><div class="scroll"><table>'
                     '<tr><th>Session</th><th>Scan tunes</th><th>Longest scan tune</th>'
                     '<th>Foreground tunes</th><th>Longest foreground tune</th></tr>')
        for r in runs:
            label = session_title(r)
            row = [f'<tr><td>{label}</td>']
            for path in ('fm_background', 'fm_foreground'):
                timing = r[path]
                row.append(f"<td>{timing['completions']:,}</td><td>{timing['max_ticks']} ms</td>")
            pages.append(''.join(row) + '</tr>')
        pages.append('</table></div><p>Measured in J5 time from the mute request to the new quality result. '
                     'The firmware uses a 200 ms FM tune timer. The test checks its error handler and '
                     'matches each tune to one quality result on the same receiver. '
                     'The initial 107.9 MHz command on entry to FM configures the receiver. '
                     'Later visits to 107.9 count as scan tunes.</p></section>')
    fixed = [r for r in runs if r.get('fm_held_channels')]
    if fixed:
        pages.append('<section><h2>Holding 88.3 FM through a background scan</h2>'
                     '<p>The foreground tuner stayed on 88.3 FM while the background tuner visited '
                     'every other FM frequency. The test confirmed the screen before switching back to 1170 AM. '
                     'A change of station resets the coverage count.</p><div class="scroll"><table>'
                     '<tr><th>Session</th><th>Distinct background FM channels</th></tr>')
        for r in fixed:
            label = session_title(r)
            pages.append(f"<tr><td>{label}</td><td>{r['fm_held_channels']}</td></tr>")
        pages.append('</table></div></section>')
    if any('overlap_ticks' in r for r in runs):
        pages.append('<section><h2>Concurrent receiver test</h2><div class="scroll"><table>'
                     '<tr><th>Session</th><th>Band cycles</th><th>Simultaneous tunes</th>'
                     '<th>Longest overlap</th></tr>')
        for r in runs:
            ticks = r.get('overlap_ticks')
            if ticks:
                label = session_title(r)
                pages.append(f'<tr><td>{label}</td><td>{len(ticks)}</td>'
                             f'<td>{sum(t > 0 for t in ticks)}</td><td>{max(ticks)} ms</td></tr>')
        pages.append('</table></div><p>Each extra cycle switched from 1170 AM to 88.3 FM and back. '
                     'Simultaneous tunes count only where both FM workers were active for at least one J5 tick. '
                     'The ordinary sweep checks are separate.</p></section>')
    pages.append("""<section id="audio"><h2>DSP semaphore waits</h2><div class="scroll"><table>
<tr><th>Task</th><th>Completed</th><th>CH36 frames per wait</th><th>Longest wait</th><th>Portion of 15 ms deadline</th></tr>""")
    for task in TASKS:
        frames = sum(r['cadence'][0] for r in runs)
        ratio = frames / sum(r['cadence'][1][task] for r in runs)
        longest = max(r['semaphores'][task]['max_us'] for r in runs)
        pages.append(f'<tr><td>{task}</td><td>{count(task):,}</td><td>{ratio:.3f}</td><td>{longest/1000:.3f} ms</td>'
                     f'<td><meter min="0" max="15000" value="{longest}">{longest/150:.1f}%</meter></td></tr>')
    pages.append(f"""</table></div><p>Counts and longest waits include startup. The frame averages use the first sample with all three tasks active through shutdown. At 48 kHz, 48 frames take 1 ms of DSP time and 384 frames take 8 ms. The J5 clock averaged {j5_rate:.3f}× real time.</p>
<p>Across all sessions the DSP transferred {total('ch36_frames'):,} channel 36 frames, equivalent to {audio_seconds:.1f} seconds at 48 kHz. The sessions used {host_seconds/60:.1f} host minutes in total, including startup. Concurrent sessions count separately.</p>
<p>The virtual audio ports carry silence. The test covers firmware behavior without live RF reception or speaker output.</p></section>
<section id="frames"><h2>Live captures</h2><p>Checked {images} live frames, including the saved stations above. Open a session to inspect the menu and radio controls.</p></section>""")
    if build:
        mode = 'Explicit opt-in' if build['opt_in'] else 'Desktop defaults'
        details.append(f'<details><summary>{mode} · file checksums</summary>'
                       '<div class="scroll"><table><tr><th>File</th><th>SHA-256</th></tr>')
        for name, digest in build['files'].items():
            details.append(f'<tr><td>{escape(name)}</td><td><code>{escape(digest)}</code></td></tr>')
        details.append('</table></div></details>')
    return '\n'.join(pages + details) + '</html>\n'


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('roots', type=Path, nargs='+', help='evidence roots from --extended --band-cycle')
    parser.add_argument('--sweeps', type=int, help='required sweeps per boot (default 1, or 8 on the --all-tests endurance run)')
    parser.add_argument('--all-tests', action='store_true',
                        help='combine endurance, single-sweep fixed FM and overlap tests on the same build')
    parser.add_argument('--appkit', type=Path, nargs=4, metavar='ROOT',
                        help='include four --early-restart roots for AM and FM on each variant')
    parser.add_argument('--station-memory', type=Path, nargs=2, metavar='ROOT',
                        help='include two --station-memory roots for Nav and Plus')
    parser.add_argument('--app', type=Path, help='require a match with the tested app and firmware')
    args = parser.parse_args()
    if args.sweeps is None:
        args.sweeps = 8 if args.all_tests else 1
    if args.sweeps < 1:
        parser.error('Expected a positive sweep count')
    SUITE['check_network']()
    os.umask(0o077)
    try:
        roots = list(dict.fromkeys(p.resolve() for p in args.roots))
        app = args.app.expanduser().resolve() if args.app else None
        if args.all_tests:
            runs, build = gather_all(roots, args.sweeps, app)
        else:
            build = confirm_build(roots, args.sweeps, app)
            runs = gather(roots, args.sweeps, build)
        report = render(runs, build, early_restarts(args.appkit, build), station_memory(args.station_memory, build))
        with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', suffix='.html', prefix='pq-audio-',
                                         dir=Path.home()/'.miblab-desktop', delete=False) as f:
            f.write(report)
        print(f.name)
    except (OSError, ValueError, KeyError, RuntimeError, TypeError) as exc:
        parser.exit(1, f'Validation failed. {exc}\n')


if __name__ == '__main__':
    main()
