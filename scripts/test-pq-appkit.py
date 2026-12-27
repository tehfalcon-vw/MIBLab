#!/usr/bin/env python3
"""Check the unpatched P0478T desktop defaults through the offscreen Swift controller."""
import argparse
import json
import os
from pathlib import Path
import re
import runpy
import signal
import subprocess
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]
SUITE = runpy.run_path(str(ROOT/'scripts/test-pq-audio.py'))
check_network = SUITE['check_network']
from shims.gl.capture import encode, regions
from technisat import FM_997_RESTORED


# Reviewed 800 x 480 P0478T North American tuning scale and restored station.
SCALE_883 = 'dac90f136d9392d22c4bc56132761aaa13dd877461355e45b338c7e3434578e0'
SCALE_997 = 'c73fb47e3e3b9aca5df4b0d4d2323f6a73fb62f960550ede3e464efb19448f46'
FM_997 = {SCALE_997} | FM_997_RESTORED


def fm_match(path, offset, restored):
    """Reject a correct label with a rounded or stale RF command on either tuner."""
    method = 'selectStation' if restored else 'selectFrequency'
    if not SUITE['latest_tune'](path, offset, 'FM', 9970, method):
        return False
    with path.open('rb') as stream:
        stream.seek(offset)
        data = stream.read()
    request = b'PQ DSI AMFM ' + method.encode() + b' kHz=99700 '
    start = data.find(request)
    if start < 0:
        return False
    # Once a receiver reaches the station, a transient tune away and
    # back during background scanning must not pass as retention.
    for addr in (b'2', b'3'):
        tunes = re.findall(rb'PQ tuner 0x6' + addr + rb' (FM|AM) tune=(\d+)\b', data[start:])
        station = (b'FM', b'9970')
        if station not in tunes or any(item != station for item in tunes[tunes.index(station):]):
            return False
    # A new cold selection can follow 88.3 MHz. A restore must start on 99.7.
    return all(value == b'99700' for value in re.findall(
        rb'PQ DSI AMFM \w+ kHz=(\d+)\b', data if restored else data[start:]))


def fm_startup(path, console):
    """Check the HMI's real pre-input selection and both receiver commands."""
    # PQ-RADIO-RESTORED labels LearnMemoryAm.bin. It need not exist
    # after FM-only operation. The selected FM station lives in the vault.
    if b'LIVE-INPUT:' in console or not re.search(rb'^PQ-VAULT-RESTORED\r?$', console, re.M):
        return False
    if not re.search(rb'dsiAMFMTunerUpdateHdMode in StateAmFmTop +hdMode: \d+ +validflag: 1\b',
                     console):
        return False
    if not fm_match(path, 0, True):
        return False
    # J9 can emit both valid HD transitions without its verbose CurrentStation
    # trace. Never accept a conflicting label, or a manual selectFrequency.
    rows = re.findall(rb'selectStation\(\) called in dsiAMFMTunerUpdateHdMode[^\n]*', console)
    if any(not re.search(rb'CurrentStation: FM Station .*? f: 99700\b', row) for row in rows):
        return False
    requests = re.findall(rb'PQ DSI AMFM (\w+) kHz=(\d+) tick=(\d+)\b', path.read_bytes())
    return (all((method, station) == (b'selectStation', b'99700') for method, station, _ in requests)
            and len({tick for _, _, tick in requests}) >= (1 if rows else 2))


# Five consecutive boots on one QNX6 disk. The first two set the
# stations. The next two may use only Band. The last verifies the result.
MEMORY_STEPS = (
    (('selectStation', 88300), ('selectFrequency', 99700)),
    (('selectStation', 99700), ('selectStation', 540), ('selectFrequency', 1170)),
    (('selectStation', 1170), ('selectStation', 99700)),
    (('selectStation', 99700), ('selectStation', 1170)),
    (('selectStation', 1170),),
)


def memory_errors(path, index):
    log = path.read_bytes()
    changes = []
    for m in re.finditer(rb'PQ DSI AMFM (selectStation|selectFrequency) kHz=(\d+) ', log):
        entry = m[1].decode(), int(m[2])
        if not changes or changes[-1] != entry:
            changes.append(entry)
            last = m.start()
    if tuple(changes) != MEMORY_STEPS[index]:
        return [f'unexpected station changes on boot {index + 1}: {changes}']
    if changes[-1][1] == 99700 and not fm_match(path, last, index != 0):
        return ['both FM tuners must recall 99.7 MHz']
    if changes[-1][1] == 1170 and not SUITE['latest_tune'](path, last, 'AM', 1170, changes[-1][0]):
        return ['AM tuner did not follow the final DSI request']
    return []


