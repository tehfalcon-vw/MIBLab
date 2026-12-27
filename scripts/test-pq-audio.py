"""Exercise both native PQ audio paths in a private copy of the desktop profile."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import runpy
import signal
import struct
import subprocess
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from manual_input import send, touch
from miblab import check_network
from technisat import (AM_1170_CONTROLS, AM_1170_COMPACT, AM_1170_SCALE, AM_1170_NAR_SCALE,
                       FM_CONTROLS, FM_883_COMPACT, MENU_ART)

# Reviewed stock 800 x 480 P0478T controls, including the frequency.
FM_883 = {FM_CONTROLS, FM_883_COMPACT}
TUNED = {AM_1170_CONTROLS, AM_1170_COMPACT, AM_1170_SCALE, AM_1170_NAR_SCALE}
AM_540 = '4f9a3760a1c0f09e4cec04fb81fcbd4e5ccf08a8255b1520829b44a33d91296e'
SCALE_540 = '1a204dcd2f59e205293e15efe1f3a0795c2d34f1b3ceda9834a402bbbccd02f0'


SCALE_540_NAR = '5e1e29744789d0da7cbb10a4400ed4a64f726f5341424abdc556ab8e0e3268e0'


def am_scale(folder):
    # The regional scale spans 530..1710 kHz. Retain support for
    # measurements with the earlier 531..1602 kHz fallback.
    ledger = folder/'shims.json'
    if ledger.is_file() and 'TechnisatDsi P0478T NAR tuner coding' in ledger.read_text():
        return SCALE_540_NAR, 422
    return SCALE_540, 449


def file_hash(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def build_files(resources):
    """Identify the desktop, sealed resources, paired board plugins and stock package."""
    from j5 import PACKAGE
    files = ('MacOS/MIBLab', '_CodeSignature/CodeResources', 'Resources/Backend/desktop.py',
             'Resources/Backend/j5.py', 'Resources/Runtime/bin/qemu-system-arm',
             'Resources/Runtime/lib/board.dylib', 'Resources/Runtime/lib/imx.dylib',
             'Resources/Firmware/' + PACKAGE + '.7z')
    return {name: file_hash(resources.parent/name) for name in files}


def tick(path):
    with path.open('rb') as stream:
        stream.seek(max(path.stat().st_size - 65536, 0))
        ticks = re.findall(rb'M3-1 slice (\d+) pc', stream.read())
    return int(ticks[-1]) if ticks else 0


CHECKER = runpy.run_path(str(ROOT/'scripts/check-pq-desktop.py'))
live_regions = CHECKER['live_regions']
completed_sweeps = CHECKER['completed_sweeps']


def latest_tune(path, offset, band, frequency, method=None):
    """Require a fresh foreground command. The HMI can show a saved value early."""
    with path.open('rb') as stream:
        stream.seek(offset)
        sample = stream.read()
    tunes = list(re.finditer(rb'PQ tuner 0x63 (FM|AM) tune=(\d+)\b', sample))
    if not tunes or tunes[-1].groups() != (band.encode(), str(frequency).encode()):
        return False
    if method:
        # DSI expresses both bands in kHz. Si476x FM uses 10 kHz steps.
        khz = frequency * (10 if band == 'FM' else 1)
        requests = list(re.finditer(
            rb'PQ DSI AMFM (selectStation|selectFrequency) kHz=(\d+) tick=\d+\b', sample))
        before = [row for row in requests if row.start() < tunes[-1].start()]
        if not before or before[-1].groups() != (method.encode(), str(khz).encode()):
            return False
        # A second request for the same station can arrive after the
        # command. A different pending selection makes this proof stale.
        if any(int(row[2]) != khz for row in requests[len(before):]):
            return False
    return True


def fm_windows(board, path):
    """Mute and quality timestamps from the two independent P0478T FM workers."""
    return [(int(a), int(b)) for a, b in re.findall(
        rb'PQ FM ' + path + rb' mute=(\d+) quality=(\d+)\b', board)]


def overlap_sample(board):
    """Return signed onset difference and time with both receivers tuning."""
    foreground = fm_windows(board, b'foreground')
    background = fm_windows(board, b'background')
    if not foreground or not background:
        return None, 0
    start, end = foreground[0]
    a, b = min(background, key=lambda pair: abs(pair[0] - start))
    return a - start, max(0, min(b, end) - max(a, start))


def overlap_evidence(folder, board):
    """Recompute every challenge from disjoint intervals in the original board log."""
    path = folder/'audio-overlap.json'
    if not path.exists():
        return []
    windows = json.loads(path.read_text())
    if not isinstance(windows, list) or not 8 <= len(windows) <= 12:
        raise ValueError('Expected eight to twelve overlap attempts')
    last = 0
    durations = []
    for offsets in windows:
        if (not isinstance(offsets, list) or len(offsets) != 2 or
                not all(type(x) is int for x in offsets) or
                not last <= offsets[0] < offsets[1] <= len(board)):
            raise ValueError('Invalid or reused radio overlap evidence')
        first, last = offsets
        window = board[first:last]
        # Each pair of timestamps must belong to this complete band change.
        # A technician may have other, unrelated selects elsewhere in the log.
        position = 0
        for marker in (rb'PQ DSI AMFM selectStation kHz=88300 tick=\d+\b',
                       rb'PQ tuner 0x63 FM tune=8830\b',
                       rb'PQ FM foreground mute=\d+ quality=\d+\b',
                       rb'PQ DSI AMFM selectStation kHz=1170 tick=\d+\b',
                       rb'PQ tuner 0x63 AM tune=1170\b'):
            found = re.search(marker, window[position:])
            if not found:
                raise ValueError('Missing DSI, receiver or quality evidence inside a band cycle')
            position += found.end()
        delta, duration = overlap_sample(window)
        if delta is None:
            raise ValueError('Missing receiver timing during band switch')
        durations.append(duration)
    if not any(durations):
        raise ValueError('No simultaneous foreground and background FM tuning')
    return durations


FM_CHANNELS = CHECKER['FM_CHANNELS']
scan_gaps = CHECKER['scan_gaps']


def startup_fm_passed(board):
    """Hold the initial FM selection until 0x61 has crossed its frequency."""
    return re.search(rb'PQ tuner 0x61 FM tune=8850\b', board) is not None


def held_fm_channels(board):
    """Count a full background band during one continuous foreground selection."""
    requested = active = False
    seen = set()
    # Never merge two partial intervals across a retune or pending AM request.
    for station, addr, band, frequency in re.findall(
            rb'PQ DSI AMFM select(?:Station|Frequency) kHz=(\d+) tick=\d+\b'
            rb'|PQ tuner 0x6([13]) (FM|AM) tune=(\d+)\b', board):
        if station:
            requested = station == b'88300'
            if not requested:
                active = False
                seen.clear()
        elif addr == b'3':
            active = requested and band == b'FM' and frequency == b'8830'
            if not active:
                seen.clear()
        elif active and band == b'FM':
            seen.add(int(frequency))
            # The background receiver can skip the active 88.3 station.
            if FM_CHANNELS <= seen | {8830}:
                return len(FM_CHANNELS & seen)
    return 0


def save_proof_errors(board, backend):
    """Check the two on-disk observations independently of the A8 quit flag."""
    accepted = re.findall(r'PQ radio save verified kHz=(\d+) tick=(\d+)', board)
    observations = re.findall(
        r'QNX6 radio selection verified kHz=(\d+) quiet=(\d+) first=(\d+) flush=(\d+)', backend)
    if (len(accepted) != len(observations) or len(accepted) > 1 or
            len(observations) != backend.count('QNX6 radio selection verified')):
        return ['missing or duplicate disk-backed radio confirmation']
    for (station, end), row in zip(accepted, observations):
        khz, quiet, first, flush = map(int, row)
        if (int(station) != khz or f'PQ radio save quiet kHz={khz} tick={quiet}\n' not in board or
                (first - quiet) % 2**32 >= 2**31 or
                not 5000 <= (flush - first) % 2**32 < 2**31 or
                (int(end) - flush) % 2**32 >= 2**31):
            return ['radio save confirmed without a later successful native flush']
    return []


def audio_record(folder, restored, errors):
    """Keep a small machine-readable record next to the full local evidence."""
    board = (folder/'j5.log').read_text(errors='replace')
    host = (folder/'qemu.log').read_text(errors='replace')
    timers = CHECKER['timer_samples'](host)
    samples = CHECKER['timing_samples'](board)
    clocks = CHECKER['dsp_clocks'](board)
    replies = re.search(r'watchdog responses=(\d+) accepted=(\d+)',
                        (folder/'j5-status.txt').read_text())
    result = dict(boot='restore' if restored else 'cold', errors=errors,
                  ticks=tick(folder/'j5.log'), sweeps=completed_sweeps(board.encode()),
                  fm_passes=completed_sweeps(board.encode(), fm_only=True),
                  tune_errors=board.count('PQ tune error band='),
                  dsi_khz=[int(x) for x in re.findall(
                      r'PQ DSI AMFM select(?:Station|Frequency) kHz=(\d+)', board)],
                  timer_sets=len(timers), timer_expirations=host.count('PQ iMX watchdog expired'),
                  longest_host_interval_ms=max((row[-1] for row in timers), default=None),
                  screenshots=sorted(p.name for p in folder.glob('audio-*.png')))
    if (folder/'audio-preinput.json').is_file():
        result['am_startup_sha256'] = file_hash(folder/'audio-preinput.json')
    result['frame_sha256'] = {name: file_hash(folder/name) for name in result['screenshots']}
    for path, elapsed in CHECKER['fm_intervals'](board).items():
        if elapsed:
            result['fm_'+path] = dict(completions=len(elapsed), max_ticks=max(elapsed))
    for core in (0, 1):
        m3 = CHECKER['m3_samples'](board, core)
        if m3:
            fields = ('systick', 'pendsv', 'intercore', 'ack', 'mailbox', 'resumed', 'tick')
            result[f'm3_{core}'] = dict(zip(fields, m3[-1]))
    if (folder/'audio-held-fm.png').exists():
        result['fm_held_channels'] = held_fm_channels((folder/'j5.log').read_bytes())
        if not result['fm_held_channels']:
            raise ValueError('Missing uninterrupted 88.3 FM coverage')
    if (folder/'audio-overlap.json').exists():
        result['overlap_ticks'] = overlap_evidence(folder, (folder/'j5.log').read_bytes())
    dma = CHECKER['dma_samples'](board)
    if dma:
        dummy, start, end = dma[-1]
        result.update(edma_dummy=dummy, amp_start_errors=start, amp_end_errors=end)
    if replies:
        result.update(responses=int(replies[1]), accepted=int(replies[2]))
    tuner = folder/'tuner-status.txt'
    if tuner.is_file():
        signal_counts = re.fullmatch(
            r'PQ tuner waits=(\d+) timeouts=(\d+) GPIO acknowledgements=(\d+)',
            tuner.read_text().strip())
        if signal_counts:
            waits, timeouts, acks = map(int, signal_counts.groups())
            result.update(tuner_waits=waits, tuner_timeouts=timeouts, gpio_acks=acks)
    interrupts = CHECKER['intc_sample'](board)
    if interrupts:
        result['intc'] = interrupts
    client = CHECKER['audio_client_sample'](board)
    if client:
        result['audio_client'] = client
    result['audio_client_retries'] = [int(x) for x in re.findall(
        r'Short timeout with command (\d+)', board)]
    result['audio_client_failures'] = [int(x) for x in re.findall(
        r'Long timeout with command (\d+)', board)]
    if clocks:
        result['tsch'] = clocks[-1][0]
    if samples:
        row = samples[-1]
        result.update(ch36_frames=row[0], ccnt_before_setup=row[1], ccnt_total=row[2])
        result['semaphores'] = {
            label: dict(waits=row[3+i], timeouts=row[6+i], max_us=row[9+i])
            for i, label in enumerate(('AudioOut', 'AudioAmpOut', 'AudioMost'))}
    return result


class Session:
    def __init__(self, process, variant, log):
        self.process, self.variant, self.log = process, variant, log
        self.folder = self.pid = None

    def key(self, name):
        send(self.folder, name)

    def tap(self, x, y):
        touch(self.folder, x, y)

    def wait(self, what, condition, timeout=45, interval=.25):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if self.process.poll() is not None:
                raise RuntimeError(f'Backend exited while waiting for {what}. See {self.log}')
            if self.pid and (self.folder/'live.ready').read_bytes() != self.pid:
                raise RuntimeError('Guest changed during input')
            value = condition()
            if value:
                return value
            time.sleep(interval)
        raise TimeoutError(f'{what} timed out. See {self.log}')

    def start(self):
        def evidence():
            for line in self.log.read_text(errors='replace').splitlines(keepends=True):
                if line.startswith('Evidence ') and line.endswith('\n'):
                    return Path(line[9:].strip())
        self.folder = self.wait('evidence path', evidence, 120)
        print(self.variant, self.folder, flush=True)
        self.console, self.board = self.folder/'console.txt', self.folder/'j5.log'
        self.wait('interactive display', lambda: all((self.folder/name).is_file()
                  for name in ('live.ready', 'live.png')), 310)
        self.pid = (self.folder/'live.ready').read_bytes()
        self.trace_dsi = 'board.dylib DSIAMFMTunerProxy' in (self.folder/'shims.json').read_text()

    def screen(self, name, values, region='fm_controls'):
        def match():
            data = (self.folder/'live.png').read_bytes()
            if live_regions(data).get(region) in values:
                return data
        data = self.wait(name, match)
        (self.folder/f'audio-{name}.png').write_bytes(data)
        print(self.variant, name, tick(self.board), flush=True)

    def advance(self, target):
        self.wait(f'{target} J5 ticks', lambda: tick(self.board) >= target,
                  timeout=150 + max(0, target-tick(self.board))/250, interval=1)

    def receiver(self, offset, band, freq, method='selectStation', timeout=30):
        proof = method if self.trace_dsi else None
        self.wait(f'foreground {band} tune={freq}' + (f' after {proof}' if proof else ''),
                  lambda: latest_tune(self.board, offset, band, freq, proof), timeout)

    def challenge(self):
        """Use ordinary touches and read-only clock feedback to hit the FM race."""
        self.wait('active background receiver',
                  lambda: len(fm_windows(self.board.read_bytes(), b'background')) >= 17, 210, 1)
        clocks = list(self.folder.glob('tmp*/events'))
        if len(clocks) != 1:
            raise RuntimeError('Expected the J5 event page in the isolated run')
        offsets = []
        overlap = False
        # Measured P0478T background FM period is about 1400 J5 ticks.
        # Adjust the tap using the preceding pair of observed mute times.
        period, phase = 1400, 200
        def background():
            return fm_windows(self.board.read_bytes(), b'background')[-1][0]
        with clocks[0].open('rb', buffering=0) as clock:
            def tick_now():
                clock.seek(68)  # M3_TICKS in pq_events.h
                return struct.unpack('<I', clock.read(4))[0]
            for attempt in range(1, 13):
                self.screen(f'before-{attempt}', {AM_1170_CONTROLS, AM_1170_COMPACT})
                old = background()
                self.wait('next FM tune', lambda: background() > old, 60, .05)
                anchor = background()
                self.wait('band menu', lambda: tick_now() >= anchor + period//4, 12, .01)
                self.tap(62, 450)
                self.wait('FM tap', lambda: tick_now() >= anchor + period + phase, 15, .01)
                first = self.board.stat().st_size
                self.band_request('FM', 8830, 305, FM_883, f'overlap-fm-{attempt}')
                self.tap(62, 450)
                time.sleep(3)
                self.band_request('AM', 1170, 365, TUNED, f'overlap-am-{attempt}')
                last = self.board.stat().st_size
                delta, duration = overlap_sample(self.board.read_bytes()[first:last])
                if delta is None:
                    # A background AM scan may have interrupted this attempt.
                    # Require new FM evidence before recording the window.
                    old = background()
                    self.wait('FM resume', lambda: background() > old, 60, .1)
                    last = self.board.stat().st_size
                    delta, duration = overlap_sample(self.board.read_bytes()[first:last])
                if delta is None:
                    raise RuntimeError('Incomplete tuning times for overlap challenge')
                offsets.append([first, last])
                print(self.variant, 'receiver overlap', duration, 'ticks', flush=True)
                overlap |= duration > 0
                if attempt >= 8 and overlap:
                    break
                phase = (phase + delta) % period
        (self.folder/'audio-overlap.json').write_text(json.dumps(offsets) + '\n')
        overlap_evidence(self.folder, self.board.read_bytes())

    def band_request(self, band, freq, y, frames, name):
        offset = self.board.stat().st_size
        self.tap(55, y)
        self.receiver(offset, band, freq)
        # The frequency label updates while the preset tiles are sliding.
        # Use the existing settling interval before taking the evidence.
        time.sleep(1)
        self.screen(name, frames)

    def change_bands(self, completed=0, hold_fm=False):
        # The stock Band button moves up when the scale is open. Wait until
        # the touch bar itself has returned before opening it.
        suffix = f'-{completed+1}' if completed else ''
        def scanning():
            board = self.board.read_bytes()
            if completed_sweeps(board) < completed:
                return False
            # Require a new FM window after the last AM scan, even when
            # the firmware returns to the middle of an interrupted FM pass.
            recent = board.rsplit(b'PQ tuner 0x61 AM tune=', 1)[-1]
            return len(CHECKER['background_sweep'](recent.decode(errors='replace'))) >= (12 if completed else 60)
        self.wait('background FM in progress', scanning, 700 if completed else 240, 2)
        self.screen('pre-cycle'+suffix, {AM_1170_CONTROLS, AM_1170_COMPACT})
        start = self.board.stat().st_size
        for band, freq, y, frames in [('FM', 8830, 305, FM_883), ('AM', 1170, 365, TUNED)]:
            self.tap(62, 450)
            time.sleep(3)
            self.band_request(band, freq, y, frames, 'cycle-' + band.lower() + suffix)
            if hold_fm and band == 'FM':
                channels = self.wait('FM coverage while the foreground stays on 88.3',
                                     lambda: held_fm_channels(self.board.read_bytes()[start:]), 900, 2)
                self.screen('held-fm', FM_883)
                self.receiver(start, 'FM', 8830)
                print(self.variant, 'channels while tuned to 88.3 FM', channels, flush=True)
        with self.board.open('rb') as stream:
            stream.seek(start)
            if b'PQ tuner 0x61 FM tune=' not in stream.read():
                raise RuntimeError('No concurrent background FM activity during band change')

    def restore_am(self):
        # Do not interrupt the HMI's own saved-station request.
        # The tested namespace layout belongs to the current US profile.
        # Keep the original check for older EU coverage and non-DSI builds.
        native_nar = self.trace_dsi and 'TechnisatDsi P0478T NAR tuner coding' in (
            self.folder/'shims.json').read_text()
        if native_nar:
            from shims.pq_disk import saved_radio
            disk = self.folder.parent/'profiles'/self.variant/'desktop.qnx6'
            if saved_radio(disk, nar=True) != 1170:
                raise RuntimeError('Incoming QNX6 profile does not contain 1170 AM')
            self.wait('pre-input AM startup', lambda: CHECKER['preinput_am'](
                self.console.read_text(errors='replace'), self.board.read_bytes()), 90)
        else:
            self.wait('restored AM before input', lambda: not CHECKER['restore_am_errors'](
                self.console.read_text(errors='replace'), 1170), 90)
        self.receiver(0, 'AM', 1170)
        self.screen('resumed', TUNED)
        if native_nar:
            evidence = CHECKER['am_evidence'](self.folder, self.console.read_bytes(), self.board.read_bytes())
            (self.folder/'audio-preinput.json').write_text(json.dumps(evidence, indent=2) + '\n')
        if b'LIVE-INPUT:' in self.console.read_bytes():
            raise RuntimeError('Unexpected input before station restoration')

    def tune_1170(self):
        time.sleep(2)
        self.tap(310, 430)
        scale, position = am_scale(self.folder)
        self.screen('scale', {scale})
        time.sleep(1)
        start = self.board.stat().st_size
        self.tap(position, 440)
        self.screen('1170', TUNED)
        self.receiver(start, 'AM', 1170, 'selectFrequency', 90)

    def tune(self, restored, extended, sweeps, band_cycle, overlap=False, hold_fm=False,
             *, early_restart=False):
        early_scan = (overlap and not restored and 'board.dylib J5e.Radio DigitalBandScan_Init'
                      in (self.folder/'shims.json').read_text())
        self.advance(60000 if early_scan else 65000)
        if restored:
            self.restore_am()
        self.key('menu')
        self.screen('menu', MENU_ART[self.variant], 'menu_tiles')
        time.sleep(1)
        self.key('radio')
        if not restored:
            self.screen('fm', FM_883)
            # The screen can show defaults without a successful DSI selection.
            self.receiver(0, 'FM', 8830)
            self.wait('88.3 FM on the second receiver', lambda:
                      b'PQ tuner 0x62 FM tune=8830' in self.board.read_bytes(), 30)
            # With the initial scan decisions available we can request
            # AM during the first FM visits. Older traces need the
            # adjacent 0x63 command to prove why 88.3 was skipped.
            if extended and not early_scan:
                self.wait('initial scan past 88.3 FM',
                          lambda: startup_fm_passed(self.board.read_bytes()), 75)
            time.sleep(1)
            self.tap(62, 435)
            time.sleep(3)
            (self.folder/'audio-band.png').write_bytes((self.folder/'live.png').read_bytes())
            if early_scan:
                self.wait('first background tune', lambda:
                          b'PQ tuner 0x61 FM tune=8775' in self.board.read_bytes(), 60, .05)
            start = self.board.stat().st_size
            self.tap(55, 365)
            self.screen('am', {AM_540})
            self.receiver(start, 'AM', 540)
            self.tune_1170()
        else:
            self.screen('1170', TUNED)
            self.receiver(0, 'AM', 1170)
        if overlap:
            self.challenge()
        if band_cycle:
            for completed in range(sweeps):
                self.change_bands(completed, hold_fm and not completed)
        if early_restart:
            if extended or restored:
                raise ValueError('Early restart needs a short cold boot')
            # Restart from the just-verified radio screen. No menu
            # navigation or extra idle time to hide a pending write.
            return
        self.advance(max(305000 if extended else 110000, tick(self.board)+18000))
        if extended:
            self.wait(f'{sweeps} background FM and AM sweeps',
                      lambda: completed_sweeps(self.board.read_bytes()) >= sweeps,
                      300 + 700*(sweeps-1), 3)
            print(self.variant, 'completed background FM/AM sweeps',
                  completed_sweeps(self.board.read_bytes()), flush=True)
        self.screen('retained', TUNED)
        self.key('menu')
        self.screen('return', MENU_ART[self.variant], 'menu_tiles')

    def close(self):
        if self.folder and self.process.poll() is None:
            (self.folder/'closing').touch()
            if (self.folder/'live.ready').exists():
                self.wait('consumed input', lambda: not (self.folder/'key.txt').exists(), 10)
                self.key('quit')
            self.process.wait(timeout=205)


def boot(resources, root, variant, restored, args):
    work = root/variant
    work.mkdir(exist_ok=True)
    env = dict(PATH='/usr/bin:/bin:/usr/sbin:/sbin', HOME=str(Path.home()),
               MIBLAB_DESKTOP_WORK=str(work), MIBLAB_ANGLE=str(resources/'Angle'),
               MIBLAB_PREBUILT=str(resources/'Prebuilt'))
    if args.opt_in:
        env.update(MIBLAB_PQ_NATIVE_AUDIO='1', MIBLAB_PQ_EDMA_IRQ='1')
    action = 'restore' if restored else 'cold'
    log = root/f'{variant}-{action}.log'
    cmd = [resources/'Runtime/bin/python3', '-B', '-E', '-S', '-u', 'desktop.py', 'ts-'+variant]
    if not restored:
        cmd.extend(['--install', str(root/'patch')])
    check_network()
    with log.open('xb') as out:
        child = subprocess.Popen(cmd, cwd=resources/'Backend', env=env, start_new_session=True,
                                 stdout=out, stderr=subprocess.STDOUT)
        session = Session(child, variant, log)
        try:
            session.start()
            if not args.opt_in and not session.trace_dsi:
                raise RuntimeError('Missing native DSI tuner trace in this desktop build')
            session.tune(restored, args.extended, args.sweeps, args.band_cycle, args.overlap, args.hold_fm)
        finally:
            try:
                session.close()
            finally:
                if child.poll() is None:
                    # Only this harness's private process group, never the user's VM.
                    os.killpg(child.pid, signal.SIGTERM)
                    try:
                        child.wait(timeout=10)
                    except subprocess.TimeoutExpired:
                        os.killpg(child.pid, signal.SIGKILL)
                        child.wait()
        if child.returncode:
            raise RuntimeError(f'Backend returned {child.returncode}. See {log}')
    return session.folder


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('app', type=Path, help='local MIBLab.app containing P0478T')
    parser.add_argument('--variant', choices=('nav', 'plus', 'both'), default='both')
    parser.add_argument('--extended', action='store_true', help='run for 305000 ticks and at least one full FM/AM cycle per boot')
    parser.add_argument('--band-cycle', action='store_true',
                        help='switch AM to FM and back during each requested background sweep on both boots')
    parser.add_argument('--overlap', action='store_true',
                        help='add eight or more band changes per boot and require simultaneous FM tuning')
    parser.add_argument('--hold-fm', action='store_true',
                        help='hold 88.3 FM through full background FM coverage before returning to AM')
    parser.add_argument('--sweeps', type=int, default=1,
                        help='number of complete background FM/AM cycles per boot with --extended')
    parser.add_argument('--opt-in', action='store_true', help='set native audio flags on experimental builds')
    args = parser.parse_args()
    if args.hold_fm and not args.band_cycle:
        parser.error('Use --hold-fm with --extended --band-cycle')
    if args.overlap and not args.band_cycle:
        parser.error('Use --overlap with --extended --band-cycle')
    if args.band_cycle and not args.extended:
        parser.error('Use --band-cycle with --extended')
    if args.sweeps <= 0 or (not args.extended and args.sweeps != 1):
        parser.error('Use a positive --sweeps count with --extended')
    check_network()
    os.umask(0o077)
    resources = args.app.expanduser().resolve()/'Contents/Resources'
    if not (resources/'Backend/desktop.py').is_file():
        parser.error('Expected a local MIBLab application bundle')
    parent = Path.home()/'.miblab-desktop'
    parent.mkdir(exist_ok=True)
    root = Path(tempfile.mkdtemp(prefix='pq-audio-', dir=parent))
    print('Evidence root', root, flush=True)
    build = dict(files=build_files(resources), opt_in=args.opt_in, overlap=args.overlap,
                 sweeps=args.sweeps, band_cycle=args.band_cycle, extended=args.extended)
    if args.hold_fm:
        build['hold_fm'] = True
    (root/'audio-build.json').write_text(json.dumps(build, indent=2) + '\n')
    patch = root/'patch'
    (patch/'system/tsd/etc').mkdir(parents=True)
    (patch/'startup.d').mkdir()
    (patch/'system/tsd/etc/miblab-test').write_text('MIBLAB-QNX6-TEST\n')
    (patch/'startup.d/probe.sh').write_text('cat /tsd/etc/miblab-test || exit 1\n')
    check = CHECKER['check']
    failed = False
    for variant in (('nav','plus') if args.variant == 'both' else (args.variant,)):
        for restored in (False, True):
            try:
                folder = boot(resources, root, variant, restored, args)
                errors = check(folder, factory=True, native_audio=True, extended=args.extended,
                               sweeps=args.sweeps,
                               radio_cycle=not restored, expect_am=1170,
                               expect_restored_am=1170 if restored else None)
                run_log = root/(variant + ('-restore.log' if restored else '-cold.log'))
                text = run_log.read_text(errors='replace')
                errors += save_proof_errors((folder/'j5.log').read_text(errors='replace'), text)
                if 'J5 startup fallback' in text:
                    errors.append('J9 started via the J5 readiness timeout')
                if b'MIBLAB-QNX6-TEST' not in (folder/'console.txt').read_bytes():
                    errors.append('missing system patch or startup hook')
                record = audio_record(folder, restored, errors)
                (folder/'audio-check.json').write_text(json.dumps(record, indent=2) + '\n')
                print(', '.join(errors) if errors else 'Passed', flush=True)
                failed |= bool(errors)
            except (OSError, RuntimeError, ValueError, subprocess.TimeoutExpired) as exc:
                print(variant, exc, file=sys.stderr, flush=True)
                failed = True
                break
    if build['files'] != build_files(resources):
        raise RuntimeError('Packaged application or firmware changed during the run')
    (root/'audio-finished.json').write_text(json.dumps(dict(build, passed=not failed), indent=2) + '\n')
    return int(failed)


if __name__ == '__main__':
    sys.exit(main())
