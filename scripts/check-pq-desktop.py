"""Verify a completed, sustained Technisat desktop run with a MENU event."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import sys
import zlib

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from miblab import check_network
from j5 import validate, validate_dsp, validate_services, validate_endurance


from shims.gl.capture import regions
from technisat import (J9_LOG, serial_identity, pq_board_coding, AM_1170_CONTROLS, AM_1170_COMPACT,
                       AM_1170_SCALE, AM_1170_NAR_SCALE)
from shims import pq_disk


def intc_sample(board):
    rows = re.findall(r'PQ INTC claims=(\d+) spurious=(\d+) late_release=(\d+)\b', board)
    if len(rows) == 1:
        sample = dict(zip(('claims', 'spurious', 'late_release'), map(int, rows[0])))
        guarded = re.findall(r'PQ INTC masked=(\d+) nested=(\d+) retired=(\d+)\b', board)
        if len(guarded) == 1:
            sample.update(zip(('masked', 'nested', 'retired'), map(int, guarded[0])))
        elif 'PQ INTC masked=' in board:
            return None
        delivery = re.findall(r'PQ INTC entries=(\d+) delivered=(\d+) refused=(\d+)\b', board)
        if len(delivery) == 1:
            sample.update(zip(('entries', 'delivered', 'refused'), map(int, delivery[0])))
        elif 'PQ INTC entries=' in board:
            return None
        return sample


def intc_errors(row, ticks, *, guarded=False, routed=False):
    # Each M3 scheduling pass came through IRQ 67. A late release
    # means the short host wait elapsed, not a guest timeout.
    if not row or row['claims'] < max(ticks, 1) or row['late_release'] > row['claims']:
        return ['missing or inconsistent A8 interrupt totals']
    if guarded and 'masked' not in row:
        return ['missing masked interrupt totals']
    if 'masked' in row:
        if row['masked'] or row['nested']:
            return ['A8 claimed a masked interrupt or reentered before NEWIRQAGR']
        if row['retired'] > row['late_release']:
            return ['retired more vectors than late releases']
    if routed and 'entries' not in row:
        return ['missing IRQ entry arbitration totals']
    if 'entries' in row:
        if row['claims'] > row['delivered'] or row['delivered'] + row['refused'] > row['entries']:
            return ['inconsistent A8 vector delivery totals']
    if row['spurious'] >= row['claims']:
        return ['more spurious A8 interrupts than useful vector claims']
    return []


def audio_client_sample(board):
    rows = re.findall(r'PQ AudioClient requests=(\d+) replies=(\d+) retries=(\d+) max_ticks=(\d+)\b', board)
    if len(rows) == 1:
        return dict(zip(('requests', 'replies', 'retries', 'max_ticks'), map(int, rows[0])))


def audio_client_errors(board):
    """A successful retry still missed the first native one-second wait."""
    row = audio_client_sample(board)
    if not row or not row['requests'] or row['requests'] != row['replies']:
        return ['missing or incomplete AudioClient responses']
    if row['retries'] or row['max_ticks'] >= 1000 or 'Short timeout with command ' in board:
        return ['AudioClient first response deadline missed']
    return []


def applied_coding(console):
    """Use the same complete ASL record for diagnosis and AM channel spacing."""
    # On Plus, J9 appended its 11-digit startup timestamp directly to
    # the last coding byte. Only split a full known record followed by
    # the complete diagnostic line. Never truncate an arbitrary hex run.
    if re.search(r'LAB-CODING-APPLIED [0-9A-F]{50}\d', console):
        expected = pq_board_coding(True, {}).hex().upper()
        suffix = (r'(?=\d{11} +ERROR )' + J9_LOG +
                  r'DIAGNOSTIC data ns/key \d+/\d+ invalid length: 0\r?$')
        console = re.sub(r'^(LAB-CODING-APPLIED ' + expected + ')' + suffix,
                         r'\1', console, flags=re.M)
    return re.findall(r'LAB-CODING-APPLIED ([0-9A-F]{50})(?![0-9A-F])', console)


def nar_coding_errors(console):
    """Verify ASL accepted both bands, including on a saved-station restart."""
    applied = applied_coding(console)
    if len(applied) != 1 or bytes.fromhex(applied[0])[9] != 0x22:
        return ['missing or different ASL NAR tuner coding']
    if 'BAND_SETTINGS_FM_TUNER_NAR (2)' not in console:
        return ['missing stock FM NAR selection']
    return []


def tuner_errors(status):
    match = re.fullmatch(r'PQ tuner waits=(\d+) timeouts=(\d+) GPIO acknowledgements=(\d+)', status)
    if not match:
        return ['missing or malformed tuner-status.txt']
    waits, failures, acks = map(int, match.groups())
    errors = []
    if not waits or not acks:
        errors.append('no native tuner wait or GPIO acknowledgement')
    if failures:
        errors.append(f'{failures} native tuner interrupt timeouts')
    return errors


def peripheral_errors(board, filesystem):
    errors = []
    for addr in ('61', '62', '63'):
        if f'PQ tuner 0x{addr} PART_INFO Si4761' not in board:
            errors.append('missing tuner 0x' + addr)
    if not re.search(r'PQ tuner 0x6[123] (FM|AM) tune=[1-9]\d*', board):
        errors.append('no native tuner request')
    if 'PQ SPI command=0b000200 bytes=2729 ' not in board:
        errors.append('missing completed SPI flash read')
    for marker in ('OMAP3 SPI: XFER Timeout', 'omap3_wait: err',
                   'action_TuneFrequencyFMHdSM_SetTuneError', 'Loading LastStateMode failed', 'RomId not supported',
                   'partNumber not supported', 'tuner part mismatch',
                   'sendCommand INT timeout', 'm_IIC.send', 'm_IIC.receive', 'omap_i2c_reset timed out'):
        if marker in board:
            errors.append(marker)
    if not filesystem.get('saved') or not filesystem.get('path'):
        errors.append('missing profile checkpoint')
    else:
        from shims import pq_nv
        try:
            data = pq_nv.read(Path(filesystem['path']).with_suffix('.eeprom'))
            if data == pq_nv.fresh():
                errors.append('no persisted guest EEPROM data')
        except (OSError, ValueError) as exc:
            errors.append(str(exc))
    return errors


def separate_traces(board):
    """Move a complete pair of M3 samples out of a split UART message."""
    pair = (r'^([^\n]+?)(M3-0 slice (\d+) pc [0-9a-f]{8}\n'
            r'M3-1 slice \3 pc [0-9a-f]{8}\n)')
    return re.sub(pair, r'\2\1', board, flags=re.M)


def separate_shutdown_markers(imx):
    """Accept a complete marker attached to a known J9 work-unit line."""
    return re.sub('^' + J9_LOG + r'\[\d+\] WORKUNIT_[A-Za-z0-9_]+'
                  r'(?=PQ-(?:VAULT|RADIO)-PRESENT$)', '', imx, flags=re.M)


def rtc_errors(imx, board):
    # A successful date command alone doesn't prove both QNX clocks moved.
    stamps = re.findall(r'^PQ-RTC-([^\n\r]+)\r?$', imx, re.M)
    if len(stamps) != 1:
        return ['missing or duplicate PQ clock readback']
    jump = 'WatchdogManager detected a semaphore sleep bigger than expired time'
    for unit, log in [('i.MX6', imx), ('J5', board)]:
        if jump in log:
            return [f'clock changed during a {unit} watchdog wait']
    match = re.fullmatch(r'(SET (\d+)|PRESERVED) (\d+) (\d+)', stamps[0])
    if not match:
        return ['incomplete PQ clock setup']
    host, local, remote = (int(v) if v else None for v in match.groups()[1:])
    if not 1356998520 <= min(local, remote) <= max(local, remote) <= 0x7fffffff:
        return ['PQ clock outside the supported UTC range']
    if abs(local - remote) > 2:
        return ['J5 and i.MX6 clocks disagree at boot']
    # Qnet can take several seconds to deliver the initial J5 time.
    if host is not None and not (1356998520 <= host <= min(local, remote)
                                 and max(local, remote) <= host + 30):
        return ['PQ clock readback does not match the boot timestamp']
    return []


def vault_errors(board, imx, restored=False):
    imx = separate_shutdown_markers(imx)
    errors = []
    if 'Emmc flush: ERROR' in board or 'faulty persistence.vault' in board:
        errors.append('J5 PersMaster vault failure')
    if "Could not create directory for file '/cpu/tsd/var/radio/" in board:
        errors.append('J5 radio storage unavailable')
    if 'PQ-RADIO-RESTORED' in imx and not re.search(r'^PQ-RADIO-PRESENT$', imx, re.M):
        errors.append('lost radio storage during session')
    if not re.search(r'^PQ-VAULT-PRESENT$', imx, re.M):
        errors.append('missing nonempty J5 vault at shutdown')
    if restored and not re.search(r'^PQ-VAULT-RESTORED$', imx, re.M):
        errors.append('missing J5 vault before Qnet startup')
    return errors


def am_intervals(board):
    return [(int(end) - int(start)) & 0xffffffff for start, end in
            re.findall(r'PQ AM background mute=(\d+) response=(\d+)\b', board)]


def am_response_errors(board, sweeps=0):
    elapsed = am_intervals(board)
    if len(elapsed) != board.count('PQ AM background '):
        return ['lost or malformed background AM response']
    if any(dt >= 200 for dt in elapsed):
        return ['background AM response reached 200 J5 ticks']
    if sweeps:
        passes = (rows for band, rows in scan_passes(board.encode()) if band == b'AM')
        visits = sum(len(rows) for n, rows in enumerate(passes) if n < sweeps)
        if not visits or len(elapsed) < visits:
            return ['incomplete background AM timing']
    return []


def fm_intervals(board):
    """J5 milliseconds from FM.Mute_entry until FM.SetNewQuality per path."""
    spans = {'background': [], 'foreground': []}
    for path, start, end in re.findall(r'PQ FM (background|foreground) mute=(\d+) quality=(\d+)\b', board):
        spans[path].append((int(end) - int(start)) & 0xffffffff)
    return spans


def fm_interval_errors(spans, extended, radio_cycle):
    errors = []
    for path, elapsed in spans.items():
        if any(dt >= 200 for dt in elapsed):
            errors.append(f'{path} FM mute through quality reached 200 J5 ticks')
    if extended and not spans['background']:
        errors.append('missing background FM timing')
    if radio_cycle and not spans['foreground']:
        errors.append('missing foreground FM timing')
    return errors


def fm_command_errors(board):
    """Require a distinct quality result for each tune in a closed band-cycle test."""
    errors = []
    for addr, path in (('61', 'background'), ('63', 'foreground')):
        pending = previous = None
        on_fm = False
        events = re.finditer(
            rf'PQ tuner 0x{addr} (FM|AM) tune=(\d+)\b'
            rf'|PQ FM {path} mute=(\d+) quality=(\d+)\b', board)
        for event in events:
            band, frequency, start, end = event.groups()
            if band:
                if pending is not None:
                    errors.append(f'{path} FM {pending} missing quality before {band} {frequency}')
                    break
                # The Si476x starts FM at 107.9 MHz after reset or AM.
                # A visit to 107.9 during an FM scan still needs a result.
                if band == 'FM' and (on_fm or frequency != '10790'):
                    pending = frequency
                on_fm = band == 'FM'
            elif pending is None:
                errors.append(f'{path} FM quality at {end} without a new tune')
                break
            else:
                if previous is not None and ((int(start) - previous) & 0xffffffff) >= 0x80000000:
                    errors.append(f'{path} FM {pending} repeated or out-of-order quality result')
                    break
                previous, pending = int(end), None
        else:
            if pending is not None:
                errors.append(f'{path} FM {pending} unconfirmed at shutdown')
    return errors


def background_sweep(board):
    return {int(raw) for raw in re.findall(r'PQ tuner 0x61 FM tune=(\d+)\b', board)
            if 8750 <= int(raw) <= 10800}


def scan_passes(board):
    """Track ascending 0x61 channel visits and the concurrent 0x63 station.

    FM and AM run on separate schedules. FM may visit the bottom of the
    next pass before finishing the top of the current one. Assign each
    command to just one pass. Never fill in a missing frequency.
    """
    foreground = am = None
    started = returning = False
    fm = []
    for addr, band, raw in re.findall(rb'PQ tuner 0x6([13]) (FM|AM) tune=(\d+)\b', board):
        freq = int(raw)
        if addr == b'3':
            foreground = (band, freq)
            continue
        if not started:
            if band != b'FM' or freq != 8775:
                continue
            started = True
        if band == b'AM':
            returning = True
            if am is None:
                am = []
                # Initial 1044 is setup. Require its visit during the sweep.
                if freq == 1044:
                    continue
            am.append((freq, foreground))
            continue
        if returning:
            returning = False
            if freq == 10790:
                # Initialization on the way back to FM cannot fill a gap at 107.9.
                continue
        if am is not None:
            yield b'AM', am
            am = None
        # Nav, for example, progressed to 10670, visited 8775 through
        # 9070, then finished 10690 through 10790 before resuming at 9090.
        for i, rows in enumerate(fm):
            if freq > rows[-1][0]:
                rows.append((freq, foreground))
                if freq == 10790:
                    yield b'FM', fm.pop(i)
                break
        else:
            fm.append([(freq, foreground)])


def completed_sweeps(board, *, fm_only=False):
    """Count complete FM passes or pairs with a subsequent AM scan and FM return."""
    fm = am = 0
    for band, rows in scan_passes(board):
        if band == b'FM' and len({f for f, _ in rows if 8750 <= f <= 10800}) >= 100:
            fm += 1
        if band == b'AM' and am < fm and len({f for f, _ in rows if 520 <= f <= 1710}) >= 100:
            am += 1
    return fm if fm_only else am


FM_CHANNELS = {8775, *range(8790, 10800, 20)}


def initial_fm_list(board, required):
    """Validate the first DigitalBandScan_Init list before using its decisions."""
    if b'PQ FM list ' not in board and not required:
        return None
    start = re.search(rb'PQ FM list start=(\d+) selected=(\d+)\b', board)
    end = re.search(rb'PQ FM list end=(\d+) entries=(\S+)', board)
    if (not start or not end or board.count(b'PQ FM list ') != 2
            or start.end() > end.start() or int(end[1]) < int(start[1])
            or b'PQ tuner 0x61 FM tune=8775' in board[:end.end()]):
        raise ValueError('missing or out-of-order initial FM list')
    # Each candidate is in Hz. Only an explicit rejection of the current
    # station can account for an unvisited frequency. Later partial batches
    # must never be treated as initial full sweeps.
    entries = re.findall(rb'([+-])(\d+)', end[2])
    if (b''.join(op + raw for op, raw in entries) != end[2]
            or [int(raw) for _, raw in entries] != [f * 10000 for f in sorted(FM_CHANNELS)]):
        raise ValueError('incomplete or invalid initial FM list')
    excluded = [raw for op, raw in entries if op == b'-']
    if excluded:
        foreground = re.findall(rb'PQ tuner 0x63 (FM|AM) tune=(\d+)\b', board[:start.start()])
        if (excluded != [start[2]] or not foreground or foreground[-1][0] != b'FM'
                or int(foreground[-1][1]) * 10000 != int(start[2])):
            raise ValueError('unconfirmed initial FM exclusion')
    return [int(raw) // 10000 for op, raw in entries if op == b'+']


def scan_gaps(board, cycles, fm_passes=1, *, require_list=False, nar_am=False):
    """Require every expected channel of every finished background pass."""
    am = range(530, 1711, 10) if nar_am else range(531, 1594, 9)
    plan = {b'FM': FM_CHANNELS, b'AM': set(am)}
    gaps = []
    try:
        initial = initial_fm_list(board, require_list)
    except ValueError as error:
        gaps.append(str(error))
        initial = None
    counts = {b'FM': 0, b'AM': 0}
    for band, rows in scan_passes(board):
        counts[band] += 1
        if band == b'FM' and counts[band] == 1 and initial is not None:
            if [freq for freq, _ in rows] != initial:
                gaps.append('FM pass 1 differs from the initial FM list')
            else:
                continue
        covered = set()
        previous = None
        for freq, foreground in rows:
            # A scanner may skip the frequency already tuned on the foreground
            # receiver. Require the same band at one of the two adjacent steps.
            if previous and previous[0] < freq:
                for selected in (previous[1], foreground):
                    if selected and selected[0] == band and previous[0] < selected[1] < freq:
                        covered.add(selected[1])
            covered.add(freq)
            previous = freq, foreground
        if band == b'AM':
            for unexpected in sorted(covered - plan[band]):
                gaps.append(f'AM pass {counts[band]} unexpected {unexpected}')
        for missing in sorted(plan[band] - covered):
            gaps.append(f'{band.decode()} pass {counts[band]} missing {missing}')
    if completed_sweeps(board) < cycles:
        gaps.append(f'fewer than {cycles} complete background FM/AM sweeps')
    if counts[b'FM'] < fm_passes:
        gaps.append(f'fewer than {fm_passes} complete FM passes')
    return gaps


def radio_flush_errors(board, calls, imx):
    if re.search(r'wrong thread[^\r\n]*DSIPersistence[^\r\n]*flushSQLDatabase', imx):
        return ['flushSQLDatabase sent through the ASL proxy on the wrong thread']
    requests = re.findall(r'PQ request DSI flush tick=(\d+) epoch=(\d+)', calls)
    if len(requests) != calls.count('PQ request DSI flush') or len(requests) > 4:
        return ['invalid DSI vault flush requests']
    if len(requests) != imx.count('TS-VAULT-FLUSH'):
        return ['J9 did not forward every requested DSI vault flush']
    if not requests:
        return []
    phase = calls.partition('PQ waiting for radio save tick=')[2].partition('live key 99')[0]
    if phase.count('PQ request DSI flush') != len(requests):
        return ['DSI vault flush outside deferred quit']
    arrivals = iter(int(t) for t in re.findall(r'PQ DSI flushSQLDatabase tick=(\d+)', board))
    previous = None
    for now, epoch in requests:
        now = int(now)
        if (not 12000 <= (now - int(epoch)) % 2**32 < 2**31 or
                previous is not None and not 12000 <= (now - previous) % 2**32 < 2**31):
            return ['premature DSI vault flush']
        if not any((tick - now) % 2**32 < 12000 for tick in arrivals):
            return ['missing corresponding native DSI vault flush']
        previous = now
    return []


def radio_save_errors(board, calls, deferred, saved_khz=None):
    """Pair each station change with PersMaster evidence before accepting quit."""
    pattern = (r'PQ (?:DSI AMFM (selectStation|selectFrequency)|'
               r'radio save (pending|write|overlap|failed|flushed|settled|quiet|verified)) kHz=(\d+) tick=(\d+)')
    events = re.findall(pattern, board)
    if len(events) != board.count('PQ radio save ') + board.count('PQ DSI AMFM '):
        return ['malformed native radio save event']
    previous = selected = written = settled = requested = quiet = None
    pending = flushed = False
    for method, action, freq, tick_text in events:
        tick = int(tick_text)
        if selected is not None and action != 'pending':
            return ['station change without a save request']
        if method:
            if previous and previous != freq:
                selected = tick
            previous = freq
            continue
        if freq != previous or action == 'failed':
            return ['failed or mismatched native station save']
        if action == 'pending':
            if selected != tick:
                return ['save request without a matching station change']
            requested, quiet = tick, None
            selected = written = settled = None
            pending, flushed = True, False
        elif not pending:
            return ['unexpected native station save event']
        elif action == 'overlap':
            # A copy already in progress can still clear this dirty bit.
            # It cannot prove the new station reached the vault.
            requested, quiet, written, flushed = tick, None, None, False
        elif action == 'quiet':
            if quiet is not None or written is not None or not 10000 <= (tick-requested) % 2**32 < 2**31:
                return ['premature or repeated station check']
            quiet = tick
        elif action == 'verified':
            if not deferred or quiet is None or not 5000 <= (tick-quiet) % 2**32 < 2**31 or int(freq) != saved_khz:
                return ['missing matching QNX6 station after deferred quit']
            settled, pending = tick, False
        elif action == 'write':
            quiet = None
            written = tick
        elif action == 'flushed':
            if written is None:
                return ['station flush without a write']
            flushed = True
        elif action == 'settled':
            if not flushed or not 5000 <= (tick-written) % 2**32 < 2**31:
                return ['station save without a flush and quiet interval']
            settled = tick
            pending = False
    if selected is not None or pending:
        return ['station change still pending at shutdown']
    waits = re.findall(r'PQ waiting for radio save tick=(\d+)', calls)
    if len(waits) != int(deferred):
        return ['inconsistent radio quit marker']
    if deferred and (settled is None or (settled-int(waits[0])) % 2**32 >= 2**31 or
                     'live key 99' not in calls.split('PQ waiting for radio save', 1)[-1]):
        return ['missing native station save before deferred quit']
    return []


def radio_cycle_errors(board):
    """Check a background sweep, paired FM selection and subsequent AM command."""
    scan = background_sweep(board)
    foreground = {}
    tuned = switched = False
    for addr, band, raw in re.findall(r'PQ tuner 0x6([123]) (FM|AM) tune=(\d+)\b', board):
        frequency = int(raw)
        if band == 'FM' and 8750 <= frequency <= 10800:
            if addr != '1':
                foreground[addr] = frequency
                if foreground.get('2') == foreground.get('3'):
                    tuned = True
        elif addr == '3' and band == 'AM' and 530 <= frequency <= 1710:
            switched |= tuned
            foreground.clear()
    errors = []
    if len(scan) < 2:
        errors.append('no background FM sweep on 0x61')
    if not tuned:
        errors.append('no matching FM tune on 0x62 and 0x63')
    if not switched:
        errors.append('no subsequent AM tune on 0x63')
    return errors


def am_errors(board, expected):
    """Require the final foreground tune, ignoring background scans."""
    tunes = re.findall(r'PQ tuner 0x63 (FM|AM) tune=(\d+)\b', board)
    if not tunes or tunes[-1] != ('AM', str(expected)) or not 530 <= expected <= 1710:
        return [f'last foreground tune does not match {expected} AM']
    return []


def live_regions(data):
    """Read only the filter-zero RGBA output of capture.encode."""
    if data[:8] != b'\x89PNG\r\n\x1a\n' or data[16:26] != bytes.fromhex('00000320000001e00806'):
        return {}
    rows = zlib.decompress(data[41:-16])
    if len(rows) != 3201 * 480 or any(rows[::3201]):
        return {}
    return regions(b''.join(rows[i+1:i+3201] for i in range(0, len(rows), 3201)))


def station_rows(imx):
    return re.findall(r'selectStation\(\) called in dsiAMFMTunerUpdateHdMode[^\n]*', imx)


def preinput_am(imx, board):
    """Proof for P0478T even when the J9 CurrentStation INFO line is absent."""
    if 'LIVE-INPUT:' in imx or not all(re.search(rf'^PQ-{what}-RESTORED\r?$', imx, re.M)
                                      for what in ('VAULT', 'RADIO')):
        return False
    rows = station_rows(imx)
    if any(not re.search(r'CurrentStation: AM Station .*? f: 1170\b', row) for row in rows):
        return False
    if not rows:
        modes = re.findall(r'dsiAMFMTunerUpdateHdMode in StateAmFmTop +hdMode: (\d+) +validflag: 1\b', imx)
        if not re.search(r'dsiAMFMTunerUpdateAvailability in stateAmFmActive +availability: 2 +validflag: 1\b', imx):
            return False
        if not re.search('0.*1', ''.join(modes)):
            return False
    requests = list(re.finditer(rb'PQ DSI AMFM (\w+) kHz=(\d+) tick=\d+\b', board))
    if not requests or any(r.groups() != (b'selectStation', b'1170') for r in requests):
        return False
    tunes = re.findall(rb'PQ tuner 0x63 (AM|FM) tune=(\d+)\b', board[requests[0].start():])
    # The chip switches bands at 1044. After reaching 1170 it must stay there.
    selected = b'AM', b'1170'
    if selected not in tunes:
        return False
    first = tunes.index(selected)
    return (all(x == (b'AM', b'1044') for x in tunes[:first])
            and all(x == selected for x in tunes[first:]))


def am_evidence(folder, console, board):
    """Bind the visible pre-input controls to exact console and A8 trace prefixes."""
    frame = (folder/'audio-resumed.png').read_bytes()
    expected = {AM_1170_CONTROLS, AM_1170_COMPACT, AM_1170_SCALE, AM_1170_NAR_SCALE}
    if (live_regions(frame).get('fm_controls') not in expected or
            not preinput_am(console.decode(errors='replace'), board)):
        raise ValueError('missing pre-input AM controls or native tuning evidence')
    return dict(console=len(console), board=len(board),
                sha256=[hashlib.sha256(raw).hexdigest() for raw in (console, board, frame)])


def restore_am_errors(imx, expected, folder=None):
    """Check initial profile selection before the first logged user command."""
    startup = imx.partition('LIVE-INPUT:')[0]
    errors = []
    if not re.search(r'^PQ-RADIO-RESTORED$', startup, re.M):
        errors.append('missing restored radio profile')
    rows = station_rows(startup)
    if any(not re.search(rf'CurrentStation: AM Station .*? f: {expected}\b', row) for row in rows):
        errors.append('conflicting AM startup station')
    if folder and expected == 1170 and (folder/'audio-preinput.json').is_file():
        try:
            saved = json.loads((folder/'audio-preinput.json').read_text())
            console = (folder/'console.txt').read_bytes()[:saved['console']]
            board = (folder/'j5.log').read_bytes()[:saved['board']]
            if saved != am_evidence(folder, console, board):
                errors.append('changed AM startup evidence')
        except (OSError, KeyError, ValueError, TypeError, zlib.error):
            errors.append('invalid AM startup evidence')
    elif not rows:
        errors.append(f'no matching startup AM selection for {expected}')
    return errors


def radio_startup_errors(imx):
    errors = []
    if re.search(r'java\.lang\.NullPointerException[^\n]*\n\s*at [^\n]*\.SatPresetModel\.<init>', imx):
        errors.append('radio startup failed in SatPresetModel')
    return errors


def timing_samples(board):
    """Return actual EDMA transfers and wait outcomes from the DSP interpreter."""
    return [tuple(map(int, row)) for row in re.findall(
        r'C674x audio CH36_frames=(\d+) preconfig=(\d+) total=(\d+) '
        r'wait15=(\d+)/(\d+)/(\d+) misses=(\d+)/(\d+)/(\d+) '
        r'max_us=(\d+)/(\d+)/(\d+)', board)]


def early_ccnt_pair(board):
    """Identify the two P0478T waits before the first CH36 descriptor.

    Keep unknown firmware, partial traces and any later failure unclassified.
    This diagnosis does not change the strict --native-audio result.
    """
    if board.count('C674x CCNT timeout') != 2 or board.count('C674x first CH36') != 1:
        return False
    before, sep, after = board.partition(
        'C674x first CH36 CCNT=384 pc=811b49d2 task=81a0dd58 prior_timeouts=2')
    if not sep or 'C674x audio state=10' in before or after.count('C674x audio state=10') != 1:
        return False
    waits = re.findall(r'C674x CCNT timeout channel=36 task=81b13c48 frames=(\d+) '
                       r'cycles=(\d+) initialized=0 enabled13=0\b', before)
    if len(waits) != 2 or any(abs(int(cycles)//12500 - int(frame)) > 1 for frame, cycles in waits):
        return False
    # The second poll waits 12M cycles at 600 MHz plus short setup work.
    if not 12000000 <= int(waits[1][1]) - int(waits[0][1]) < 12600000:
        return False
    if board.count('CCNT Timeout') > 2 or 'CCNT Timeout' in after.partition('C674x audio state=10')[2]:
        return False
    totals = [int(raw) for raw in re.findall(r'\bccnt_timeouts=(\d+)', board)]
    if not totals or totals[-1] != 2 or totals != sorted(totals):
        return False
    rows = timing_samples(board)
    return len(rows) >= 2 and all(row[1:3] == (2, 2) for row in rows)


def dsp_clocks(board):
    return [(int(hi), int(start)) for hi, start in
            re.findall(r'\bTSCH=(\d+) TSC_start=(\d+)', board)]


def clock_errors(board, extended=False):
    clocks = dsp_clocks(board)
    if not clocks and 'TSC_start=' not in board:
        return []  # Older board plugins did not log the time-stamp counter.
    if (not clocks or not clocks[0][1] or any(start != clocks[0][1] for _, start in clocks)
            or any(a[0] > b[0] for a, b in zip(clocks, clocks[1:]))):
        return ['DSP time-stamp counter missing or restarted']
    if extended and clocks[-1][0] < 2:
        return ['fewer than two DSP time-stamp wraps']
    return []


def mcasp_errors(board):
    """Require an observed clock request followed by stock CH36 setup before ready."""
    before, setup, after = board.partition(
        'C674x first CH36 CCNT=384 pc=811b49d2 task=81a0dd58 prior_timeouts=0')
    if (not setup or board.count('C674x first CH36') != 1
            or 'C674x audio state=10 ' in before or 'C674x audio state=10 ' not in after):
        return ['missing clean channel 36 configuration before DSP readiness']
    requests = set(re.findall(
        r'C674x McASP3 GBLCTL (RX|TX) active=0000 requested=([0-9a-f]+) '
        r'cycles=\d+ delay=[1-9]\d*\b', before))
    if not {('RX', '0002'), ('TX', '0200')} <= requests:
        return ['missing initial McASP3 RX or TX clock request']
    latched = [int(x) for x in re.findall(r' final=[01] GBLCTL=(\d+)\b', board)]
    if (not latched or len(latched) != len(timing_samples(board))
            or latched[0] < 2 or latched != sorted(latched)
            or ' final=1 GBLCTL=' not in board):
        return ['missing McASP clock latches or final counter sample']
    return []


def dma_samples(board):
    return [tuple(map(int, row)) for row in
            re.findall(r'\bdummy=(\d+) amp_errors=(\d+)/(\d+)\b', board)]


def dma_errors(board, required=False):
    samples = dma_samples(board)
    errors = []
    if required or samples:
        if (not samples or len(samples) != len(timing_samples(board))
                or any(a[0] > b[0] for a, b in zip(samples, samples[1:]))):
            errors.append('missing or reset EDMA buffer counters')
    if (any(start or end for _, start, end in samples)
            or '[AudioAmpOut] ping / pong problem' in board):
        errors.append('AudioAmpOut buffer did not alternate correctly')
    return errors


def audio_errors(board, imx="", require_mcasp=False):
    """MCP readiness alone does not establish working DSP communication."""
    errors = []
    errors += radio_startup_errors(imx)
    if require_mcasp or 'GBLCTL=' in board:
        errors += mcasp_errors(board)
    errors += clock_errors(board)
    states = re.findall(r'C674x audio state=(\d+) pc=([0-9a-f]{8})', board)
    if states != [('1', '812209ce'), ('2', '811d6c90'), ('10', '81218c04')]:
        errors.append('missing native DSP audio initialization sequence')
    loaded = re.search(r'C674x audio buffer=([0-9a-f]{8}) pc=81188a38 bytes=8\b', board)
    if not loaded or not int(loaded[1], 16):
        errors.append('missing DSP buffer load at 0x81188a38')
    # One region clear may acknowledge several simultaneous completions.
    # Require activity on both sides without assuming a one-to-one ratio.
    completions = [(int(irq), int(clear)) for irq, clear in
                   re.findall(r'EDMA=(\d+) clears=(\d+)', board)]
    if len(completions) < 2 or any(start >= end for start, end in
                                  zip(completions[-2], completions[-1])):
        errors.append('no sustained DSP EDMA interrupts and guest clears')
    samples = timing_samples(board)
    if 'loop8=' in board or samples:
        loops = re.findall(r'loop8=(\d+)', board)
        if len(loops) < 2 or int(loops[-1]) <= int(loops[-2]):
            errors.append('no sustained DSP loop-buffer execution')
        # An exit sample includes even a one-instruction partial interval.
        # Demand progress across the last two full service windows.
        final = re.findall(r'TSC_start=\d+ final=([01])', board)
        if final and (final[-1] != '1' or final.count('1') != 1 or len(final) != len(samples)):
            errors.append('incomplete DSP exit or timing evidence')
        windows = samples[:-1] if final and final[-1] == '1' else samples
        if len(windows) < 2 or any(windows[-2][i] >= windows[-1][i] for i in (0, 3, 4, 5)):
            errors.append('no sustained CH36 transfers or semaphore completions')
        if any(a > b for prev, cur in zip(samples, samples[1:]) for a, b in zip(prev, cur)):
            errors.append('DSP counters moved backwards')
        if any(max(row[9:]) >= 15000 for row in samples):
            errors.append('native DSP semaphore elapsed at least 15 ms')
        if any(any(row[6:9]) for row in samples):
            errors.append('native DSP semaphore returned timeout')
    if require_mcasp:
        if board.count('J5e.Radio.ready') != 1 or 'J5e.Radio.stop' in board:
            errors.append('missing, restarted or stopped radio service')
        if board.count('J5e.AudioMgr.ready') > 1:
            errors.append('repeated AudioMgr readiness')
        if len(dsp_clocks(board)) != len(samples):
            errors.append('incomplete DSP time-stamp samples')
    started = board.find('Audio Manager started.')
    if started < 0 or board.find('J5e.AudioMgr.ready', started) < 0:
        errors.append('missing native AudioMgr startup or readiness')
    if board.count('Audio Manager started.') > 1 or 'J5e.AudioMgr.stop' in board:
        errors.append('AudioMgr restarted or stopped')
    for pattern, reason in (
        (r'HWINFO[^\n]*status 5\b', 'unavailable HWINFO'),
        (r'J5e\.Radio\.j5a8_main\]\s*main hw(?:Version|Variant) not supported',
         'unsupported radio board straps'),
        (r'CCNT Timeout|C674x CCNT timeout|ccnt_timeouts=[1-9]|prior_timeouts=[1-9]|'
         r'C674x audio CH36_frames=\d+ preconfig=(?:[1-9]|0 total=[1-9])', 'audio EDMA counter timeout'),
        (r'\[Audio(?:AmpOut|Out|Most)\] Semaphore pend more than 15ms|C674x 15ms timeout', 'audio semaphore deadline missed'),
        (r'PQ tune error band=AM|action_TuneFrequencyAMHdSM_SetTuneError', 'AM tune error'),
        (r'PQ tune error band=FM|action_TuneFrequencyFMHdSM_SetTuneError', 'FM tune error'),
        (r'\d+ ms since our last heartbeat!', 'DSP heartbeat interval error'),
        (r'Long timeout with command \d+', 'AudioClient IPC retry failed'),
        (r'Send geklappt: 0', 'failed audio sends'),
        (r'Application Watchdog timed out|watchdog overrun', 'application watchdog'),
        (r'waitForInitAudioInterfaceComplete TIMEOUT', 'radio audio interface timeout'),
        (r'omap_i2c_wait_status', 'I2C status wait failure'),
    ):
        if re.search(pattern, board):
            errors.append(reason)
    return errors


def m3_samples(board, core):
    pattern = (rf'NVIC M{core} SysTick=(\d+) PendSV=(\d+) intercore=(\d+) '
               rf'ack=(\d+) mailbox=(\d+) resumed=(\d+)\s+M3-{core} slice (\d+) pc ')
    return [tuple(map(int, row)) for row in re.findall(pattern, board)]


def m3_activity_errors(board, ticks):
    """A re-dispatch can service a pending IRQ but cannot create a timer tick."""
    errors = []
    for core in (0, 1):
        samples = m3_samples(board, core)
        if len(samples) < 2 or not 0 <= ticks - samples[-1][-1] < 500:
            errors.append(f'M3-{core} missing current dispatch evidence')
            continue
        if any(row[0] > row[-1] // 10 or row[5] > 4 * row[-1] for row in samples):
            errors.append(f'M3-{core} extra ticks or unbounded re-dispatch')
        if any(a[-1] >= b[-1] or any(x > y for x, y in zip(a[:-1], b[:-1]))
               for a, b in zip(samples, samples[1:])):
            errors.append(f'M3-{core} interrupt counters reset')
        # Allow IRQ masking and sleep between samples. In the last 5,000
        # J5 ticks both cores must still make forward progress.
        start = samples[max(0, len(samples)-11)]
        if any(start[i] >= samples[-1][i] for i in (0, 1, 5)):
            errors.append(f'M3-{core} dispatch stalled')
        if not core and samples[0][4] == samples[-1][4]:
            errors.append('no CarCom mailbox activity')
    return errors


def timer_samples(log):
    return [tuple(map(int, row)) for row in re.findall(
        r'PQ iMX watchdog set count=(\d+) tick=(\d+) responses=(\d+) accepted=(\d+) host_ms=(\d+)', log)]


def timer_errors(log, sent, required=False):
    """Observe both ends. The i.MX6 timer can expire despite matching totals."""
    if not required and 'PQ iMX watchdog ' not in log:
        return []  # Prior board plugins have no timer hook.
    samples = timer_samples(log)
    errors = []
    if 'PQ iMX watchdog expired' in log:
        errors.append('i.MX6 J5 watchdog expired')
    if len(samples) != sent or any(i != arm or i != response
                                   for i, (arm, _, response, _, _) in enumerate(samples, 1)):
        errors.append('missing or duplicate i.MX6 J5 watchdog timer set')
    if any(accepted not in (response - 1, response)
           for _, _, response, accepted, _ in samples):
        errors.append('outstanding prior watchdog reply at timer set')
    if any(a[1] >= b[1] for a, b in zip(samples, samples[1:])):
        errors.append('J5 clock stalled between watchdog timer sets')
    return errors


def watchdog_errors(board, sent, accepted):
    """Check every reply even when neither EDMA nor endurance mode is selected."""
    errors = []
    sequences = re.findall(r'Native watchdog accepted sequence=(\d+) response=', board)
    if len(sequences) != accepted or any(int(seq) != i for i, seq in enumerate(sequences, 1)):
        errors.append('gap in native watchdog sequence')
    if sent != accepted:
        errors.append('unconfirmed native watchdog response')
    return errors


def factory_errors(filesystem, imx):
    """Check guest mount evidence and the saved host image independently."""
    errors = []
    if not pq_disk.mounted(imx.encode()):
        errors.append('missing P0478T QNX6 partition mount')
    if not re.search(r'^LABFS-MOUNTED$.*^LABFS-CLOSED$', imx, re.M | re.S) or any(
            marker in imx for marker in ('LABFS-FAILED', 'LABFS-ERROR:')):
        errors.append('unclean factory volume shutdown')
    path = Path(filesystem.get('path') or '')
    if not filesystem.get('saved') or path.suffix != '.qnx6':
        errors.append('missing QNX6 checkpoint')
    else:
        try:
            pq_disk.validate(path)
        except (OSError, ValueError) as exc:
            errors.append(str(exc))
    return errors


def check(folder, extended=False, peripherals=False, restored=False, radio_cycle=False, native_audio=False, expect_am=None, expect_restored_am=None, factory=False,
          sweeps=1, *, archived=False):
    summary = json.loads((folder/'summary.json').read_text())
    if archived:
        # Only the station-memory test replaces this checkpoint again on a
        # later boot. Offline replay must inspect the matching disk and SPI.
        summary['filesystem']['path'] = str(folder/'checkpoint.qnx6')
    shims = (folder/'shims.json').read_text()
    imx = separate_shutdown_markers((folder/'console.txt').read_text(errors='replace'))
    board = separate_traces((folder/'j5.log').read_text(errors='replace'))
    status = (folder/'j5-status.txt').read_text().strip()
    print(folder.name, status)
    match = re.fullmatch(r'PCIe link=2 TX=(\d+) RX=(\d+) GPIO=(\d+)/(\d+) '
                         r'watchdog responses=(\d+) accepted=(\d+) CarCom=(\d+)/(\d+)', status)
    if not match or min(map(int, match.groups())) == 0:
        return ['missing two-way PCIe or service traffic']
    ticks = max(map(int, re.findall(r'M3-1 slice (\d+) pc', board)), default=0)
    errors = validate(board, ticks) + validate_dsp(board, ticks)
    errors += validate_services(board, imx, *map(int, match.groups()[4:]))
    if '/proc/boot/tsd.lab J5 and i.MX6 RTC' in shims:
        errors += rtc_errors(imx, board)
    if not native_audio:
        errors += radio_startup_errors(imx)
    if factory:
        errors += factory_errors(summary.get('filesystem', {}), imx)
    if expect_restored_am is not None:
        restored = True
        expect_am = expect_restored_am
    if expect_am is not None:
        station_errors = am_errors(board, expect_am)
        if expect_restored_am is not None:
            station_errors += restore_am_errors(imx, expect_am, folder)
            if not station_errors:
                print(f'AM startup selection and final foreground tune agree at {expect_am} kHz')
        errors += station_errors
    if native_audio:
        guarded = 'board.dylib INTCPS masked claims' in shims
        routed = 'board.dylib INTCPS IRQ entry' in shims
        if guarded or routed or 'Lower IRQ before clearing SIR' in shims:
            interrupts = intc_sample(board)
            errors += intc_errors(interrupts, ticks, guarded=guarded or routed, routed=routed)
            if interrupts:
                print('A8 interrupt claims={claims} spurious={spurious} '
                      'late host releases={late_release}'.format(**interrupts))
                if 'entries' in interrupts:
                    print('A8 IRQ entries={entries} delivered={delivered} '
                          'blocked at entry={refused}'.format(**interrupts))
                if 'masked' in interrupts:
                    print('A8 masked claims={masked} early reentry={nested} '
                          'retired late vectors={retired}'.format(**interrupts))
        if 'board.dylib and j5.py AudioClient' in shims:
            errors += audio_client_errors(board)
            client = audio_client_sample(board)
            if client:
                print('AudioClient {replies}/{requests} replies, {retries} retries, '
                      'max {max_ticks} J5 ticks'.format(**client))
        if 'TechnisatDsi P0478T NAR tuner coding' in shims:
            errors += nar_coding_errors(imx)
        if 'TechnisatDsi and pqclock.so' in shims:
            if 'TS-VAULT-CLOCK' not in imx or 'TS-VAULT-ERROR' in imx or 'TS-VAULT-TIMEOUT' in imx:
                errors.append('missing or stalled PersMaster clock bridge')
        if 'ts.dylib, manual.sh and DSIPersistence.flushSQLDatabase' in shims:
            errors += radio_flush_errors(board, (folder/'calls.log').read_text(errors='replace'), imx)
        if 'board.dylib PersMaster and ts.dylib quit' in shims:
            disk = Path(summary.get('filesystem', {}).get('path') or '')
            station = pq_disk.saved_radio(disk, nar='TechnisatDsi P0478T NAR tuner coding' in shims) if disk.suffix == '.qnx6' else None
            errors += radio_save_errors(board, (folder/'calls.log').read_text(errors='replace'),
                                        (folder/'pq-radio-saving').is_file(), station)
            if expect_am is not None and station != expect_am:
                errors.append('final selection differs from the active QNX6 AM station')
        if 'board.dylib M3 exception return' in shims:
            errors += m3_activity_errors(board, ticks)
        errors += audio_errors(board, imx, require_mcasp='board.dylib McASP GBLCTL' in shims)
        errors += dma_errors(board, required='board.dylib CH8 timing' in shims)
        dma = dma_samples(board)
        if dma:
            print('EDMA zero-byte events=%d amplifier mismatches=%d/%d' % dma[-1])
        clocks = dsp_clocks(board)
        if clocks:
            print('DSP TSC start=%d last TSCH=%d' % (clocks[0][1], clocks[-1][0]))
            if extended and not clock_errors(board):
                errors += clock_errors(board, extended=True)
        if 'board.dylib J5e.Radio FM timing' in shims:
            spans = fm_intervals(board)
            errors += fm_interval_errors(spans, extended, radio_cycle)
            for path, elapsed in spans.items():
                if elapsed:
                    print(f'{path} FM mute through quality n={len(elapsed)} max={max(elapsed)} J5 ticks')
        if 'board.dylib J5e.Radio AM timing' in shims:
            errors += am_response_errors(board, sweeps if extended else 0)
            am_times = am_intervals(board)
            if am_times:
                print(f'background AM mute through response n={len(am_times)} max={max(am_times)} J5 ticks')
        scan_count = len(background_sweep(board))
        print('Distinct background FM frequencies=', scan_count)
        if extended:
            scan = board.encode()
            print('Full 0x61 FM/AM sweeps=', completed_sweeps(scan))
            traced = 'board.dylib J5e.Radio DigitalBandScan_Init' in shims
            # Select the expected AM step from diagnosis, never by
            # inferring a convenient band plan from the scan itself.
            coding = applied_coding(imx)
            nar_am = bool(coding and bytes.fromhex(coding[-1])[9] >> 4 == 2)
            errors += scan_gaps(scan, sweeps, require_list=traced, nar_am=nar_am)
            if 'board.dylib J5e.Radio FM timing' in shims:
                errors += fm_command_errors(board)
        if scan_count < 2 and not radio_cycle:
            errors.append('no background FM sweep on 0x61')
        # A menu label can survive independently of the foreground tuner.
        # Print the observation even when a different check also failed.
        counters = re.findall(r'EDMA=(\d+) clears=(\d+)', board)
        tunes = re.findall(r'PQ tuner 0x63 (FM|AM) tune=(\d+)\b', board)
        if counters:
            print('DSP EDMA=%s clears=%s' % counters[-1])
        timeouts = re.findall(r'ccnt_timeouts=(\d+)', board)
        if timeouts:
            print('DSP CCNT timeouts at last sample=' + timeouts[-1])
            before, ready, _ = board.partition('J5e.AudioMgr.ready')
            initial = re.findall(r'ccnt_timeouts=(\d+)', before)
            if ready and initial:
                print('CCNT increases since last pre-ready sample=', int(timeouts[-1]) - int(initial[-1]))
        if early_ccnt_pair(board):
            print('Startup FAILED on two 20 ms CH36 waits before first setup. No later CCNT failures.')
        samples = timing_samples(board)
        if samples:
            print('CH36 frames=%d CCNT before setup=%d total=%d' % samples[-1][:3])
            for i, label in enumerate(('AudioOut', 'AudioAmpOut', 'AudioMost')):
                row = samples[-1]
                print(label, 'waits=%d timeouts=%d max_us=%d' % (row[3+i], row[6+i], row[9+i]))
        for task in ('AudioMost', 'AudioOut', 'AudioAmpOut'):
            print(task, 'missed deadlines=', board.count(f'[{task}] Semaphore pend more than 15ms'))
        print('Radio error actions AM=%d FM=%d, FMHdSingle log errors=%d' %
              (board.count('PQ tune error band=AM'), board.count('PQ tune error band=FM'),
               board.count('action_TuneFrequencyFMHdSM_SetTuneError')))
        if tunes:
            print('Foreground 0x63 %s tune=%s' % tunes[-1])
    errors += watchdog_errors(board, int(match[5]), int(match[6]))
    host = folder/'qemu.log'
    traced = 'imx.dylib CPU root watchdog trace' in shims
    if traced or host.is_file():
        log = host.read_text(errors='replace') if host.is_file() else ''
        errors += timer_errors(log, int(match[5]), required=traced)
        arms = timer_samples(log)
        if arms:
            print('i.MX6 J5 timer sets=%d expirations=%d longest host interval=%d ms' %
                  (len(arms), log.count('PQ iMX watchdog expired'), max(row[-1] for row in arms)))
    if radio_cycle:
        errors += radio_cycle_errors(board)
    if peripherals or restored or radio_cycle or native_audio:
        errors += vault_errors(board, imx, restored)
        if extended and not re.search(r'^PQ-RADIO-PRESENT$', imx, re.M):
            errors.append('missing radio LearnMemoryAm.bin after extended run')
        if restored and not summary.get('filesystem', {}).get('resumed'):
            errors.append('expected a resumed profile')
        report = folder/'tuner-status.txt'
        tuner = report.read_text().strip() if report.is_file() else ''
        print(tuner)
        errors += tuner_errors(tuner)
        errors += peripheral_errors(board, summary.get("filesystem", {}))
    if extended:
        errors += validate_endurance(board, ticks)
        if not summary.get('interaction_verified'):
            # Recheck pre-existing captures whose original matcher only
            # recognized the factory frequency. Keep the raw report intact.
            from technisat import visual_status
            calls = folder/'calls.log'
            events = []
            if calls.is_file() and summary.get('variant') in ('nav', 'plus'):
                events = visual_status(summary['variant'], summary.get('gl_frames', []),
                                       calls.read_text(errors='replace'), (folder/'console.txt').read_bytes())['events']
            seen = {e['context'] for e in events if e.get('logged') and e.get('frame')
                    and (folder/e['frame']).is_file()}
            if not {'Menu', 'Tuner'} <= seen:
                errors.append('missing Menu and Tuner interaction')
            else:
                print('Verified tuner controls and Menu from saved captures')
    if ticks < 24000:
        errors.append('short session')
    if 'tsd.mibstd2.cpu.root -main=10.200.1.2' not in imx or 'labj5.so' in shims:
        errors.append('native CPU root')
    checks = summary['checks'].copy()
    for name in ('mibmain', 'root'):
        if checks.get(name) is False and serial_identity(imx, name):
            print('Verified complete interleaved pidin row for', name)
            checks[name] = True
    if checks.get('capture') is False and '\nFRAME-EXIT:0\n' in imx and summary.get('variant') in ('nav', 'plus'):
        # Recheck interleaved legacy evidence without altering the run.
        from tempfile import TemporaryDirectory
        from technisat import extract_frames
        windows = 3 if summary['variant'] == 'nav' else 1
        expected = {f'win-{w}-{i}.bmp' for w in range(windows) for i in (1, 2, 3)}
        with TemporaryDirectory() as tmp:
            if expected <= extract_frames(Path(tmp), imx).keys():
                checks['capture'] = True
                print('Verified all screen buffers from the original UART stream')
    if not all(checks.values()) or not checks.get('checkpoint') or not checks.get('input_ready'):
        errors.append('desktop checks')
    if not any(e.get('logged') and e.get('context') == 'Menu' and e.get('frame')
               and (folder/e['frame']).is_file() for e in summary['events']):
        errors.append('MENU event with captured frame')
    return errors


if __name__ == '__main__':
    check_network()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--factory', action='store_true',
                        help='require all three QNX6 mounts, clean close and a valid saved disk')
    parser.add_argument('--extended', action='store_true',
                        help='require 300000 slices, sustained replies and radio/menu input')
    parser.add_argument('--sweeps', type=int,
                        help='minimum FM and AM sweep pairs for --extended --native-audio (default 1)')
    parser.add_argument('--peripherals', action='store_true',
                        help='check PQ tuner requests and the corresponding saved profile')
    parser.add_argument('--require-vault-restore', action='store_true',
                        help='also require the saved J5 vault before Qnet startup and run peripheral checks')
    parser.add_argument('--radio-cycle', action='store_true',
                        help='require a background FM sweep, foreground FM then AM and peripheral checks')
    station = parser.add_mutually_exclusive_group()
    station.add_argument('--expect-restored-am', type=int, metavar='KHZ',
                         help='require vault and radio restore, startup AM selection and final foreground tune')
    station.add_argument('--expect-am', type=int, metavar='KHZ',
                        help='require this final AM frequency on the foreground tuner')
    parser.add_argument('--native-audio', action='store_true',
                        help='require AudioMgr readiness, EDMA delivery and guest clears, and continuous watchdog replies')
    parser.add_argument('folders', type=Path, nargs='+')
    args = parser.parse_args()
    if args.sweeps is not None and not (args.sweeps > 0 and args.extended and args.native_audio):
        parser.error('Use a positive --sweeps count with --extended --native-audio')
    failed = False
    for folder in args.folders:
        errors = check(folder, args.extended, args.peripherals, args.require_vault_restore,
                       args.radio_cycle, args.native_audio, args.expect_am, args.expect_restored_am,
                       args.factory, sweeps=args.sweeps or 1)
        print(', '.join(errors) if errors else 'Passed')
        failed |= bool(errors)
    sys.exit(failed)