def compile_view(directory, resources):
    """Use the same source boundary as desktop/build.sh and the app's sealed resources."""
    viewer = (ROOT/'scripts/Viewer.swift').read_text()
    source, marker, _ = viewer.partition('final class Viewer:')
    if not marker or 'final class TouchView:' not in source:
        raise ValueError('Cannot extract the desktop TouchView')
    touch = directory/'Touch.swift'
    touch.write_text(source)
    contents = directory/'Probe.app/Contents'
    binary = contents/'MacOS/Probe'
    binary.parent.mkdir(parents=True)
    (contents/'Resources').symlink_to(resources, target_is_directory=True)
    subprocess.run(['swiftc', '-O', '-swift-version', '5', touch, ROOT/'desktop/Session.swift',
                    ROOT/'scripts/PQAppKit.swift', '-o', binary], check=True)
    return binary


class Controller:
    def __init__(self, home, child):
        self.home, self.child = home, child

    def wait(self, what, read, seconds):
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            result = read()
            if result:
                return result
            if self.child.poll() is not None:
                raise RuntimeError(f'AppKit exited during {what}. See {self.home}/app.log')
            time.sleep(.025)
        raise TimeoutError(f'AppKit timed out during {what}')

    def log(self, index):
        def launch():
            text = (self.home/'app.log').read_text(errors='replace')
            paths = re.findall(r'^Launch (.+)\n', text, re.M)
            if index < len(paths):
                log = Path(paths[index]).resolve()
                if log.parent != self.home/'.miblab-desktop/logs':
                    raise ValueError('Unexpected backend log path')
                return log
        return self.wait('desktop launch', launch, 215 if index else 125)

    def request(self, message):
        request = self.home/'request'
        self.wait('previous input', lambda: not request.exists(), 10)
        temp = self.home/'pending'
        temp.write_text(message)
        temp.rename(request)
        self.wait(message, lambda: not request.exists(), 25)

    def close(self):
        if self.child.poll() is not None:
            return
        try:
            self.request('stop')
            self.child.wait(timeout=205)
        except (RuntimeError, OSError, subprocess.TimeoutExpired):
            # Only the private process group created for this check.
            if self.child.poll() is None:
                os.killpg(self.child.pid, signal.SIGTERM)
                try:
                    self.child.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    os.killpg(self.child.pid, signal.SIGKILL)
                    self.child.wait()
            raise


def checkpoint(folder, profile):
    """Keep the superseded QNX6 and EEPROM pair for independent offline checks."""
    for suffix in ('.qnx6', '.eeprom'):
        target = folder/('checkpoint' + suffix)
        if target.exists():
            raise FileExistsError(target)
        subprocess.run(['/bin/cp', '-c', profile.with_suffix(suffix), target], check=True)
        target.chmod(0o400)


class ViewSession(SUITE['Session']):
    def __init__(self, controller, variant, index):
        super().__init__(controller.child, variant, controller.log(index))
        self.controller = controller

    def key(self, name):
        self.controller.request(name)

    def tap(self, x, y):
        self.controller.request(f'tap {x} {y}')

    def screen(self, name, values, region='fm_controls'):
        # Check both paths. The GL export may lead the next AppKit refresh.
        super().screen(name, values, region)
        target = SUITE['live_regions']((self.folder/f'audio-{name}.png').read_bytes())[region]
        def image():
            self.controller.request('capture')
            data = (self.controller.home/'response.rgba').read_bytes()
            if len(data) == 800*480*4 and regions(data).get(region) == target:
                return data
        frame = self.wait(name + ' in NSImageView', image, 30, .12)
        (self.folder/f'swift-{name}.png').write_bytes(encode(frame))

    def restore_fm(self):
        # No key, touch or station change until the stock startup
        # handler and both receivers have selected the saved frequency.
        from shims.pq_disk import saved_radio
        disk = self.folder.parent/'profiles'/self.variant/'desktop.qnx6'
        if saved_radio(disk, nar=True) != 99700:
            raise RuntimeError('Incoming QNX6 profile does not contain 99.7 FM')
        self.wait('restored FM before input', lambda: fm_startup(
            self.board, self.console.read_bytes()), 90)
        self.screen('fm-restored', FM_997)
        if not fm_startup(self.board, self.console.read_bytes()):
            raise RuntimeError('FM restoration changed before input')

    def tune_fm(self, restored, early_restart, extended):
        self.advance(65000)
        if restored:
            self.restore_fm()
        self.key('menu')
        self.screen('menu', SUITE['MENU_ART'][self.variant], 'menu_tiles')
        time.sleep(1)
        self.key('radio')
        if restored:
            self.screen('fm-final', FM_997)
        else:
            self.screen('fm', SUITE['FM_883'])
            self.receiver(0, 'FM', 8830)
            # A painted toolbar can precede the end of the Radio key
            # transition. Allow the same settling time as the AM test.
            time.sleep(1)
            self.tap(310, 430)
            self.screen('fm-scale', {SCALE_883})
            time.sleep(1)
            offset = self.board.stat().st_size
            self.tap(449, 440)
            self.screen('fm-selected', {SCALE_997})
            self.wait('manual 99.7 MHz on both receivers', lambda:
                      fm_match(self.board, offset, False), 60)
            if early_restart:
                return
        self.advance(max(305000 if extended else 110000, SUITE['tick'](self.board) + 18000))
        if extended:
            self.wait('complete background FM and AM scan', lambda:
                      SUITE['completed_sweeps'](self.board.read_bytes()) >= 1, 300, 3)
        self.screen('fm-retained', FM_997)
        self.key('menu')
        self.screen('return', SUITE['MENU_ART'][self.variant], 'menu_tiles')

    def station_memory(self, index, extended):
        if index == 0:
            return self.tune_fm(False, True, False)
        if index == len(MEMORY_STEPS) - 1:
            return self.tune(True, extended, 1, False)
        self.advance(65000)
        on_fm = MEMORY_STEPS[index][0][1] == 99700
        if on_fm:
            self.restore_fm()
        else:
            self.restore_am()
        self.key('menu')
        self.screen('menu', SUITE['MENU_ART'][self.variant], 'menu_tiles')
        time.sleep(1)
        self.key('radio')
        self.screen('before-band', FM_997 if on_fm else SUITE['TUNED'])
        time.sleep(1)
        self.tap(62, 435)
        time.sleep(3)
        if index == 1:
            self.band_request('AM', 540, 365, {SUITE['AM_540']}, 'am')
            self.tune_1170()
        elif on_fm:
            self.band_request('AM', 1170, 365, SUITE['TUNED'], 'recalled-am')
        else:
            self.band_request('FM', 9970, 305, FM_997, 'recalled-fm')

    def verify(self, restored, early_restart, fm, extended, *, step=None):
        folder = self.folder
        record = view_record(folder, self.log, self.controller.home, restored, early_restart, fm, extended, step=step)
        errors = record['errors']
        (folder/'swift-check.json').write_text(json.dumps(record, indent=2) + '\n')
        if errors:
            raise ValueError(f'{folder.name} ' + ', '.join(errors))
        if step is not None and step < len(MEMORY_STEPS) - 1:
            checkpoint(folder, folder.parent/'profiles'/self.variant/'desktop.qnx6')
        print('Verified', folder.name, len(record['swift_captures']), 'AppKit frames,',
              record['accepted'], 'watchdog replies', flush=True)


def view_record(folder, log, home, restored, early_restart, fm, extended=False, *, step=None, archived=False):
    """Re-evaluate the guest and actual AppKit captures without changing the saved evidence."""
    errors = SUITE['CHECKER']['check'](
        folder, native_audio=True, factory=True, restored=restored, extended=extended, archived=archived,
        radio_cycle=not (restored or fm) or step == 1,
        expect_am=None if fm else 1170, expect_restored_am=1170 if restored and not fm and step in (None, len(MEMORY_STEPS) - 1) else None)
    if fm or step is not None:
        from shims.pq_disk import saved_radio
        profile = json.loads((folder/'summary.json').read_text())['filesystem']
        disk = folder/'checkpoint.qnx6' if archived else Path(profile['path'])
        expected = 99700 if fm else 1170
        if saved_radio(disk, nar=True) != expected:
            errors.append(f'{expected} kHz is not the active QNX6 station')
    if step is not None:
        if step == 2:
            errors += SUITE['CHECKER']['restore_am_errors'](
                (folder/'console.txt').read_text(errors='replace'), 1170, folder)
        errors += memory_errors(folder/'j5.log', step)
    elif fm and not fm_match(folder/'j5.log', 0, restored):
        errors.append('FM command or final receiver differs from 99.7 MHz')
    text = log.read_text(errors='replace')
    errors += SUITE['save_proof_errors']((folder/'j5.log').read_text(errors='replace'), text)
    if 'J5 startup fallback' in text or 'Saved QNX6 ' not in text:
        errors.append('missed J5 startup gate or QNX6 save')
    if b'MIBLAB-QNX6-TEST' in (folder/'console.txt').read_bytes():
        errors.append('unexpected test overlay')
    deferred = (folder/'pq-radio-saving').is_file()
    if early_restart and not restored:
        messages = (home/'app.log').read_text(errors='replace')
        # Check just this restart even after later restarts append to app.log.
        launch = messages.partition(f'Launch {log}\n')[2].partition('\nLaunch ')[0]
        states = re.findall(r'^Radio save wait (true|false)$', launch, re.M)
        if not deferred or states != ['true', 'false']:
            errors.append('early restart did not wait for a native station save')
    if restored and deferred and step in (None, len(MEMORY_STEPS) - 1):
        errors.append('unchanged startup station delayed shutdown')
    record = SUITE['audio_record'](folder, restored, errors)
    if step is not None:
        record['memory_boot'] = step + 1
    if extended:
        record['extended'] = True
    record.update(early_restart=early_restart, deferred_quit=deferred, expected_khz=99700 if fm else 1170)
    record['swift_captures'] = {p.name: SUITE['file_hash'](p) for p in sorted(folder.glob('swift-*.png'))}
    return record


def verify_step(view, index, extended):
    final = index == len(MEMORY_STEPS) - 1
    view.verify(index > 0, not final, MEMORY_STEPS[index][-1][1] == 99700, final and extended, step=index)


def exercise(executable, resources, parent, variant, build, early_restart, fm, extended, memory=False):
    home = Path(tempfile.mkdtemp(prefix='pq-swift-', dir=parent))
    print('Evidence root', home, flush=True)
    (home/'build.json').write_text(json.dumps(build, indent=2) + '\n')
    # Do not allow inherited audio flags, per-user firmware paths or profiles.
    env = dict(HOME=str(home), CFFIXED_USER_HOME=str(home), PATH='/usr/bin:/bin:/usr/sbin:/sbin')
    check_network()
    with (home/'app.log').open('xb') as out:
        child = subprocess.Popen([executable, variant, home, resources], env=env,
                                 stdout=out, stderr=subprocess.STDOUT, start_new_session=True)
    app = Controller(home, child)
    runs = []
    try:
        for i in range(len(MEMORY_STEPS) if memory else 2):
            if i:
                check_network()
                app.request('restart')
            view = ViewSession(app, variant, i)
            view.start()
            if not view.trace_dsi or view.folder.resolve().parent != home/'.miblab-desktop/work/technisat':
                raise ValueError('Missing native DSI trace or unexpected work directory')
            full = extended and (i == 1 or not early_restart)
            if memory:
                if i:
                    # The previous snapshot is still the active disk. Check
                    # it before any later shutdown can replace that file.
                    verify_step(runs[-1], i-1, extended)
                view.station_memory(i, extended)
            elif fm:
                view.tune_fm(bool(i), early_restart, full)
            else:
                view.tune(bool(i), extended=full, sweeps=1, band_cycle=False,
                          early_restart=early_restart and i == 0)
            runs.append(view)
    except BaseException as error:
        try:
            app.close()
        except Exception as cleanup:
            error.add_note(f'Controller cleanup also failed. {cleanup}')
        raise
    else:
        app.close()
    if child.returncode or len({v.folder for v in runs}) != len(runs):
        raise RuntimeError(f'AppKit restart or save failed. See {home}/app.log')
    if build != SUITE['build_files'](resources):
        raise RuntimeError('Packaged application or firmware changed during the run')
    if memory:
        verify_step(runs[-1], len(runs)-1, extended)
        return
    for i, view in enumerate(runs):
        view.verify(bool(i), early_restart, fm, extended and (i == 1 or not early_restart))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('app', type=Path, help='local app built from this checkout')
    parser.add_argument('--variant', choices=('nav', 'plus', 'both'), default='both')
    parser.add_argument('--early-restart', action='store_true',
                        help='restart as soon as the selected station appears and the receiver tunes')
    parser.add_argument('--extended', action='store_true',
                        help='require a full background FM and AM sweep on each boot except an early close')
    parser.add_argument('--fm', action='store_true',
                        help='verify 99.7 MHz and both receivers on the North American board')
    parser.add_argument('--station-memory', action='store_true',
                        help='set 99.7 FM and 1170 AM, recall both by band over five consecutive boots')
    args = parser.parse_args()
    if args.station_memory and (args.fm or args.early_restart):
        parser.error('--station-memory already tests both bands and early restarts')
    check_network()
    os.umask(0o077)
    resources = args.app.expanduser().resolve()/'Contents/Resources'
    parent = Path.home()/'.miblab-desktop'
    parent.mkdir(exist_ok=True, parents=True)
    build = SUITE['build_files'](resources)
    with tempfile.TemporaryDirectory(prefix='view-', dir=parent) as tmp:
        executable = compile_view(Path(tmp), resources)
        for variant in (('nav', 'plus') if args.variant == 'both' else (args.variant,)):
            exercise(executable, resources, parent, variant, build, args.early_restart, args.fm, args.extended, args.station_memory)


if __name__ == '__main__':
    main()
