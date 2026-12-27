import subprocess
import tempfile
import unittest
from pathlib import Path

from desktop import settings
from shims import pq_nv


class Peripherals(unittest.TestCase):
    def test_pq_radio_defaults_and_overrides(self):
        import os
        import runpy
        from unittest.mock import patch
        from technisat import pq_board_coding
        check = runpy.run_path(str(Path(__file__).parent / 'scripts/check-pq-desktop.py'))['nar_coding_errors']
        with patch.dict(os.environ, MIBLAB_PQ_NATIVE_AUDIO='1', MIBLAB_PQ_EDMA_IRQ='1'):
            raw = pq_board_coding(True, {})
            self.assertEqual((len(raw), raw[9]), (25, 0x22))
            self.assertEqual((raw[19] & 0x10, raw[24] & 6), (0x10, 6))
            self.assertEqual(pq_board_coding(True, {'menu': bytes(60)}), raw)
            self.assertIsNone(pq_board_coding(False, {}))
            self.assertIsNone(pq_board_coding(True, {'coding': bytes(25)}))
            os.environ['MIBLAB_PQ_EDMA_IRQ'] = '0'
            self.assertEqual(pq_board_coding(True, {}), raw)
            self.assertIsNone(pq_board_coding(False, {}))
        coding = 'LAB-CODING-APPLIED ' + raw.hex().upper() + '\n'
        fm = 'BAND_SETTINGS_FM_TUNER_NAR (2)'
        self.assertFalse(check(coding + fm))
        for invalid in (fm, coding, coding + coding + fm,
                        coding.replace('852212', '851112') + fm):
            self.assertTrue(check(invalid))

    def test_interleaved_asl_coding_and_diagnostic(self):
        import runpy
        from technisat import pq_board_coding
        suite = runpy.run_path(str(Path(__file__).parent / 'scripts/check-pq-desktop.py'))
        record = pq_board_coding(True, {}).hex().upper()
        marker = 'LAB-CODING-APPLIED ' + record
        error = ('38831000000  ERROR [0x1, 0x400000, 0xe6c15f22] '
                 'DIAGNOSTIC data ns/key 52166966/209 invalid length: 0\r\n')
        fm = 'BAND_SETTINGS_FM_TUNER_NAR (2)'
        self.assertEqual(suite['applied_coding'](marker + error), [record])
        check = suite['nar_coding_errors']
        self.assertFalse(check(marker + error + fm))
        for invalid in (marker + '0' + error, marker[:-1] + error, marker + error[:24],
                        marker + '12345678901', marker + error + marker + error,
                        marker.replace('852212', '851112') + error):
            with self.subTest(invalid=invalid):
                self.assertTrue(check(invalid + fm))

    def test_fm_replay_needs_both_receivers(self):
        import runpy
        match = runpy.run_path(str(Path(__file__).parent / 'scripts/test-pq-appkit.py'))['fm_match']
        req = b'PQ DSI AMFM selectStation kHz=99700 tick=53058\n'
        fg = b'PQ tuner 0x63 FM tune=9970\n'
        other = b'PQ tuner 0x62 FM tune=9970\n'
        with tempfile.TemporaryDirectory() as home:
            log = Path(home)/'j5.log'
            good = req + other + fg + req
            log.write_bytes(good)
            self.assertTrue(match(log, 0, True))
            self.assertFalse(match(log, 0, False))
            self.assertFalse(match(log, len(req), True))
            for bad in (fg + other, req + fg, req + other, other + req + fg,
                        req.replace(b'99700', b'99800') + good,
                        good + other.replace(b'9970', b'9990'),
                        good + fg.replace(b'9970', b'9990'),
                        good + fg.replace(b'9970', b'8830') + fg,
                        good + other.replace(b'9970', b'8830') + other):
                log.write_bytes(bad)
                self.assertFalse(match(log, 0, True))
            log.write_bytes(req.replace(b'Station', b'Frequency') + other + fg)
            self.assertTrue(match(log, 0, False))

    def test_fm_startup_tracks_real_commands_even_without_j9_verbose_trace(self):
        import runpy
        check = runpy.run_path(str(Path(__file__).parent/'scripts/test-pq-appkit.py'))['fm_startup']
        req = b'PQ DSI AMFM selectStation kHz=99700 tick=30048\n'
        rf = b'PQ tuner 0x62 FM tune=9970\nPQ tuner 0x63 FM tune=9970\n'
        hd = b'dsiAMFMTunerUpdateHdMode in StateAmFmTop  hdMode: 1  validflag: 1\r\n'
        log = b'PQ-VAULT-RESTORED\r\n' + hd
        line = (b'selectStation() called in dsiAMFMTunerUpdateHdMode in StateAmFmTop  '
                b'CurrentStation: FM Station \x27\x27  f: 99700 dbID: -1\n')
        with tempfile.TemporaryDirectory() as home:
            path = Path(home)/'j5.log'
            path.write_bytes(req + rf)
            self.assertTrue(check(path, log + line))
            self.assertFalse(check(path, log))
            path.write_bytes(req + rf + req)
            self.assertFalse(check(path, log))
            path.write_bytes(req + rf + req.replace(b'30048', b'30752'))
            self.assertTrue(check(path, log))
            for bad in (hd, log.replace(b'VAULT', b'RADIO'), log.replace(b'validflag: 1', b'validflag: 0'),
                        log + b'LIVE-INPUT:78\n', log + line.replace(b'99700', b'88300') + line,
                        log + line.replace(b'FM Station', b'AM Station')):
                self.assertFalse(check(path, bad))
            with path.open('ab') as stream:
                stream.write(req.replace(b'Station', b'Frequency'))
            self.assertFalse(check(path, log + line))

    def test_band_history_rejects_factory_fallback_and_manual_retunes(self):
        import runpy
        suite = runpy.run_path(str(Path(__file__).parent/'scripts/test-pq-appkit.py'))
        check = suite['memory_errors']
        fm = b'PQ DSI AMFM selectStation kHz=99700 tick=70000\n'
        receivers = b'PQ tuner 0x62 FM tune=9970\nPQ tuner 0x63 FM tune=9970\n'
        am = b'PQ DSI AMFM selectStation kHz=1170 tick=51000\nPQ tuner 0x63 AM tune=1170\n'
        with tempfile.TemporaryDirectory() as home:
            log = Path(home)/'j5.log'
            for step, trace in ((2, am + fm + receivers), (3, fm + receivers + am), (4, am)):
                log.write_bytes(trace)
                self.assertFalse(check(log, step))
            for bad in (b'', am, am+fm, fm+receivers,
                        am+fm.replace(b'Station', b'Frequency')+receivers,
                        am+fm.replace(b'99700', b'88300')+receivers,
                        am+fm+receivers+am):
                log.write_bytes(bad)
                self.assertTrue(check(log, 2))

    def test_stock_audio_proxy(self):
        from shims.technisat import local_services
        for v, mount, audio in [('nav', 'MountJxe', 'AudioMgr'), ('plus', 'MountHMI', 'audio')]:
            body = f"""service iMX6.{mount}
service iMX6.DispMg
service dsi.root
service dsi.early_apps
   requires dsi.root
   autostart yes
service dsi.picturestore
   requires dsi.media
proxyservice iMX6.{audio}
   proxy J5e.AudioMgr J5e
""".encode()
            for name in 'audio tuner media address car blue phone mirrorlink smartphone'.split():
                body += f'service dsi.{name}\n'.encode()
            self.assertNotIn(b'J5e.AudioMgr', local_services(body, v))
            active = local_services(body, v, native=True)
            self.assertIn(f'service dsi.audio\n   requires iMX6.{audio}\n'.encode(), active)
            self.assertIn(b'service dsi.tuner\n   requires dsi.root\n', active)
            with self.assertRaises(ValueError):
                local_services(body.replace(b'J5e.AudioMgr', b''), v, native=True)

    def test_station_save_evidence(self):
        import runpy
        check = runpy.run_path(str(Path(__file__).parent/'scripts/check-pq-desktop.py'))['radio_save_errors']
        start = 'PQ DSI AMFM selectStation kHz=88300 tick=1\n'
        select = 'PQ DSI AMFM selectStation kHz=540 tick=10\nPQ radio save pending kHz=540 tick=10\n'
        tune = 'PQ DSI AMFM selectFrequency kHz=1170 tick=11\nPQ radio save pending kHz=1170 tick=11\n'
        write = 'PQ radio save write kHz=1170 tick=1000\n'
        flush = 'PQ radio save flushed kHz=1170 tick=4100\n'
        end = 'PQ radio save settled kHz=1170 tick=9201\n'
        calls = 'PQ waiting for radio save tick=400\nlive key 99\n'
        boot = start + select + tune + write + flush + end
        self.assertFalse(check(start, '', False))
        self.assertFalse(check(boot, calls, True))
        self.assertFalse(check(boot, 'live key 99\n', False))
        for bad in (boot.replace(write, ''), boot.replace(flush, ''), boot.replace(end, ''),
                    boot.replace('pending kHz=540', 'pending kHz=560'),
                    boot.replace('tick=9201', 'tick=5950'),
                    boot.replace('flushed', 'failed'), boot.replace('tick=10\n', 'tick=9\n', 1),
                    boot.replace(tune, ''), boot.replace('write', 'invalid')):
            self.assertTrue(check(bad, calls, True))
        self.assertTrue(check(boot, calls.replace('400', '10100'), True))
        self.assertTrue(check(boot, calls, False))
        self.assertTrue(check(boot, '', True))
        quiet = 'PQ radio save quiet kHz=1170 tick=10011\n'
        verified = 'PQ radio save verified kHz=1170 tick=15011\n'
        wait = start + select + tune
        self.assertFalse(check(wait + quiet + verified, calls, True, 1170))
        self.assertFalse(check(wait + quiet + write.replace('=1000', '=11100') +
                              flush.replace('=4100', '=12200') + end.replace('=9201', '=16600'),
                              calls, True))
        for bad in (verified, quiet, quiet + verified + verified, quiet + quiet + verified,
                    quiet.replace('10011', '10010') + verified,
                    quiet + verified.replace('15011', '10008'),
                    quiet + verified.replace('15011', '15010'), write + quiet + verified):
            self.assertTrue(check(wait + bad, calls, True, 1170))
        self.assertTrue(check(wait + quiet + verified, calls, True, 88300))
        self.assertTrue(check(wait + quiet + verified, '', False, 1170))
        overlap = write.replace('save write', 'save overlap')
        self.assertTrue(check(wait + write + overlap + flush + end, calls, True))
        self.assertTrue(check(wait + overlap + quiet + verified, calls, True, 1170))
        self.assertFalse(check(wait + write + overlap + quiet.replace('10011', '11000') +
                               verified.replace('15011', '16000'), calls, True, 1170))

    def test_dsi_flush_required_only_on_stale_quit(self):
        import runpy
        check = runpy.run_path(str(Path(__file__).parent/'scripts/check-pq-desktop.py'))['radio_flush_errors']
        wait = 'PQ waiting for radio save tick=655000\n'
        a = 'PQ request DSI flush tick=655001 epoch=615065\n'
        b = 'PQ request DSI flush tick=667052 epoch=655050\n'
        ack = 'PQ DSI flushSQLDatabase tick=655050\n'
        second = 'PQ DSI flushSQLDatabase tick=667100\n'
        done = 'live key 99\n'
        imx = 'TS-VAULT-FLUSH\n'
        self.assertFalse(check('', '', ''))
        self.assertFalse(check(ack + second, wait + a + b + done, imx * 2))
        self.assertTrue(check(ack, wait + a + b + done, imx * 2))
        self.assertTrue(check(ack, wait + a + done, ''))
        self.assertTrue(check(ack, wait + done + a, imx))
        self.assertTrue(check(ack, wait + a.replace('615065', '650000') + done, imx))
        self.assertTrue(check(ack + second, wait + 2*a + done, imx * 2))
        self.assertTrue(check(ack, wait + a + done, 2*imx))
        self.assertTrue(check(ack, wait + a + done,
                              imx + 'wrong thread! org.dsi.ifc.persistence.DSIPersistence[0].flushSQLDatabase'))

    def test_background_am_response(self):
        import runpy
        check = runpy.run_path(str(Path(__file__).parent/'scripts/check-pq-desktop.py'))['am_response_errors']
        normal = 'PQ AM background mute=217269 response=217407\n'
        self.assertFalse(check(normal))
        self.assertFalse(check('PQ AM background mute=4294967284 response=10\n'))
        self.assertTrue(check(normal.replace('217407', '217469')))
        self.assertTrue(check(normal + 'PQ AM background missing response mute=1 tick=4\n'))
        self.assertTrue(check(normal, 1))

    def test_disk_confirmation_requires_a_later_flush(self):
        import runpy
        check = runpy.run_path(str(Path(__file__).parent/'scripts/test-pq-audio.py'))['save_proof_errors']
        j5 = ('PQ radio save quiet kHz=1170 tick=11000\n'
              'PQ radio save verified kHz=1170 tick=25500\n')
        host = 'QNX6 radio selection verified kHz=1170 quiet=11000 first=20100 flush=25100\n'
        self.assertFalse(check(j5, host))
        self.assertFalse(check('', ''))
        for bad in ('', host + host, host.replace('1170', '88300'),
                    host.replace('11000', '10999'), host.replace('20100', '10999'),
                    host.replace('25100', '25099'), host.replace('25100', '25501')):
            self.assertTrue(check(j5, bad))
        self.assertTrue(check('', host))

    def test_vault_requires_the_active_band_and_complete_declaration(self):
        import gzip
        import struct
        from shims.pq_disk import radio_from_vault

        def declaration(band=0, fm=99700, am=1170, version=1, length=284):
            b = bytearray(length)
            struct.pack_into('>IH', b, 0, length-4, version)
            for p, value in ((18, band), (60, fm), (165, am)):
                struct.pack_into('>I', b, p, value)
            return b'\x0b\x16\x21\x2c' + gzip.compress(b)

        schema = declaration(length=1110)
        layout = struct.pack('<I', len(schema)) + schema
        plan = b'7BMX' + bytes(12) + struct.pack('>II', 1, 1) + bytes(8)

        def vault(payload, key=0x101000000, duplicates=1, header=layout, common=plan):
            row = struct.pack('<IQI', 5052, key, len(payload)) + payload
            shared = struct.pack('<IQI', 5052, 0x1ff000000, len(common)) + common
            group = struct.pack('<I', duplicates+1) + row * duplicates + shared
            outer = b'5052 0 %d ' % len(header) + header + b'\n' if header else b''
            return (b'5000 1 3 A\nB\n' + outer + b'2147483748 6402 %d ' % len(group) +
                    group + b'\n2147483656 2147483656 4 tail\n')

        self.assertEqual(radio_from_vault(vault(declaration())), 1170)
        self.assertEqual(radio_from_vault(vault(declaration(1))), 99700)
        raw = declaration()
        good = vault(raw)
        self.assertEqual(radio_from_vault(good, nar=True), 1170)
        legacy = vault(raw, common=plan[:16] + struct.pack('>II', 2, 0) + bytes(8))
        self.assertEqual(radio_from_vault(legacy), 1170)
        self.assertIsNone(radio_from_vault(legacy, nar=True))
        for bad in (vault(raw, header=b''), vault(raw, header=layout[:-2]),
                    vault(raw, header=bytes(4)+schema), vault(raw, common=bytes(32)),
                    vault(raw, common=b''), b'', good[:-1], good + good, good.replace(b'6402', b'6403'),
                    vault(raw, key=0x1ff000000), vault(raw, duplicates=2),
                    vault(raw[:-1]), vault(raw + b'x'), vault(raw[:-1] + bytes([raw[-1] ^ 1])),
                    vault(declaration(version=2)), vault(declaration(band=2)),
                    vault(declaration(fm=1170, band=1)), vault(declaration(am=88300)),
                    vault(declaration(length=200000)), vault(raw[4:])):
            self.assertIsNone(radio_from_vault(bad))

    def test_stale_station_cannot_authorize_quit(self):
        from j5 import DesktopBoard
        from unittest.mock import patch
        import struct
        with tempfile.TemporaryDirectory() as tmp:
            board = DesktopBoard.__new__(DesktopBoard)
            board.directory = Path(tmp)/'work'
            board.events = bytearray(4096)
            board.nar = True
            struct.pack_into('<II', board.events, 144, 1170, 12400)
            def proof():
                board.next_station_read = 0
                board.check_station()
                return struct.unpack_from('<I', board.events, 152)[0]
            with patch('shims.pq_disk.saved_radio', return_value=1170) as read:
                self.assertEqual(proof(), 0)
                read.assert_not_called()
                (Path(tmp)/'pq-radio-saving').touch()
                read.return_value = 88300
                self.assertEqual(proof(), 0)
                read.return_value = None
                self.assertEqual(proof(), 0)
                def superseded(path, *, nar):
                    struct.pack_into('<II', board.events, 144, 540, 24000)
                    return 1170
                read.side_effect = superseded
                self.assertEqual(proof(), 0)
                read.side_effect = None
                read.return_value = 540
                struct.pack_into('<I', board.events, 68, 28000)
                self.assertEqual(proof(), 0)
                for tick in (0, 24000, 28000, 32999):
                    struct.pack_into('<I', board.events, 156, tick)
                    self.assertEqual(proof(), 0)
                struct.pack_into('<I', board.events, 156, 33000)
                read.return_value = None
                self.assertEqual(proof(), 0)
                read.return_value = 540
                struct.pack_into('<I', board.events, 68, 33001)
                self.assertEqual(proof(), 0)
                self.assertEqual(proof(), 0)
                struct.pack_into('<I', board.events, 156, 38001)
                self.assertEqual(proof(), 24000)
                read.reset_mock()
                self.assertEqual(proof(), 24000)
                read.assert_not_called()

    def test_station_write_and_deferred_quit(self):
        # Compile the exact paired observer and quit handler. A queued
        # quit must not suspend the guest while it finishes its own save.
        src = r"""
#include <assert.h>
#include <stdio.h>
#include <string.h>
#include "pq_save.h"
#define LAB_AUDI 0
#define LAB_MMX 0
static FILE *calls;
static int loadguest(unsigned a, void *b, unsigned n) { return 0; }
static void putguest(unsigned a, void *b, unsigned n) { assert(0); }
static void word(unsigned a, unsigned b) { assert(0); }
#include "gl/input.h"

static const uint64_t station = 0x101000000ULL, item = 5052ULL << 32;
static void request(const char *message) {
    FILE *f = fopen("../key.txt", "wx");
    assert(f);
    fputs(message, f);
    assert(!fclose(f));
}

int main(void) {
    PqSave s = {0};
    assert(!pq_select(&s, 88300, 1) && !pq_select(&s, 88300, 1));
    assert(!pq_observe(&s, PQ_NS, 100, 5052, 1000));
    assert(!pq_observe(&s, PQ_KEY, 104, station, 1000));
    assert(pq_select(&s, 540, 10) && !pq_select(&s, 540, 10));
    assert(s.state == PQ_SELECTED);
    pq_observe(&s, PQ_NS, 100, 5050, 20);
    assert(!pq_observe(&s, PQ_KEY, 104, station, 20));
    pq_observe(&s, PQ_NS, 100, 5052, 21);
    assert(!pq_observe(&s, PQ_KEY, 108, station, 21));
    pq_observe(&s, PQ_NS, 100, 5052, 22);
    assert(!pq_observe(&s, PQ_KEY, 104, 0x1ff000000ULL, 22));
    assert(s.state == PQ_SELECTED);
    pq_observe(&s, PQ_NS, 100, 5052, 30);
    assert(!strcmp(pq_observe(&s, PQ_KEY, 104, station, 30), "write"));
    pq_observe(&s, PQ_ITEM, 512, item, 31);
    assert(pq_select(&s, 1170, 32));
    assert(!pq_observe(&s, PQ_RESULT, 480, 1, 33));  // stale flush
    pq_observe(&s, PQ_NS, 100, 5052, 34);
    assert(!strcmp(pq_observe(&s, PQ_KEY, 104, station, 34), "write"));
    pq_observe(&s, PQ_ITEM, 512, 5051ULL << 32, 35);
    assert(!pq_observe(&s, PQ_RESULT, 480, 1, 6000));
    pq_observe(&s, PQ_ITEM, 512, item, 6001);
    assert(!pq_observe(&s, PQ_RESULT, 472, 1, 6002)); // other caller
    assert(!strcmp(pq_observe(&s, PQ_RESULT, 480, 0, 6003), "failed"));
    assert(!pq_observe(&s, PQ_RESULT, 480, 1, 12000));
    pq_observe(&s, PQ_ITEM, 512, item, 13000);
    assert(!strcmp(pq_observe(&s, PQ_RESULT, 480, 1, 13001), "flushed"));
    pq_observe(&s, PQ_NS, 100, 5052, UINT32_MAX-3999);
    pq_observe(&s, PQ_KEY, 104, station, UINT32_MAX-3999);
    assert(!pq_observe(&s, PQ_RESULT, 480, 1, 999));
    assert(!pq_observe(&s, PQ_RESULT, 480, 0, 1000));
    assert(s.state == PQ_STORED);
    assert(!strcmp(pq_observe(&s, PQ_RESULT, 480, 1, 1001), "settled"));
    assert(s.state == PQ_CLEAN);

    assert(pq_select(&s, 88300, 3000));
    assert(!pq_observe(&s, PQ_RESULT, 480, 1, 12999));
    assert(!pq_observe(&s, PQ_RESULT, 480, 0, 13000));
    assert(!strcmp(pq_observe(&s, PQ_RESULT, 480, 1, 13001), "quiet"));
    assert(!pq_confirm(&s, 13000));
    assert(pq_select(&s, 1170, 13002));
    assert(!pq_confirm(&s, 13001));
    assert(!strcmp(pq_observe(&s, PQ_RESULT, 480, 1, 23002), "quiet"));
    pq_observe(&s, PQ_NS, 100, 5052, 23003);
    pq_observe(&s, PQ_KEY, 104, station, 23003);
    assert(!pq_confirm(&s, 23002));
    assert(!pq_observe(&s, PQ_RESULT, 480, 1, 40000));
    assert(pq_select(&s, 88300, UINT32_MAX-99));
    assert(!strcmp(pq_observe(&s, PQ_RESULT, 480, 1, 9900), "quiet"));
    assert(pq_confirm(&s, 9900) && s.state == PQ_CLEAN);
    assert(!pq_confirm(&s, 9900));
    assert(pq_select(&s, 1170, 12000));
    assert(!strcmp(pq_observe(&s, PQ_RESULT, 480, 1, 22000), "quiet"));
    assert(!strcmp(pq_observe(&s, PQ_RESULT, 480, 0, 27000), "failed"));
    assert(!pq_confirm(&s, 22000));

    // A snapshot may clear a write made before the group was copied
    // out. Neither its own result nor an unrelated caller can prove
    // that the new selection is on disk.
    PqSave r = {0};
    const uint64_t snapshot = 0x8800, result = snapshot - 0x8130;
    assert(!pq_select(&r, 88300, 100));
    assert(pq_select(&r, 1170, 110));
    pq_observe(&r, PQ_COPY, snapshot, item, 2000);
    pq_observe(&r, PQ_COPY, snapshot + 256, item, 2001);
    pq_observe(&r, PQ_RESULT, result + 256, 1, 2002);
    pq_observe(&r, PQ_NS, 100, 5052, 2044);
    assert(!strcmp(pq_observe(&r, PQ_KEY, 104, station, 2044), "overlap"));
    pq_observe(&r, PQ_ITEM, result + 32, item, 2150);
    assert(!pq_observe(&r, PQ_RESULT, result, 1, 2300));
    assert(!pq_observe(&r, PQ_RESULT, result, 1, 12043));
    assert(r.state == PQ_SELECTED);
    assert(!strcmp(pq_observe(&r, PQ_RESULT, result, 1, 12044), "quiet"));
    pq_observe(&r, PQ_NS, 100, 5052, 18000);
    assert(!strcmp(pq_observe(&r, PQ_KEY, 104, station, 18000), "write"));
    assert(!pq_confirm(&r, 12044));
    pq_observe(&r, PQ_ITEM, result+32, item, 18100);
    assert(!strcmp(pq_observe(&r, PQ_RESULT, result, 1, 18200), "flushed"));
    assert(!strcmp(pq_observe(&r, PQ_RESULT, result, 1, 23000), "settled"));

    // Reproduce the observed late DSI select following a snapshot write.
    pq_observe(&r, PQ_COPY, snapshot, item, 132612);
    pq_observe(&r, PQ_NS, 100, 5052, 132656);
    assert(!pq_observe(&r, PQ_KEY, 104, station, 132656));
    assert(pq_select(&r, 88300, 132805));
    assert(!pq_observe(&r, PQ_RESULT, result, 1, 132933));
    assert(!strcmp(pq_observe(&r, PQ_RESULT, result, 1, 147610), "quiet"));
    assert(pq_confirm(&r, 147610));
    assert(pq_select(&r, 1170, 157610));
    pq_observe(&r, PQ_COPY, snapshot, item + 1, 157700);
    pq_observe(&r, PQ_NS, 100, 5052, 157704);
    assert(!strcmp(pq_observe(&r, PQ_KEY, 104, station, 157704), "write"));

    calls = tmpfile();
    assert(calls);
#if LAB_GL_ONLY
    int fd = open("events", O_CREAT | O_RDWR | O_EXCL, 0600);
    assert(fd >= 0 && !ftruncate(fd, 4096));
    close(fd);
    event_init();
    assert(RADIO_CHECKPOINT == 31 && RADIO_PENDING == 32);
    assert(VAULT_EPOCH == 42 && VAULT_BUSY == 43 && AM_BACKGROUND_MUTE == 44);
    assert(!pq_vault_busy(11230, 0, 0));
    assert(pq_vault_busy(110089, 110037, 1));
    assert(!pq_vault_busy(110406, 110037, 0));
    assert(pq_vault_busy(70021, 65039, 0));
    assert(!pq_vault_busy(70053, 70040, 0));
    assert(pq_vault_busy(5, UINT32_MAX - 4990, 0));
    assert(!pq_vault_busy(1000, UINT32_MAX - 4990, 0));
    assert(RADIO_KHZ == 36 && RADIO_QUIET == 37 && RADIO_VERIFIED == 38);
    assert(RADIO_FLUSH_TICK == 39 && IRQ_ACTIVE == 40 && IRQ_OFFER == 41);
    events[RADIO_CHECKPOINT] = 1;
    events[RADIO_PENDING] = 1;
#endif
    request("8\n");
    assert(nextkey(0) == 8);
    request("quit\n");
#if LAB_GL_ONLY
    assert(!nextkey(0) && !nextkey(0));
    assert(!access("../key.txt", F_OK) && !access("../live.ready", F_OK));
    assert(!access("../pq-radio-saving", F_OK));
    assert(!pq_vault_busy(630065, 615065, 0)); // short timer stopped
    events[VAULT_EPOCH] = 615065;
    events[M3_TICKS] = 627064;
    assert(!nextkey(0));
    events[M3_TICKS] = 627065;
    events[VAULT_BUSY] = 1;
    assert(!nextkey(0));
    events[VAULT_BUSY] = 0;
    assert(nextkey(0) == 96);
    assert(!nextkey(0));
    events[M3_TICKS] += 12000;
    events[VAULT_EPOCH] = events[M3_TICKS] - 1000;
    assert(!nextkey(0)); // another flush resumed
    for (unsigned i=0; i<3; i++) {
        events[M3_TICKS] += 12000;
        assert(nextkey(0) == 96);
        assert(!nextkey(0));
    }
    events[M3_TICKS] += 12000;
    assert(!nextkey(0));
    assert(!access("../key.txt", F_OK) && !access("../live.ready", F_OK));
    events[RADIO_PENDING] = 0;
#else
    assert(access("../pq-radio-saving", F_OK));
#endif
    assert(nextkey(0) == 99);
    assert(access("../key.txt", F_OK) && access("../live.ready", F_OK));
    fclose(calls);
}
"""
        for enabled in (0, 1):
            with self.subTest(pq=enabled), tempfile.TemporaryDirectory() as td:
                root = Path(td)
                work = root/'board'
                work.mkdir()
                exe = root/'check'
                subprocess.run(['clang', '-std=c11', '-Wall', '-Werror', '-I',
                                str(Path(__file__).resolve().parent/'shims'),
                                f'-DLAB_GL_ONLY={enabled}', '-x', 'c', '-', '-o', exe],
                               input=src, text=True, check=True)
                subprocess.run([exe], cwd=work, timeout=5, check=True)

    def test_busy_audio_shutdown(self):
        from technisat import audio_close
        close = audio_close(b'umount /mnt/persist || { echo LABFS-FAILED; exit 1; }\necho LABFS-CLOSED')
        with self.assertRaises(ValueError):
            audio_close(b'')
        for failures in (0, 1, 5, 6):
            shell = b"limit=" + str(failures).encode() + b"""
n=0
sleep() { :; }
umount() { n=$((n+1)); test "$n" -gt "$limit"; }
"""
            run = subprocess.run(['/bin/sh'], input=shell + close, capture_output=True)
            self.assertEqual(run.stdout.count(b'PQ-UNMOUNT-RETRY'), min(failures, 5))
            self.assertEqual(run.returncode, int(failures == 6))
            self.assertEqual(b'LABFS-CLOSED' in run.stdout, failures < 6)
            self.assertEqual(b'LABFS-FAILED' in run.stdout, failures == 6)

    def test_background_sweep(self):
        import runpy
        scan = runpy.run_path(str(Path(__file__).parent / 'scripts/check-pq-desktop.py'))['background_sweep']
        line = 'PQ tuner 0x61 FM tune=8775\n'
        self.assertEqual(scan(line * 2 + line.replace('61', '63') + line.replace('8775', '1')), {8775})
        self.assertEqual(scan(line + line.replace('8775', '8790')), {8775, 8790})

    def test_last_station(self):
        import runpy
        check = runpy.run_path(str(Path(__file__).parent / 'scripts/check-pq-desktop.py'))['am_errors']
        am = 'PQ tuner 0x63 AM tune=1287\n'
        self.assertFalse(check(am + 'PQ tuner 0x61 FM tune=8800', 1287))
        self.assertTrue(check(am + 'PQ tuner 0x63 FM tune=8800', 1287))
        self.assertTrue(check(am, 1044))
        self.assertTrue(check('', 1287))

    def test_am_restore(self):
        import runpy
        check = runpy.run_path(str(Path(__file__).parent / 'scripts/check-pq-desktop.py'))['restore_am_errors']
        profile = 'PQ-RADIO-RESTORED\n'
        tune = "selectStation() called in dsiAMFMTunerUpdateHdMode in StateAmFmTop  CurrentStation: AM Station ''  f: 1089 dbID: -1\n"
        self.assertFalse(check(profile + tune + 'LIVE-INPUT:78', 1089))
        self.assertTrue(check(profile + 'LIVE-INPUT:78\n' + tune, 1089))
        self.assertTrue(check(tune, 1089))
        self.assertTrue(check(profile + tune, 108))
        self.assertTrue(check(profile + tune, 1170))

    def test_preinput_am_does_not_require_optional_currentstation_log(self):
        import json
        import runpy
        from unittest.mock import patch
        app = runpy.run_path(str(Path(__file__).parent/'scripts/check-pq-desktop.py'))
        verify, evidence = app['restore_am_errors'], app['am_evidence']
        check = app['preinput_am']
        profile = 'PQ-VAULT-RESTORED\r\nPQ-RADIO-RESTORED\r\n'
        active = 'dsiAMFMTunerUpdateAvailability in stateAmFmActive  availability: 2  validflag: 1\n'
        hd = 'dsiAMFMTunerUpdateHdMode in StateAmFmTop  hdMode: {}  validflag: 1\n'
        imx = profile + active + hd.format(0) + hd.format(1)
        req = b'PQ DSI AMFM selectStation kHz=1170 tick=44719\n'
        init = b'PQ tuner 0x63 AM tune=1044\n'
        station = b'PQ tuner 0x63 AM tune=1170\n'
        tx = req + init + station
        self.assertTrue(check(imx, tx))
        for bad in (imx+'LIVE-INPUT:78', imx.replace(active, ''), imx.replace(hd.format(1), ''),
                    imx.replace('VAULT-', ''), imx.replace('RADIO-', ''),
                    imx+'selectStation() called in dsiAMFMTunerUpdateHdMode CurrentStation: AM Station f: 540\n'):
            self.assertFalse(check(bad, tx))
        for bad in (station, tx.replace(b'0x63', b'0x61'), tx.replace(b'Station', b'Frequency'),
                    tx.replace(b'1044', b'540'), req + init, tx+init+station, station + req):
            self.assertFalse(check(imx, bad))
        with tempfile.TemporaryDirectory() as tmp, patch.dict(evidence.__globals__, live_regions=lambda _:
                {'fm_controls': app['AM_1170_CONTROLS']}):
            folder = Path(tmp)
            frame = folder/'audio-resumed.png'
            frame.write_bytes(b'frame')
            prefix = imx.encode()
            (folder/'console.txt').write_bytes(prefix+b'LIVE-INPUT:78\n')
            (folder/'j5.log').write_bytes(tx+init)
            text = (folder/'console.txt').read_text()
            self.assertTrue(verify(text, 1170, folder))
            proof = evidence(folder, prefix, tx)
            (folder/'audio-preinput.json').write_text(json.dumps(proof))
            self.assertFalse(verify(text, 1170, folder))
            frame.write_bytes(b'changed')
            self.assertTrue(verify(text, 1170, folder))
            frame.write_bytes(b'frame')
            (folder/'j5.log').write_bytes(tx.replace(b'44719', b'40000'))
            self.assertTrue(verify(text, 1170, folder))

    def test_edma_opt_in(self):
        from unittest.mock import patch
        for audio in ('0', '1'):
            for irq in ('0', '1'):
                with patch.dict('os.environ', MIBLAB_PQ_NATIVE_AUDIO=audio, MIBLAB_PQ_EDMA_IRQ=irq):
                    self.assertEqual(pq_nv.edma_enabled(), audio == irq == '1')

    def test_m3_activity(self):
        import runpy
        script = runpy.run_path(str(Path(__file__).parent / 'scripts/check-pq-desktop.py'))
        errors = script['m3_activity_errors']
        def line(core, tick, systick, resumed, mailbox):
            return (f'NVIC M{core} SysTick={systick} PendSV={systick+5} intercore=8 '
                    f'ack=8 mailbox={mailbox} resumed={resumed}\n'
                    f'M3-{core} slice {tick} pc 8042d9f0\n')
        ok = (line(0, 500, 49, 151, 0) + line(1, 500, 49, 149, 0)
              + line(0, 1000, 100, 310, 3) + line(1, 1000, 100, 307, 0))
        self.assertFalse(errors(ok, 1400))
        for bad in (ok.replace('SysTick=100', 'SysTick=101'),
                    ok.replace('resumed=310', 'resumed=4001'), ok.replace('ack=8 mailbox=3', 'ack=8 mailbox=0'),
                    ok.replace('resumed=307', 'resumed=149'), ok.replace('resumed=307', 'resumed=100'),
                    ok.replace('M3-0 slice 1000', 'M3-1 slice 1000')):
            self.assertTrue(errors(bad, 1000))
        self.assertTrue(errors(ok, 1500))

    def test_audio_health(self):
        import runpy
        check = runpy.run_path(str(Path(__file__).parent / 'scripts/check-pq-desktop.py'))['audio_errors']
        ok = 'HWINFO status 42\nAudio Manager started.\nJ5e.AudioMgr.ready\n'
        self.assertIn('missing native DSP audio initialization sequence', check(ok))
        ok = ('C674x audio state=1 pc=812209ce\nC674x audio state=2 pc=811d6c90\n'
              'C674x audio state=10 pc=81218c04\n') + ok
        self.assertTrue(check(ok))
        ok += 'C674x audio buffer=81b659e8 pc=81188a38 bytes=8\n'
        self.assertIn('no sustained DSP EDMA interrupts and guest clears', check(ok))
        ok += 'EDMA=7 clears=6\nEDMA=19 clears=15\n'
        self.assertTrue(check(ok.replace('81b659e8', '00000000')))
        self.assertTrue(check(ok + 'EDMA=19 clears=15'))
        self.assertTrue(check(ok.replace('clears=15', 'clears=6')))
        self.assertFalse(check(ok))
        self.assertTrue(check(ok.replace('state=2 ', 'state=1 ')))
        self.assertTrue(check(ok + 'C674x audio state=1 pc=812209ce\n'))
        self.assertIn('missing, restarted or stopped radio service',
                      check(ok + 'J5e.Radio.ready\nJ5e.Radio.stop\n', require_mcasp=True))
        self.assertIn('repeated AudioMgr readiness',
                      check(ok + 'J5e.AudioMgr.ready\n', require_mcasp=True))
        self.assertFalse(check(ok, 'java.lang.NullPointerException\n at another.Class.method'))
        self.assertIn('radio startup failed in SatPresetModel',
                      check(ok, 'java.lang.NullPointerException\n at radio.sdars.presets.SatPresetModel.<init>(Unknown Source)'))
        self.assertTrue(check(ok + 'CCNT Timeout'))
        self.assertFalse(check(ok + 'ccnt_timeouts=0'))
        self.assertTrue(check(ok + 'ccnt_timeouts=2'))
        self.assertTrue(check(ok + 'C674x CCNT timeout channel=36'))
        self.assertTrue(check(ok + '[AudioMost] Semaphore pend more than 15ms !'))
        self.assertTrue(check(ok + '[AudioAmpOut] Semaphore pend more than 15ms !'))
        self.assertTrue(check(ok + 'C674x 15ms timeout'))
        self.assertTrue(check(ok + '[DSP] 4294960237 ms since our last heartbeat!'))
        self.assertTrue(check(ok + '[Error] [J5e.Radio.j5a8_main] main hwVersion not supported 0'))
        self.assertTrue(check(ok + '[Error] [J5e.Radio.j5a8_main] main hwVariant not supported 9'))
        self.assertTrue(check(ok + 'PQ tune error band=AM pc=492344 tick=211230'))
        self.assertTrue(check(ok + 'PQ tune error band=FM pc=49279c tick=55555'))
        first = 'loop8=8 C674x audio CH36_frames=4 preconfig=0 total=0 wait15=4/2/1 misses=0/0/0 max_us=9/9/8\n'
        last = 'loop8=10 C674x audio CH36_frames=9 preconfig=0 total=0 wait15=8/4/2 misses=0/0/0 max_us=9/9/8\n'
        self.assertFalse(check(ok + first + last))
        def sample(row, final):
            if final:
                row = row[row.index("C674x"):]
            return row.rstrip() + f' loop2=55 TSCH=1 TSC_start=90 final={int(final)}\n'
        windows = ok + sample(first, False) + sample(last, False)
        self.assertTrue(check(windows))
        self.assertFalse(check(windows + sample(last, True)))
        self.assertTrue(check(windows + sample(first, True)))
        self.assertTrue(check(windows + sample(last.replace('0/0/0', '1/0/0'), True)))
        self.assertTrue(check(ok + first))
        self.assertTrue(check(ok + first + first))
        self.assertTrue(check(ok + first + last.replace('total=0', 'total=2')))
        self.assertTrue(check(ok + first + last.replace('preconfig=0', 'preconfig=1')))
        self.assertTrue(check(ok + first + last.replace('8/4/2', '8/4/1')))
        self.assertTrue(check(ok + first + last.replace('0/0/0', '0/1/0')))
        self.assertTrue(check(ok + first + last.replace('9/9/8', '9/15000/8')))
        self.assertTrue(check('J5e.AudioMgr.ready'))
        for error in ('waitForInitAudioInterfaceComplete TIMEOUT', 'Send geklappt: 0', 'HWINFO status 5', 'J5e.AudioMgr.stop',
                      'watchdog overrun', 'Application Watchdog timed out', 'omap_i2c_wait_status'):
            self.assertTrue(check(ok + error), error)

    def test_exact_ch36_boot_order(self):
        import runpy
        script = runpy.run_path(str(Path(__file__).parent / 'scripts/check-pq-desktop.py'))
        classify = script['early_ccnt_pair']
        wait = 'C674x CCNT timeout channel=36 task=81b13c48 frames=%d cycles=%d initialized=0 enabled13=0\n'
        setup = 'C674x first CH36 CCNT=384 pc=811b49d2 task=81a0dd58 prior_timeouts=2\n'
        sample = ('C674x audio CH36_frames=10 preconfig=2 total=2 wait15=5/5/1 '
                  'misses=0/0/0 max_us=12/12/12\n')
        first, second = wait % (20000, 250000000), wait % (20961, 262012500)
        board = (first + second + setup + 'CCNT Timeout\nCCNT Timeout\n'
                 'C674x audio state=10 pc=81218c04\nccnt_timeouts=2\n' + 2*sample)
        self.assertTrue(classify(board))
        self.assertIn('audio EDMA counter timeout', script['audio_errors'](board))
        for bad in (board.replace(first, ''), board.replace('channel=36', 'channel=8'),
                    board.replace(first+second+setup, first+setup+second),
                    board.replace('initialized=0', 'initialized=1'), board.replace('enabled13=0', 'enabled13=1'),
                    board.replace('262012500', '26251250'), board.replace('total=2', 'total=3'),
                    board + 'ccnt_timeouts=3', board + first, board + 'CCNT Timeout', board + setup):
            self.assertFalse(classify(bad))

    def test_edma_amplifier_evidence(self):
        import runpy
        s = runpy.run_path(str(Path(__file__).parent / 'scripts/check-pq-desktop.py'))
        check = s['dma_errors']
        sample = ('C674x audio CH36_frames=7100 preconfig=0 total=0 '
                  'wait15=148/148/17 misses=0/0/0 max_us=1120/1408/8470 '
                  'loop2=0 TSCH=0 TSC_start=38 final=0 GBLCTL=31 dummy=0 amp_errors=0/0\n')
        pair = sample + sample.replace('final=0', 'final=1').replace('dummy=0', 'dummy=1')
        self.assertEqual(s['dma_samples'](pair), [(0,0,0), (1,0,0)])
        self.assertFalse(check(pair, True))
        self.assertTrue(check(pair.replace('dummy=0', 'dummy=2')))
        self.assertTrue(check(pair.replace('amp_errors=0/0', 'amp_errors=1/0', 1)))
        self.assertTrue(check(pair.replace('amp_errors=0/0', 'amp_errors=0/1', 1)))
        self.assertTrue(check('[AudioAmpOut] ping / pong problem at end!!!'))
        self.assertTrue(check(pair.replace('amp_errors=', 'unknown=', 1)))
        self.assertTrue(check('', True))
        self.assertFalse(check(''))

    def test_mcasp_before_ch36(self):
        import runpy
        script = runpy.run_path(str(Path(__file__).parent / 'scripts/check-pq-desktop.py'))
        check = script['mcasp_errors']
        rx = 'C674x McASP3 GBLCTL RX active=0000 requested=0002 cycles=284018582 delay=397\n'
        tx = rx.replace('RX', 'TX').replace('0002', '0200')
        setup = 'C674x first CH36 CCNT=384 pc=811b49d2 task=81a0dd58 prior_timeouts=0\n'
        ready = 'C674x audio state=10 pc=81218c04\n'
        row = ('C674x audio CH36_frames=10 preconfig=0 total=0 wait15=5/5/1 '
               'misses=0/0/0 max_us=8/8/8 loop2=0 TSCH=0 TSC_start=97 final=%d GBLCTL=%d\n')
        board = rx + tx + setup + ready + row % (0, 27) + row % (1, 32)
        self.assertFalse(check(board))
        for bad in (board.replace(tx, ''), board.replace('delay=397', 'delay=0'),
                    board.replace(rx, '') + rx, board.replace(setup+ready, ready+setup),
                    board.replace(setup, ''), board.replace('prior_timeouts=0', 'prior_timeouts=1'),
                    board.replace('final=1', 'final=0'), board.replace('GBLCTL=27', 'GBLCTL=1'),
                    board.replace('GBLCTL=32', 'GBLCTL=3'), board.replace('GBLCTL=32', '')):
            self.assertTrue(check(bad), bad)
        self.assertIn('audio EDMA counter timeout',
                      script['audio_errors'](board.replace('prior_timeouts=0', 'prior_timeouts=1')))

    def test_dsp_clock(self):
        import runpy
        script = runpy.run_path(str(Path(__file__).parent / 'scripts/check-pq-desktop.py'))
        check = script['clock_errors']
        samples = 'TSCH=0 TSC_start=117\nTSCH=1 TSC_start=117\nTSCH=2 TSC_start=117\n'
        self.assertFalse(check(samples, extended=True))
        self.assertTrue(check(samples.replace('TSCH=2', 'TSCH=1'), extended=True))
        self.assertTrue(check(samples.replace('TSCH=2', 'TSCH=0')))
        self.assertTrue(check(samples.replace('117', '0')))
        self.assertTrue(check(samples.replace('117', '118', 1)))

    def test_hwinfo(self):
        from j5 import pq_straps
        self.assertEqual((pq_straps('nav'), pq_straps('plus')), (0x1402, 0xa22))
        for variant, code in [('nav', 10), ('plus', 5)]:
            strap = pq_straps(variant)
            self.assertEqual(strap >> 9 & 127, code)
            self.assertEqual(((strap & 0xfc00) >> 9) | (strap >> 5 & 1), code)
            self.assertTrue(0xf3ffc & (1 << (strap & 31)))
        blank = pq_nv.fresh()
        data = pq_nv.provision_hwinfo(blank)
        for offset in (0x80, 0x9980, 0xf300):
            self.assertEqual(data[offset:offset+8], pq_nv.record(bytes((0, 0, 1, 2))))
            partial = bytearray(blank)
            partial[offset+7] = 0
            self.assertEqual(pq_nv.provision_hwinfo(bytes(partial)), partial)
        with self.assertRaises(ValueError):
            pq_nv.provision_hwinfo(blank[:-1])

    def test_defaults(self):
        self.assertEqual(pq_nv.record(b'123456789')[-4:], bytes.fromhex('e7 e6 76 03'))
        data = pq_nv.fresh()
        self.assertEqual(len(data), 65536)
        for offset in (0xc4, 0x99c4, 0xf344):
            self.assertEqual(data[offset:offset+5], bytes.fromhex('1a 12 b2 93 2d'))
        self.assertEqual(data[0x44f8:0x4500], pq_nv.record(bytes(4)))
        self.assertEqual(data[0x80:0x88], b'\xff'*8)

    def test_checkpoint_and_reset(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            for variant in ('nav', 'plus'):
                profile = folder / variant / 'desktop.eeprom'
                profile.parent.mkdir()
                pq_nv.prepare(folder, profile)
                working = folder / 'eeprom'
                self.assertEqual(working.read_bytes(), pq_nv.fresh())
                with working.open('r+b') as stream:
                    stream.write(variant.encode())
                self.assertFalse(profile.exists())
                pq_nv.save(folder, profile)
                working.unlink()
                pq_nv.prepare(folder, profile)
                self.assertTrue(working.read_bytes().startswith(variant.encode()))
                working.write_bytes(b'bad')
                with self.assertRaises(ValueError):
                    pq_nv.save(folder, profile)
                self.assertTrue(profile.read_bytes().startswith(variant.encode()))
                working.unlink()
            settings(folder / 'nav', True, None)
            self.assertFalse((folder / 'nav/desktop.eeprom').exists())
            self.assertTrue(profile.exists())
            profile.write_bytes(b'bad')
            with self.assertRaises(ValueError):
                pq_nv.prepare(folder, profile)
            profile.unlink()
            profile.symlink_to(folder / 'missing')
            with self.assertRaises(OSError):
                pq_nv.prepare(folder, profile)

    def test_peripheral_evidence(self):
        import runpy
        check = runpy.run_path(str(Path(__file__).parent / 'scripts/check-pq-desktop.py'))['peripheral_errors']
        board = ''.join(f'PQ tuner 0x{addr} PART_INFO Si4761 A41 ROM=6\n'
                        for addr in (61, 62, 63))
        with tempfile.TemporaryDirectory() as tmp:
            disk = Path(tmp) / 'desktop.qnx4'
            fs = {'path': str(disk), 'saved': True}
            nv = disk.with_suffix('.eeprom')
            nv.write_bytes(pq_nv.fresh())
            errors = check(board, fs)
            self.assertIn('no native tuner request', errors)
            self.assertIn('no persisted guest EEPROM data', errors)
            board += 'PQ tuner 0x62 FM tune=10790\n'
            with nv.open('r+b') as stream:
                stream.seek(0x7700)
                stream.write(pq_nv.record(bytes(1760)))
            self.assertIn('missing completed SPI flash read', check(board, fs))
            board += 'PQ SPI command=0b000200 bytes=2729 tick=9090\n'
            for marker in ('OMAP3 SPI: XFER Timeout', 'omap3_wait: err',
                           'action_TuneFrequencyFMHdSM_SetTuneError'):
                self.assertIn(marker, check(board+marker, fs))
            self.assertEqual(check(board, fs), [])
            self.assertIn('missing tuner 0x63', check(board.replace('0x63', '0x62'), fs))
            self.assertIn('RomId not supported', check(board+'RomId not supported', fs))
            self.assertTrue(check(board, {}))

    def test_reply_drain(self):
        import struct
        from unittest.mock import patch
        from j5 import DesktopBoard
        board = DesktopBoard.__new__(DesktopBoard)
        board.events = bytearray(4096)
        board.error = None
        struct.pack_into('<II', board.events, 48, 5, 4)
        with patch('j5.time.sleep') as wait:
            wait.side_effect = lambda delay: struct.pack_into('<I', board.events, 52, 5)
            self.assertTrue(board.drain_reply())
            wait.assert_called_once()
        struct.pack_into('<I', board.events, 48, 6)
        self.assertFalse(board.drain_reply(timeout=0))
        self.assertEqual(struct.unpack_from('<II', board.events, 48), (6, 5))

    def test_shutdown_rejected_before_replacing_profile(self):
        from j5 import checkpoint_problem
        final = b'C674x audio CH36_frames=9820 preconfig=0 total=0 final=1 GBLCTL=31\n'
        self.assertIsNone(checkpoint_problem(final, b'', 10, 10, edma=True))
        self.assertIsNone(checkpoint_problem(b'', b'', 2, 2, edma=False))
        for board, sender, sent, accepted in (
                (final+b'Shutdown[0,0] S/C/F=11/1/11', b'', 95, 95),
                (final, b'Watchdog triggered: J5 Watchdog timed out', 35, 35),
                (final, b'PQ iMX watchdog expired count=35', 35, 35),
                (final, b'', 137, 136), (final, b'', 0, 0),
                (final.replace(b'final=1', b'final=0'), b'', 2, 2)):
            self.assertTrue(checkpoint_problem(board, sender, sent, accepted, edma=True))

    def test_watchdog_during_qmp_stop(self):
        import struct
        from j5 import DesktopBoard
        board = DesktopBoard.__new__(DesktopBoard)
        board.events = bytearray(4096)
        board.error = None
        actions = []

        def control(op):
            actions.append(op)
            if len(actions) == 1:  # sent exactly as stop took effect
                struct.pack_into('<II', board.events, 48, 1, 0)
            if op == 'cont':
                struct.pack_into('<II', board.events, 48, 1, 1)
        board.pause_for_checkpoint(control)
        self.assertEqual(actions, ['stop', 'cont', 'stop'])
        self.assertEqual(struct.unpack_from('<II', board.events, 48), (1, 1))
        board.error = RuntimeError('worker stopped')
        with self.assertRaisesRegex(RuntimeError, 'watchdog'):
            board.pause_for_checkpoint(control)
        self.assertEqual(actions, ['stop', 'cont', 'stop'])

    def test_interrupt_report(self):
        import runpy
        check = runpy.run_path(str(Path(__file__).parent / 'scripts/check-pq-desktop.py'))['tuner_errors']
        status = 'PQ tuner waits=854 timeouts=0 GPIO acknowledgements=950'
        self.assertEqual(check(status), [])
        self.assertTrue(check(''))
        self.assertTrue(check(status.replace('854', '0')))
        self.assertTrue(check(status.replace('950', '0')))
        self.assertTrue(check(status.replace('timeouts=0', 'timeouts=1')))

    def test_timer_mode(self):
        from j5 import board_args
        self.assertIn('-icount', board_args(Path('.')))
        args = board_args(Path('.'), desktop=True)
        self.assertNotIn('-icount', args)
        self.assertEqual(args[args.index('-nic')+1], 'none')

    def test_interleaved_paired_samples(self):
        import runpy
        split = runpy.run_path(str(Path(__file__).parent / 'scripts/check-pq-desktop.py'))['separate_traces']
        samples = 'M3-0 slice 40800 pc 8042d9f0\nM3-1 slice 40800 pc 8091aa5c\n'
        for a,b in [('J5e.Police', '.ready'), ('action_TuneFrequencyFMHdSM_SetTuneErr', 'or')]:
            self.assertEqual(split(a+samples+b), samples+a+b)
            mismatch = a+samples.replace('40800', '40900', 1)+b
            self.assertEqual(split(mismatch), mismatch)
        self.assertEqual(split(samples), samples)

    def test_pq_clock_feedback(self):
        import runpy
        check = runpy.run_path(str(Path(__file__).parent / 'scripts/check-pq-desktop.py'))['rtc_errors']
        given = 'PQ-RTC-SET 1709210096 1709210101 1709210102\r\n'
        warning = 'WatchdogManager detected a semaphore sleep bigger than expired time'
        self.assertFalse(check(given, ''))
        self.assertFalse(check('PQ-RTC-PRESERVED 1709210096 1709210097\n', ''))
        self.assertTrue(check(given, warning))
        for invalid in ('', 'PQ-RTC-FAILED\n', given * 2, given.replace('0102', '0104'),
                        given.replace('1709210102', '1356998400'),
                        given.replace('0096 ', '0001 '), given.rstrip() + 'garbage',
                        given + warning):
            with self.subTest(invalid=invalid):
                self.assertTrue(check(invalid, ''))

    def test_pq_clock_runs_in_guest_as_each_clock_starts(self):
        from shims.technisat import rtc_start
        # Empty PATH and stand-in shell functions keep date and on in memory.
        program = rtc_start(1709210096).decode()
        self.assertEqual(program.count('202402291234.56'), 1)
        self.assertNotIn('@', program)
        for stamp in (0, 1356998400, 1 << 31):
            self.assertEqual(rtc_start(stamp), b'echo PQ-RTC-INVALID-HOST\n')
        functions = """
waitfor() { test "$1" = /net/J5/bin/date; }
date() {
    test "$1" = -u || return 1
    case "$2" in
        -t) echo "$localtime" ;;
        202402291234.57) localtime=1709210097 ;;
        202402291234.59) localtime=1709210099 ;;
        *) return 1 ;;
    esac
}
on() {
    test "$1 $2 $3 $4" = "-f J5 /bin/date -u" || return 1
    case "$5" in
        -t) echo "$remote" ;;
        202402291234.56) test "$remote" != 1356998499 || return 1; remote=1709210097 ;;
        '+%Y%m%d%H%M.%S')
            case "$remote" in
                1709210097) echo 202402291234.57 ;;
                1709210099) echo 202402291234.59 ;;
                *) return 1 ;;
            esac ;;
        *) return 1 ;;
    esac
}
sleep() {
    test "$1" = 1 || exit 1
    if test "$localtime" = 62; then
        test "$remote" = 1709210097 || exit 1
        localtime=1356998400
    fi
}
"""
        for localtime, remote, marker in (
                (62, 1356998404, 'SET 1709210096 1709210097 1709210097'),
                (1356998431, 1356998434, 'SET 1709210096 1709210097 1709210097'),
                (1709210098, 1709210099, 'PRESERVED 1709210098 1709210099'),
                (1356998402, 1709210099, 'PRESERVED 1709210099 1709210099'),
                (1709210096, 1356998401, 'SET 1709210096 1709210096 1709210097'),
                (1356998401, 1356998499, 'FAILED'), (0, 0, 'FAILED')):
            with self.subTest(localtime=localtime, remote=remote):
                result = subprocess.run(['/bin/sh', '-c', functions + program + 'wait'],
                                        env={'PATH': '/dev/null', 'localtime': str(localtime),
                                             'remote': str(remote)}, timeout=3, text=True,
                                        capture_output=True, check=True)
                self.assertEqual(result.stdout.strip(), 'PQ-RTC-' + marker)
                self.assertEqual(result.stderr, '')

    def test_vault_evidence(self):
        import runpy
        check = runpy.run_path(str(Path(__file__).parent / 'scripts/check-pq-desktop.py'))['vault_errors']
        closed = 'PQ-VAULT-PRESENT\n'
        resumed = 'PQ-VAULT-RESTORED\n' + closed
        prefix = '135678300818   INFO [0x1, 0x1, 0xe6c15f22] [0] WORKUNIT_GLOBALGOODBYE'
        self.assertFalse(check('', prefix + closed))
        self.assertTrue(check('', prefix + closed.strip() + 'X'))
        self.assertTrue(check('', 'missing ' + closed))
        self.assertFalse(check('', closed))
        self.assertTrue(check('', closed, True))
        self.assertFalse(check('', resumed, True))
        self.assertTrue(check('Emmc flush: ERROR: 1', resumed))
        self.assertTrue(check('faulty persistence.vault', resumed))
        self.assertTrue(check("Could not create directory for file '/cpu/tsd/var/radio/LearnMemoryAm.bin'", resumed))

        self.assertTrue(check('', 'PQ-VAULT-RESTORED\n'))
        self.assertTrue(check('', resumed+'PQ-RADIO-RESTORED\n'))
        self.assertFalse(check('', resumed+'PQ-RADIO-RESTORED\nPQ-RADIO-PRESENT\n'))

    def test_pq_audio_run_evidence(self):
        import runpy
        from shims.gl.capture import encode, regions
        runner = runpy.run_path(str(Path(__file__).parent / "scripts/test-pq-audio.py"))
        colors = b'\x08\x4f\x3b\xff' * (800 * 480)
        self.assertEqual(runner["live_regions"](encode(colors)), regions(colors))
        self.assertEqual(runner["live_regions"](encode(colors, 480, 800)), {})
        visits = [10790, 8775, *range(8790, 10800, 20)]
        def sweep(rows):
            return b''.join(b'PQ tuner 0x61 FM tune=%d\n' % v for v in rows)
        count = runner['completed_sweeps']
        am = b''.join(b'PQ tuner 0x61 AM tune=%d\n' % v for v in range(531, 1600, 9))
        self.assertEqual(count(sweep(visits + [8775])), 0)
        self.assertEqual(count(sweep([8775, 10790] * 120) + am + sweep([8775])), 0)
        self.assertEqual(count(am + sweep(visits + [8775])), 0)
        self.assertEqual(count(sweep(visits) + am.replace(b'0x61', b'0x63') + sweep([8775])), 0)
        self.assertEqual(count(sweep(visits) + am), 0)
        self.assertEqual(count((sweep(visits) + am)*2 + sweep([8775])), 2)

    def test_scan_channel_coverage(self):
        import runpy
        gaps = runpy.run_path(str(Path(__file__).parent / "scripts/test-pq-audio.py"))['scan_gaps']
        def tune(addr, band, f):
            return f'PQ tuner 0x{addr} {band} tune={f}\n'.encode()
        start = tune(61, 'FM', 8775)
        fm = b''.join(tune(61, 'FM', f) for f in range(8790, 10800, 20) if f != 8830)
        am = b''.join(tune(61, 'AM', f) for f in range(531, 1594, 9) if f != 1170)
        first = tune(63, 'FM', 8830)
        second = tune(63, 'AM', 1170)
        sweep = first + start + fm + second + tune(61, 'AM', 1044) + am
        self.assertEqual(gaps(sweep*2 + start, 2), [])
        nar = b''.join(tune(61, 'AM', f) for f in range(530, 1711, 10) if f != 1170)
        us = sweep.replace(am, nar) + start
        self.assertEqual(gaps(us, 1, nar_am=True), [])
        self.assertTrue(gaps(us, 1))
        self.assertTrue(gaps(sweep + start, 1, nar_am=True))
        self.assertTrue(gaps(us.replace(second, b''), 1, nar_am=True))
        for channel in (530, 540, 1160, 1600, 1710):
            self.assertTrue(gaps(us.replace(tune(61, 'AM', channel), b''), 1, nar_am=True))
        self.assertTrue(gaps(us.replace(nar, nar + tune(61, 'AM', 1593)), 1, nar_am=True))
        self.assertTrue(gaps(sweep + start, 2))
        self.assertTrue(gaps(sweep.replace(first, b'') + start, 1))
        self.assertTrue(gaps(sweep.replace(second, b'') + start, 1))
        self.assertTrue(gaps(sweep.replace(first, first + tune(63, 'AM', 540)) + start, 1))
        self.assertTrue(gaps(sweep.replace(tune(61, 'FM', 10790), b'') +
                             tune(61, 'FM', 10790) + start, 1))
        self.assertTrue(gaps(sweep + sweep.replace(tune(61, 'FM', 9250), b'') + start, 2))
        self.assertTrue(gaps(sweep.replace(tune(61, 'AM', 1044), b'', 2) + start, 1))

    def test_am_interrupts_and_advanced_fm_probe(self):
        import runpy
        suite = runpy.run_path(str(Path(__file__).parent / 'scripts/test-pq-audio.py'))
        count, gaps = suite['completed_sweeps'], suite['scan_gaps']
        def tune(band, frequencies):
            return b''.join(f'PQ tuner 0x61 {band} tune={f}\n'.encode() for f in frequencies)
        low = tune('FM', [8775])
        fm = tune('FM', range(8790, 10800, 20))
        am = tune('AM', [1044, *range(531, 1594, 9)])
        setup = tune('FM', [10790])
        partial = low + fm + am + setup
        self.assertEqual(count(partial), 0)
        self.assertEqual(count(partial, fm_only=True), 1)
        # Plus visits 87.75 between 105.1 and 105.3, then starts at 87.9.
        middle = fm.replace(tune('FM', [10510]), tune('FM', [10510, 8775]))
        # The next AM pass interrupts FM. 107.9 is setup on this return.
        third = fm.replace(tune('FM', [9370]), am + setup + tune('FM', [9370]))
        board = partial + low + middle + third + low
        self.assertEqual(count(board, fm_only=True), 3)
        self.assertEqual(count(board), 2)
        self.assertEqual(gaps(board, 2, 3), [])
        self.assertTrue(gaps(board, 3))
        self.assertTrue(gaps(board, 2, 4))
        self.assertTrue(gaps(partial + low + fm + third + low, 2, 3))
        self.assertTrue(gaps(board.replace(tune('FM', [10530]), b''), 2))
        self.assertTrue(gaps(board.replace(tune('AM', [1053]), b''), 2))
        self.assertTrue(gaps(board.replace(tune('FM', [9370]), b''), 2))
        # On Nav an entire low band run can precede the previous pass's
        # six remaining high channels. Each command belongs to one pass.
        high = tune('FM', range(10690, 10800, 20))
        bottom = tune('FM', range(8790, 9090, 20))
        overlap = (low + fm + am + setup + low + fm[:-len(high)] + low +
                   bottom + high + fm[len(bottom):] + am + setup + low)
        self.assertEqual(gaps(overlap, 2, 3), [])
        self.assertTrue(gaps(overlap.replace(high, high[len(tune('FM', [10690])):], 1), 2, 3))
        self.assertTrue(gaps(overlap.replace(bottom+high, bottom, 1), 2, 3))

    def test_fm_quality_for_each_tune(self):
        import runpy
        check = runpy.run_path(str(Path(__file__).parent / 'scripts/check-pq-desktop.py'))['fm_command_errors']
        setup = 'PQ tuner 0x61 FM tune=10790\n'
        first = 'PQ tuner 0x61 FM tune=8775\n'
        foreground = 'PQ tuner 0x63 FM tune=8830\n'
        am = 'PQ tuner 0x61 AM tune=1044\n'
        fg = 'PQ FM foreground mute=8 quality=40\n'
        q1 = 'PQ FM background mute=4294967276 quality=5\n'
        q2 = 'PQ FM background mute=15 quality=37\n'
        q3 = 'PQ FM background mute=100 quality=130\n'
        # Band-entry setup and a real 107.9 scan are different events.
        board = setup + first + foreground + q1 + setup + q2 + fg + am + setup + first + q3
        self.assertFalse(check(board))
        for result in (q1, q2, q3, fg):
            self.assertTrue(check(board.replace(result, '')))
            self.assertTrue(check(board.replace(result, result * 2)))
        self.assertTrue(check(board.replace(q1, '').replace(q2, q1 + q2)))
        self.assertTrue(check(board.replace(q2, q1)))
        self.assertTrue(check(board.replace(q2, q3)))
        self.assertTrue(check(board.replace(foreground, '')))
        self.assertTrue(check(board.replace(q3, q3.replace('background', 'foreground'))))
        self.assertTrue(check(board + first))

    def test_fm_intervals(self):
        import runpy
        checker = runpy.run_path(str(Path(__file__).parent / 'scripts/check-pq-desktop.py'))
        durations = checker['fm_intervals']
        errors = checker['fm_interval_errors']
        board = ('PQ FM foreground mute=1050 quality=1117\n'
                 'PQ FM background mute=1000 quality=1180\n'
                 'PQ FM background mute=4294967276 quality=5\n')
        spans = durations(board)
        self.assertEqual(spans, {'background': [180, 25], 'foreground': [67]})
        self.assertFalse(errors(spans, True, True))
        self.assertTrue(errors(durations(board.replace('1180', '1200')), True, True))
        self.assertTrue(errors(durations(board.replace('1117', '1049')), True, True))
        self.assertTrue(errors(durations(''), True, False))
        self.assertTrue(errors(durations(''), False, True))
        self.assertFalse(errors(durations(''), False, False))

    def test_radio_overlap_evidence(self):
        import runpy, json
        runner = runpy.run_path(str(Path(__file__).parent / 'scripts/test-pq-audio.py'))
        sample, evidence = runner['overlap_sample'], runner['overlap_evidence']
        bg = b'PQ FM background mute=100 quality=130\n'
        fg = b'PQ FM foreground mute=105 quality=181\n'
        late = fg.replace(b'105', b'130')
        self.assertEqual(sample(fg+bg), (-5,25))
        self.assertEqual(sample(late+bg), (-30,0))
        self.assertEqual(sample(fg), (None,0))
        self.assertEqual(sample(bg), (None,0))
        start = b'PQ DSI AMFM selectStation kHz=88300 tick=70\nPQ tuner 0x63 FM tune=8830\n'
        end = b'PQ DSI AMFM selectStation kHz=1170 tick=190\nPQ tuner 0x63 AM tune=1170\n'
        miss = start + late + bg + end
        data = start + fg + bg + end + miss*7
        n = len(miss)
        offsets = [[n*i, n*(i+1)] for i in range(8)]
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            trace = folder/'audio-overlap.json'
            self.assertEqual(evidence(folder, data), [])
            trace.write_text(json.dumps(offsets))
            self.assertEqual(evidence(folder, data), [25]+[0]*7)
            for bad in (miss*8, data.replace(b'0x63', b'0x61', 1),
                        data.replace(b'kHz=1170', b'kHz=1044', 1), end+fg+bg+start+miss*7):
                with self.assertRaises(ValueError):
                    evidence(folder, bad)
            for bad in [offsets[:-1], offsets[:1]*8, offsets+[[-1,4]], offsets[::-1],
                        offsets+[[len(data),len(data)+5]], offsets[:-1]+[['1','2']]]:
                trace.write_text(json.dumps(bad))
                with self.assertRaises(ValueError):
                    evidence(folder, data)

    def test_combined_radio_evidence(self):
        import runpy
        report = runpy.run_path(str(Path(__file__).parent / 'scripts/report-pq-audio.py'))
        verify = report['verify_commands']
        def request(freq, name='selectStation'):
            return f'PQ DSI AMFM {name} kHz={freq} tick=120000\n'
        def tune(freq):
            return f'PQ tuner 0x63 {"FM" if freq > 1710 else "AM"} tune={freq}\n'
        fm = request(88300)+tune(10790)+tune(8830)
        am = request(1170)+tune(1044)+tune(1170)
        change = fm+am
        start = fm+request(540)+tune(540)+request(1170, 'selectFrequency')+tune(1170)
        for restored, prefix in ((False, start), (True, am)):
            board = prefix+change*3
            self.assertTrue(verify(board, restored, 3))
            self.assertFalse(verify(board, restored, 4))
            self.assertFalse(verify(board.replace('0x63', '0x61', 2), restored, 3))
            self.assertFalse(verify(board.replace(request(88300), '', 1), restored, 3))
            self.assertFalse(verify(board.replace(tune(1170), '', 1), restored, 3))
            self.assertFalse(verify(board+request(540), restored, 3))
            self.assertFalse(verify(board+tune(1044), restored, 3))
            self.assertFalse(verify(board, not restored, 3))

    def test_initial_fm_roster_during_early_band_switch(self):
        import runpy
        s = runpy.run_path(str(Path(__file__).parent / 'scripts/check-pq-desktop.py'))
        channels = sorted(s['FM_CHANNELS'])
        def tune(k):
            return f'PQ tuner 0x61 FM tune={k}\n'.encode()
        def check(data):
            return s['scan_gaps'](data, 0, require_list=True)
        fm = b'PQ tuner 0x63 FM tune=8830\n'
        am = b'PQ tuner 0x63 AM tune=1044\nPQ tuner 0x63 AM tune=540\n'
        entries = ''.join(f'+{k*10000}' for k in channels).encode()
        roster = b'PQ FM list start=100 selected=88300000\nPQ FM list end=151 entries=' + entries + b'\n'
        all_fm = b''.join(map(tune, channels))
        omitted = roster.replace(b'+88300000', b'-88300000')
        switched = (tune(8775) + am + all_fm[len(tune(8775)):]).replace(tune(8830), b'')
        self.assertFalse(check(fm + omitted + switched))
        self.assertFalse(check(am + roster + all_fm))
        for bad in (fm + switched, am + omitted + switched, fm + roster + switched,
                    fm + omitted + all_fm, fm + omitted + switched.replace(tune(9010), b''),
                    fm + omitted + omitted + switched, fm + omitted + switched + switched):
            self.assertTrue(check(bad))
        for before, after in ((b'151', b'99'), (b'-883', b'?883'), (b'+885', b'-885'),
                              (b'+879', b'+881'), (b'selected=883', b'selected=885')):
            self.assertTrue(check(fm + omitted.replace(before, after) + switched))

    def test_first_am_input_waits_for_scanner(self):
        import runpy
        suite = runpy.run_path(str(Path(__file__).parent / 'scripts/test-pq-audio.py'))
        ready = suite['startup_fm_passed']
        fm = b'PQ tuner 0x63 FM tune=8830\n'
        am = b'PQ tuner 0x63 AM tune=1044\nPQ tuner 0x63 AM tune=540\n'
        def scan(k):
            return f'PQ tuner 0x61 FM tune={k}\n'.encode()
        low = scan(8775) + scan(8790)
        high = b''.join(scan(k) for k in range(8870, 10800, 20))
        before = fm + low + scan(8810)
        for noise in (b'', scan(8830), scan(88500), b'PQ tuner 0x63 FM tune=8850\n',
                      b'PQ tuner 0x61 AM tune=8850\n'):
            self.assertFalse(ready(before + noise))
        self.assertTrue(ready(before + scan(8850)))
        self.assertFalse(suite['scan_gaps'](before + scan(8850) + am + high, 0))
        # Preserve the rejection of the original ambiguous trace.
        early = fm + low + am.partition(b'\n')[0] + b'\n' + scan(8810) + am.partition(b'\n')[2]
        self.assertIn('FM pass 1 missing 8830', suite['scan_gaps'](early + scan(8850) + high, 0))

    def test_foreground_fm_remains_selected(self):
        import runpy
        suite = runpy.run_path(str(Path(__file__).parent / 'scripts/test-pq-audio.py'))
        count = suite['held_fm_channels']
        request = b'PQ DSI AMFM selectStation kHz=88300 tick=150000\n'
        tuned = b'PQ tuner 0x63 FM tune=10790\nPQ tuner 0x63 FM tune=8830\n'
        fm = request + tuned
        def tune(k):
            return f'PQ tuner 0x61 FM tune={k}\n'.encode()
        band = sorted(suite['FM_CHANNELS']-{8830})
        first = b''.join(map(tune, band[:50]))
        rest = b''.join(map(tune, band[50:]))
        self.assertEqual(count(fm + first + rest), 101)
        self.assertEqual(count(fm + tune(8830) + first + rest), 102)
        self.assertEqual(count(fm + first + request + rest), 101)
        self.assertEqual(count(fm + first + b'PQ tuner 0x61 AM tune=1170\n' + rest), 101)
        for bad in (request, tuned, fm.replace(b'0x63', b'0x62'), fm.replace(b'88300', b'1170')):
            self.assertFalse(count(bad + first + rest))
        self.assertFalse(count(fm + first + first + rest.replace(tune(10790), b'')))
        for interruption in (b'PQ tuner 0x63 FM tune=8850\n', b'PQ tuner 0x63 AM tune=1170\n',
                             request.replace(b'88300', b'1170')):
            self.assertFalse(count(fm + first + interruption + fm + rest))

    def test_audio_cadence_uses_elapsed_counts(self):
        import runpy
        cadence = runpy.run_path(str(Path(__file__).parent / 'scripts/report-pq-audio.py'))['sample_cadence']
        def sample(frames, counts):
            return (f'C674x audio CH36_frames={frames} preconfig=0 total=0 '
                    f'wait15={counts} misses=0/0/0 max_us=700/900/8100\n')
        startup = sample(3000, '53/51/0') + sample(6000, '114/112/4')
        self.assertEqual(cadence(startup + sample(6768, '130/128/6')),
                         (768, {'AudioOut': 16, 'AudioAmpOut': 16, 'AudioMost': 2}))
        with self.assertRaises(ValueError):
            cadence(startup)
        with self.assertRaises(ValueError):
            cadence(startup + sample(6768, '130/112/6'))

    def test_three_audio_modes_require_one_app_and_distinct_boots(self):
        import json
        import runpy
        from unittest.mock import patch
        report = runpy.run_path(str(Path(__file__).parent / 'scripts/report-pq-audio.py'))
        combine = report['gather_all']
        build = dict(files={'MacOS/MIBLab': 'a' * 64}, extended=True, band_cycle=True,
                     sweeps=1, overlap=False, opt_in=False)
        with tempfile.TemporaryDirectory() as tmp:
            def save(name, **changes):
                root = Path(tmp)/name
                root.mkdir(exist_ok=True)
                record = dict(build, **changes)
                (root/'audio-build.json').write_text(json.dumps(record))
                (root/'audio-finished.json').write_text(json.dumps(dict(record, passed=True)))
                return root
            roots = [save('over', overlap=True), save('long', sweeps=8), save('fixed', hold_fm=True)]

            def gather(group, count, record):
                self.assertEqual(record['sweeps'], count)
                return [dict(name=group[0].name + str(n)) for n in range(4)]

            with patch.dict(combine.__globals__, gather=gather):
                sessions, verified = combine(roots, 8)
                self.assertEqual(verified, dict(files=build['files'], opt_in=False))
                self.assertEqual(len(sessions), 12)
                self.assertEqual([s['test'] for s in sessions[::4]], ['Endurance', 'Fixed FM', 'Overlap'])
                with self.assertRaises(ValueError):
                    combine(roots, 9)
                with self.assertRaises(ValueError):
                    combine(roots[:-1], 8)
                for changes in (dict(files={}), dict(opt_in=True), dict(overlap=True)):
                    save('fixed', hold_fm=True, **changes)
                    with self.assertRaises(ValueError):
                        combine(roots, 8)
            save('fixed', hold_fm=True)
            with patch.dict(combine.__globals__, gather=lambda *args: [dict(name='reused')]):
                with self.assertRaisesRegex(ValueError, 'Repeated guest'):
                    combine(roots, 8)

    def test_matching_app_and_run_settings(self):
        import json
        import runpy
        from unittest.mock import patch
        report = runpy.run_path(str(Path(__file__).parent / 'scripts/report-pq-audio.py'))
        confirm = report['confirm_build']
        build = dict(files={"board.dylib": "a"*64}, extended=True, sweeps=3,
                     band_cycle=True, opt_in=False, overlap=False)
        def save(root, record, passed=True):
            (root/'audio-build.json').write_text(json.dumps(record))
            (root/'audio-finished.json').write_text(json.dumps(dict(record, passed=passed)))
        with tempfile.TemporaryDirectory() as tmp:
            app = Path(tmp)
            nav, plus = app/'nav', app/'plus'
            nav.mkdir()
            plus.mkdir()
            roots = [nav, plus]
            self.assertIsNone(confirm(roots, 3))
            save(nav, build)
            with self.assertRaises(FileNotFoundError):
                confirm(roots, 3)
            for key, value in [('opt_in', True), ('overlap', True), ('files', {}), ('sweeps', 4)]:
                save(plus, {**build, key: value})
                with self.assertRaises(ValueError):
                    confirm(roots, 3)
            save(plus, build, passed=False)
            with self.assertRaises(ValueError):
                confirm(roots, 3)
            save(plus, build)
            with self.assertRaises(ValueError):
                confirm(roots, 2)
            with patch.dict(report['SUITE'], build_files=lambda p: build['files']):
                self.assertEqual(confirm(roots, 3, app), build)
            with patch.dict(report['SUITE'], build_files=lambda p: {}):
                with self.assertRaises(ValueError):
                    confirm(roots, 3, app)

    def test_audio_client_requires_first_reply(self):
        import runpy
        check = runpy.run_path(str(Path(__file__).parent / 'scripts/check-pq-desktop.py'))['audio_client_errors']
        ok = 'PQ AudioClient requests=71 replies=71 retries=0 max_ticks=999\n'
        self.assertFalse(check(ok))
        for bad in ('', ok + ok, ok.replace('71', '0'), ok.replace('999', '1000'),
                    ok.replace('replies=71', 'replies=70'), ok.replace('retries=0', 'retries=1'),
                    'Short timeout with command 30\n' + ok):
            self.assertTrue(check(bad))

    def test_audio_summary_preserves_failures(self):
        import runpy
        record = runpy.run_path(str(Path(__file__).parent / "scripts/test-pq-audio.py"))['audio_record']
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            (folder/'j5.log').write_text(
                'M3-1 slice 350000 pc 8091aa5c\nPQ DSI AMFM selectStation kHz=1170 tick=1\n'
                'PQ tune error band=FM\nC674x audio CH36_frames=90 preconfig=2 total=3 '
                'wait15=21/20/3 misses=0/0/1 max_us=1120/1408/17000 TSCH=2 TSC_start=38\n')
            with (folder/'j5.log').open('a') as f:
                f.write('Short timeout with command 30\nLong timeout with command 30\n')
            (folder/'tuner-status.txt').write_text('PQ tuner waits=12 timeouts=1 GPIO acknowledgements=22\n')
            (folder/'qemu.log').write_text('PQ iMX watchdog expired\n')
            (folder/'j5-status.txt').write_text('watchdog responses=6 accepted=5')
            data = record(folder, True, ['timeout'])
            self.assertEqual(data['errors'], ['timeout'])
            self.assertEqual(data['dsi_khz'], [1170])
            self.assertEqual(data['ticks'], 350000)
            self.assertEqual(data['ccnt_total'], 3)
            self.assertEqual(data['semaphores']['AudioMost']['timeouts'], 1)
            self.assertEqual(data['accepted'], 5)
            self.assertEqual(data['tuner_waits'], 12)
            self.assertEqual(data['tuner_timeouts'], 1)
            self.assertEqual(data['gpio_acks'], 22)
            self.assertEqual(data['audio_client_retries'], [30])
            self.assertEqual(data['audio_client_failures'], [30])
            self.assertIn('AudioClient IPC retry failed',
                          runpy.run_path(str(Path(__file__).parent / 'scripts/check-pq-desktop.py'))[
                              'audio_errors']('Long timeout with command 30'))
            self.assertEqual(data['tune_errors'], 1)
            self.assertEqual(data['timer_expirations'], 1)
            self.assertIsNone(data['longest_host_interval_ms'])

    def test_new_foreground_tune(self):
        import runpy
        runner = runpy.run_path(str(Path(__file__).parent / "scripts/test-pq-audio.py"))
        with tempfile.TemporaryDirectory() as tmp:
            log = Path(tmp)/'j5.log'
            old = b'PQ tuner 0x63 AM tune=1170\n'
            background = old.replace(b'0x63', b'0x61')
            check = runner['latest_tune']
            log.write_bytes(old + background)
            self.assertFalse(check(log, len(old), 'AM', 1170))
            log.write_bytes(old + background + old)
            self.assertTrue(check(log, len(old), 'AM', 1170))
            self.assertFalse(check(log, len(old), 'FM', 1170))
            log.write_bytes(old + background + old + b'PQ tuner 0x63 FM tune=10790\n')
            self.assertFalse(check(log, len(old), 'AM', 1170))
            self.assertTrue(check(log, len(old), 'FM', 10790))
            request = b'PQ DSI AMFM selectStation kHz=88300 tick=56812\n'
            tuned = b'PQ tuner 0x63 FM tune=8830\n'
            log.write_bytes(request + tuned)
            self.assertTrue(check(log, 0, 'FM', 8830, 'selectStation'))
            self.assertFalse(check(log, 0, 'FM', 8830, 'selectFrequency'))
            self.assertFalse(check(log, len(request), 'FM', 8830, 'selectStation'))
            supersede = b'PQ DSI AMFM selectStation kHz=107900 tick=56921\n'
            for data in (request + supersede + tuned, request + tuned + supersede):
                log.write_bytes(data)
                self.assertFalse(check(log, 0, 'FM', 8830, 'selectStation'))
            log.write_bytes(request + tuned + request)
            self.assertTrue(check(log, 0, 'FM', 8830, 'selectStation'))
            log.write_bytes(tuned + request)
            self.assertFalse(check(log, 0, 'FM', 8830, 'selectStation'))
            log.write_bytes(b'PQ DSI AMFM selectFrequency kHz=1170 tick=86230\n' + old)
            self.assertTrue(check(log, 0, 'AM', 1170, 'selectFrequency'))

    def test_restart_report_requires_same_build_and_both_bands(self):
        import runpy
        from unittest.mock import patch
        report = runpy.run_path(str(Path(__file__).parent/'scripts/report-pq-audio.py'))
        gather = report['early_restarts']
        def inspect(home, build, appkit):
            variant, frequency = home.name.split('-')
            row = dict(variant=variant, expected_khz=int(frequency), accepted=20,
                       swift_captures={'swift.png':'hash'}, image='frame')
            return [row, row]
        roots = [Path(v+'-'+freq) for v in ('nav','plus') for freq in ('99700','1170')]
        with patch.dict(gather.__globals__, inspect_restart=inspect):
            build = dict(opt_in=False)
            pairs = gather(roots, build)
            self.assertEqual(len(pairs), 4)
            section = report['restart_section'](pairs)
            self.assertEqual(section.count('After Restart, before input ·'), 4)
            self.assertIn('All 160 watchdog replies', section)
            self.assertEqual(section.count('<img '), 8)
            for bad in (roots[:3], roots[:3]+roots[:1]):
                with self.assertRaisesRegex(ValueError, 'AM and FM'):
                    gather(bad, build)
            with self.assertRaisesRegex(ValueError, 'desktop defaults'):
                gather(roots, dict(opt_in=True))
        with tempfile.TemporaryDirectory() as folder:
            (Path(folder)/'build.json').write_text('{"desktop":"older"}')
            with self.assertRaisesRegex(ValueError, 'different application'):
                report['inspect_restart'](Path(folder), dict(files={'desktop':'new'}), {})

    def test_station_memory_replay(self):
        import runpy
        from unittest.mock import patch
        report = runpy.run_path(str(Path(__file__).parent/'scripts/report-pq-audio.py'))
        gather = report['station_memory']
        def inspect(home, build, appkit):
            return [dict(variant=home.name, accepted=12, image='frame') for step in appkit['MEMORY_STEPS']]
        with patch.dict(gather.__globals__, inspect_memory=inspect):
            build = dict(opt_in=False)
            roots = [Path('nav'), Path('plus')]
            section = report['memory_section'](gather(roots, build))
            self.assertEqual(section.count('<img '), 10)
            self.assertEqual(section.count('Recall 99.7 FM ·'), 2)
            self.assertIn('120 accepted', section)
            self.assertEqual(report['memory_section'](gather(None, build)), '')
            for bad in (roots[:1], roots[:1]*2):
                with self.assertRaisesRegex(ValueError, 'Nav and Plus'):
                    gather(bad, build)
            with self.assertRaisesRegex(ValueError, 'desktop defaults'):
                gather(roots, dict(opt_in=True))
        with tempfile.TemporaryDirectory() as temp:
            home = Path(temp)
            (home/'build.json').write_text('{}')
            (home/'app.log').write_text('Launch same\n'*5)
            with self.assertRaisesRegex(ValueError, '5 independent'):
                list(report['appkit_launches'](home, {'files': {}}, 5))

    def test_station_memory_checkpoints_are_independent(self):
        import runpy
        checkpoint = runpy.run_path(str(Path(__file__).parent/'scripts/test-pq-appkit.py'))['checkpoint']
        with tempfile.TemporaryDirectory() as temp:
            home = Path(temp)
            profile = home/'desktop.qnx6'
            eeprom = profile.with_suffix('.eeprom')
            profile.write_bytes(b'first')
            eeprom.write_bytes(b'first spi')
            checkpoint(home, profile)
            profile.write_bytes(b'next')
            eeprom.write_bytes(b'next spi')
            self.assertEqual((home/'checkpoint.qnx6').read_bytes(), b'first')
            self.assertEqual((home/'checkpoint.eeprom').read_bytes(), b'first spi')
            self.assertEqual((home/'checkpoint.qnx6').stat().st_mode & 0o777, 0o400)
            with self.assertRaises(FileExistsError):
                checkpoint(home, profile)

    def test_irq_evidence(self):
        import runpy
        checker = runpy.run_path(str(Path(__file__).parent/'scripts/check-pq-desktop.py'))
        sample, errors = checker['intc_sample'], checker['intc_errors']
        line = 'PQ INTC claims=108800 spurious=0 late_release=13\n'
        self.assertEqual(sample(line), dict(claims=108800, spurious=0, late_release=13))
        self.assertFalse(errors(sample(line), 75000))
        self.assertTrue(errors(sample(line), 108801))
        for bad in ('', line + line, line.replace('=13', '=110000'), line.replace('=0', '=190000')):
            self.assertTrue(errors(sample(bad), 75000))

        guards = 'PQ INTC masked=0 nested=0 retired=1\n'
        self.assertFalse(errors(sample(line+guards), 75000, guarded=True))
        self.assertTrue(errors(sample(line), 75000, guarded=True))
        for bad in (guards+guards, guards.replace('masked=0', 'masked=1'),
                    guards.replace('nested=0', 'nested=1'), guards.replace('=1\n', '=14\n')):
            self.assertTrue(errors(sample(line+bad), 75000, guarded=True))

        entry = 'PQ INTC entries=108803 delivered=108800 refused=3\n'
        self.assertTrue(errors(sample(line+guards), 75000, routed=True))
        self.assertFalse(errors(sample(line+guards+entry), 75000, routed=True))
        for bad in (entry+entry, entry.replace('=108800', '=108799'), entry.replace('=3\n', '=4\n')):
            self.assertTrue(errors(sample(line+guards+bad), 75000, routed=True))

    def test_retire_only_claimed_sir(self):
        src = r"""
#include <assert.h>
#include "pq_intc.h"
int main(void) {
    uint32_t sir = 67;
    PqIntc c = {0};
    assert(pq_intc_vector(&c, 0, 0, 0) == UINT32_MAX);
    assert(pq_intc_vector(&c, 97, 0, 0) == UINT32_MAX);
    for (unsigned v = 0; v < 96; ++v) {
        unsigned bit = 1u << (v & 31);
        assert(pq_intc_vector(&c, v+1, bit, 0) == UINT32_MAX);
        assert(pq_intc_vector(&c, v+1, 0, 68) == UINT32_MAX);
        assert(pq_intc_vector(&c, v+1, ~bit, 0) == v);
    }
    assert(c.entries == 290 && c.delivered == 96 && c.refused == 192);
    pq_intc_claim(&c, 67, 0xffffde75u, 0);
    assert(c.claims == 1 && c.masked == 0 && c.nested == 0);
    assert(!pq_sir_retire(&sir, 30));
    assert(pq_sir_load(&sir) == 67);
    assert(pq_sir_retire(&sir, 67));
    assert(pq_sir_load(&sir) == UINT32_MAX && !pq_sir_retire(&sir, 67));
    pq_intc_claim(&c, 67, 0xffffde7du, 0);
    pq_intc_claim(&c, 30, 1u << 30, 68);
    pq_intc_claim(&c, 63, 1u << 31, 0);
    assert(c.claims == 4 && c.masked == 3 && c.nested == 1);
}
"""
        with tempfile.TemporaryDirectory() as tmp:
            exe = Path(tmp)/'intc'
            subprocess.run(['clang', '-std=c11', '-Wall', '-Werror', '-I',
                            str(Path(__file__).resolve().parent/'shims'),
                            '-x', 'c', '-', '-o', exe], input=src,
                           text=True, check=True)
            subprocess.run([exe], check=True)

    def test_irq_claim(self):
        import struct
        from unittest.mock import Mock, patch
        from j5 import interrupts
        with tempfile.TemporaryDirectory() as tmp, patch('j5.time.sleep') as delay:
            folder = Path(tmp)
            (folder/'armed').touch()
            process = Mock()
            events = bytearray(4096)
            driver = interrupts(folder, process, events, Mock())
            events[104] = 1
            struct.pack_into('<I', events, 112, 67)  # Stale claim of timer IRQ.
            readings = iter((256+30, 512+67))
            def acknowledge(_):
                self.assertEqual(events[164], 68)
                struct.pack_into('<I', events, 112, next(readings))
            delay.side_effect = acknowledge
            next(driver)
            self.assertEqual(delay.call_count, 2)
            self.assertEqual(events[164], 0)
            release = b' 0\nwritel 0x48200040 0xffffffff\n'
            self.assertTrue(process.stdin.write.call_args.args[0].endswith(release))
            delay.reset_mock()
            delay.side_effect = None
            next(driver)
            self.assertEqual(delay.call_count, 36)
            self.assertTrue(process.stdin.write.call_args.args[0].endswith(release))
            events[104] = 0
            delay.reset_mock()
            next(driver)
            delay.assert_called_once_with(.0002)
            self.assertTrue(process.stdin.write.call_args.args[0].endswith(b' 0\n'))

    def test_wait_for_newirqagr_and_recheck_mir(self):
        from unittest.mock import Mock, patch
        from j5 import interrupts
        with tempfile.TemporaryDirectory() as tmp, patch('j5.time.sleep') as delay:
            folder = Path(tmp)
            (folder/'armed').touch()
            process = Mock()
            events = bytearray(4096)
            events[104] = 1
            events[160] = 68
            driver = interrupts(folder, process, events, Mock())
            next(driver)
            process.stdin.write.assert_not_called()
            def masked_during_wait(_):
                events[40] = 8
                events[160] = 0
            delay.side_effect = masked_during_wait
            next(driver)
            process.stdin.write.assert_not_called()
            delay.side_effect = None
            events[40] = 0
            offers = []
            process.stdin.write.side_effect = lambda _: offers.append(events[164])
            next(driver)
            request = process.stdin.write.call_args_list[0].args[0]
            self.assertNotIn(b'writel 0x48200040', request)
            self.assertTrue(request.endswith(b' 1\n'))
            self.assertEqual(offers[0], 68)
            self.assertEqual(events[164], 0)

    def test_gpio_priority(self):
        import struct
        from unittest.mock import Mock, patch
        from j5 import interrupts
        with tempfile.TemporaryDirectory() as tmp, patch('j5.time.sleep'):
            folder = Path(tmp)
            (folder/'armed').touch()
            process = Mock()
            events = bytearray(4096)
            struct.pack_into('<I', events, 72, 1 << 18)
            events[64] = 4
            driver = interrupts(folder, process, events, Mock())
            def requested():
                # Compare the requested source order for both controllers.
                # Native EDMA posts a one-shot offer at the rising edge.
                commands = []
                def line(data):
                    if events[104]:
                        if data.endswith(b' 1\n'):
                            self.assertNotIn(b'writel 0x48200040', data)
                            commands.append(f'0x48200040 {events[164]-1}\n'.encode())
                    else:
                        commands.append(data)
                process.stdin.write.side_effect = line
                next(driver)
                return b''.join(commands)
            self.assertNotIn(b'0x48200040 33', requested())
            self.assertNotIn(b'0x48200040 33', requested())
            self.assertIn(b'0x48200040 33', requested())
            events[64] = 0
            events[36] = 2
            self.assertNotIn(b'0x48200040 33', requested())
            events[36] = 0
            self.assertIn(b'0x48200040 33', requested())

            # Within a scan, keep servicing the emulated bus before IRQ 67.
            struct.pack_into('<I', events, 68, 500)
            struct.pack_into('<I', events, 92, 500)
            gpio = b'0x48200040 33'
            self.assertEqual(requested().count(gpio), 1)
            events[104] = 1
            burst = requested()
            self.assertEqual(burst.count(gpio), 5)
            self.assertEqual(burst.count(b'0x48200040 67'), 1)
            events[36] = 2
            self.assertNotIn(gpio, requested())
            events[36] = 0
            struct.pack_into('<I', events, 68, 565)
            self.assertEqual(requested().count(gpio), 1)
            # The scan window has closed. A foreground band change can
            # keep the bus occupied before the next background tune.
            bus = b'0x48200040 30'
            events[64] = 4
            burst = requested()
            self.assertEqual(burst.count(bus), 4)
            self.assertEqual(burst.count(gpio), 1)
            self.assertEqual(burst.count(b'0x48200040 67'), 1)
            self.assertLess(burst.index(gpio), burst.rindex(bus))
            struct.pack_into('<I', events, 32, 1 << 30)
            masked = requested()
            self.assertNotIn(bus, masked)
            self.assertIn(gpio, masked)
            struct.pack_into('<I', events, 32, 0)
            events[36] = 2
            self.assertEqual(requested().count(bus), 5)
            struct.pack_into('<I', events, 92, 0)
            self.assertEqual(requested().count(bus), 1)
            struct.pack_into('<I', events, 92, 500)
            events[104] = 0
            self.assertEqual(requested().count(bus), 1)
            events[36] = events[64] = 0

            for irq in (4, 1 << 17):
                struct.pack_into('<I', events, 88, irq)
                events[40] = 2
                self.assertNotIn(b'0x48200040 65', requested())
                events[40] = 0
                self.assertIn(b'0x48200040 65', requested())

            for status in (4, 0x4000):
                struct.pack_into('<I', events, 96, status)
                struct.pack_into('<I', events, 32, 1 << 31)
                self.assertNotIn(b'0x48200040 31', requested())
                struct.pack_into('<I', events, 32, 0)
                self.assertIn(b'0x48200040 31', requested())

    def test_radio_cycle(self):
        import runpy
        check = runpy.run_path(str(Path(__file__).parent / 'scripts/check-pq-desktop.py'))['radio_cycle_errors']
        scan = 'PQ tuner 0x61 FM tune=8810\nPQ tuner 0x61 FM tune=8830\n'
        fm = 'PQ tuner 0x62 FM tune=10110\nPQ tuner 0x63 FM tune=10110\n'
        am = 'PQ tuner 0x63 AM tune=1040\n'
        self.assertFalse(check(scan + fm + am))
        self.assertTrue(check(scan + fm + '101100 AM\n'))
        self.assertTrue(check(scan + am + fm))
        self.assertTrue(check(scan.replace('8830', '8810') + fm + am))
        self.assertTrue(check(scan + fm.replace('10110', '9790', 1) + am))
        self.assertTrue(check(scan + fm + am.replace('1040', '101100')))

    def test_pacing_during_overlapping_fm_requests(self):
        import struct
        from j5 import scan_active, desktop_delay
        events = bytearray(4096)
        events[104] = 1
        self.assertEqual(desktop_delay(events, 64999, False, audio=True), .00045)
        self.assertEqual(desktop_delay(events, 65000, False, audio=True), .00045)
        struct.pack_into('<I', events, 92, 73000)
        self.assertEqual(desktop_delay(events, 73004, False, audio=True), .0012)
        self.assertEqual(desktop_delay(events, 73065, False, audio=True), .00045)
        struct.pack_into('<II', events, 136, 74000, 74060)
        for tick in (74000, 74199, 74200, 74259):
            self.assertTrue(scan_active(events, tick))
            self.assertFalse(scan_active(events, tick, am=True))
            self.assertEqual(desktop_delay(events, tick, False, audio=True), .0035)
            self.assertEqual(desktop_delay(events, tick, True, audio=True), .0012)
        self.assertFalse(scan_active(events, 73999))
        self.assertFalse(scan_active(events, 74260))
        for irq in (64, 65, 74):
            events[irq] = 1
            self.assertEqual(desktop_delay(events, 74200, False, audio=True), .00045)
            events[irq] = 0
        struct.pack_into('<I', events, 140, 0)
        self.assertFalse(scan_active(events, 74200))
        struct.pack_into('<I', events, 136, 0xfffffff0)
        self.assertTrue(scan_active(events, 183))
        self.assertFalse(scan_active(events, 184))
        events[104] = 0
        self.assertFalse(scan_active(events, 1))
        struct.pack_into('<I', events, 92, 0xfffffff0)
        self.assertTrue(scan_active(events, 48))
        self.assertFalse(scan_active(events, 49))

    def test_overdue_am_scan_yields_to_pending_irqs(self):
        import struct
        from j5 import scan_active, desktop_delay
        events = bytearray(4096)
        events[104] = 1
        struct.pack_into('<I', events, 176, 217269)
        self.assertTrue(scan_active(events, 217269, am=True))
        self.assertFalse(scan_active(events, 217268, am=True))
        self.assertFalse(scan_active(events, 217269))
        self.assertEqual(desktop_delay(events, 217333, False, audio=True), .00045)
        self.assertEqual(desktop_delay(events, 217334, False, audio=True), .0035)
        self.assertEqual(desktop_delay(events, 217374, True, audio=True), .0012)
        for irq in (64, 65, 74):
            events[irq] = 1
            self.assertEqual(desktop_delay(events, 217374, False, audio=True), .00045)
            events[irq] = 0
        self.assertEqual(desktop_delay(events, 217468, False, audio=True), .0035)
        self.assertEqual(desktop_delay(events, 217469, False, audio=True), .00045)
        self.assertFalse(scan_active(events, 217469, am=True))
        struct.pack_into('<I', events, 176, 0xfffffff0)
        self.assertTrue(scan_active(events, 183, am=True))
        self.assertFalse(scan_active(events, 184, am=True))

    def test_radio_scheduling(self):
        from j5 import desktop_delay
        import struct

        events = bytearray(4096)
        self.assertEqual(desktop_delay(events, 40000, False), .0009)
        self.assertEqual(desktop_delay(events, 49999, True), .0013)
        self.assertEqual(desktop_delay(events, 50000, False), .00018)
        self.assertEqual(desktop_delay(events, 40000, False, audio=True), .00018)
        self.assertEqual(desktop_delay(events, 64999, False), .00018)
        self.assertEqual(desktop_delay(events, 65000, False), .00016)
        self.assertEqual(desktop_delay(events, 65000, False, audio=True), .00015)
        self.assertEqual(desktop_delay(events, 65000, True, audio=True), .0012)
        events[104] = 1
        self.assertEqual(desktop_delay(events, 7000, False, audio=True), .0009)
        struct.pack_into('<I', events, 132, 30000)
        self.assertEqual(desktop_delay(events, 30031, False, audio=True), .00045)
        self.assertEqual(desktop_delay(events, 30032, False, audio=True), .00155)
        self.assertEqual(desktop_delay(events, 30999, False, audio=True), .00155)
        self.assertEqual(desktop_delay(events, 31000, False, audio=True), .00045)
        self.assertEqual(desktop_delay(events, 30040, True, audio=True), .0012)
        self.assertEqual(desktop_delay(events, 30040, False), .0009)
        struct.pack_into('<I', events, 132, 0)
        self.assertEqual(desktop_delay(events, 30050, False, audio=True), .00045)
        struct.pack_into('<I', events, 116, 6500)
        self.assertEqual(desktop_delay(events, 6499, False, audio=True), .0009)
        self.assertEqual(desktop_delay(events, 6500, False, audio=True), .00155)
        self.assertEqual(desktop_delay(events, 16499, True, audio=True), .00155)
        self.assertEqual(desktop_delay(events, 16500, True, audio=True), .0013)
        struct.pack_into('<I', events, 116, 15500)
        self.assertEqual(desktop_delay(events, 21700, False, audio=True), .00155)
        self.assertEqual(desktop_delay(events, 25500, False, audio=True), .00045)
        from j5 import scan_active
        struct.pack_into('<I', events, 120, 70000)
        self.assertTrue(scan_active(events, 70064, am=True))
        self.assertFalse(scan_active(events, 70065, am=True))
        self.assertFalse(scan_active(events, 70000))
        self.assertEqual(desktop_delay(events, 70000, False, audio=True), .00045)
        self.assertEqual(desktop_delay(events, 70000, True, audio=True), .0012)
        self.assertEqual(desktop_delay(events, 70000, False), .00016)
        events[104] = 0
        struct.pack_into('<I', events, 92, 70000)
        self.assertEqual(desktop_delay(events, 69999, False), .00016)
        self.assertEqual(desktop_delay(events, 70000, False), .0035)
        self.assertEqual(desktop_delay(events, 70064, False), .0035)
        self.assertEqual(desktop_delay(events, 70065, False), .00016)
        self.assertEqual(desktop_delay(events, 70001, True), .0012)
        for offset, irq in ((64, 4), (64, 0x4000), (72, 1 << 20)):
            struct.pack_into('<I', events, offset, irq)
            self.assertEqual(desktop_delay(events, 70001, False), .00016)
            struct.pack_into('<I', events, offset, 0)
        struct.pack_into('<I', events, 92, 24000)
        self.assertEqual(desktop_delay(events, 24001, False), .0009)
        self.assertEqual(desktop_delay(events, 24001, True), .0013)

    def test_controller(self):
        with tempfile.TemporaryDirectory() as tmp:
            exe = Path(tmp) / 'test'
            subprocess.run(['cc', '-std=c11', '-Wall', '-Wextra', '-Werror',
                            '-I', str(Path(__file__).parent / 'shims'),
                            '-x', 'c', '-', '-o', exe], input=r"""
#include <assert.h>
#include <stdio.h>
#include <string.h>
static unsigned regs[4096], ev[10], *events = ev;
enum { RADIO_IRQ, M3_TICKS, TUNER_GPIO, TUNER_ACKS, SPI_IRQ, FM_SCAN_START, AUDIO_IRQ, AUDIO_ENABLED, EDMA_ENABLED, AM_SCAN_START };
static void put(unsigned a, unsigned v) { regs[a & 4095] = v; }
#include "j5_radio.h"
static unsigned char flash[1 << 24];
static unsigned width = 8;
#include "j5_spi.h"
static void test_spi(void) {
    unsigned cmd[] = {11,0,2,0,0};
    spi_access(0x4803017c,true,0x190f0f);
    for (unsigned i=0;i<20;i++) flash[512+i]=i+1;
    for (unsigned i=0;i<16;i++)
        assert(spi_access(0x48030138,true,i<5?cmd[i]:0));
    assert(!ev[SPI_IRQ]);
    spi_access(0x4803011c,true,0x20004);
    assert(ev[SPI_IRQ]==4);
    spi_access(0x48030118,true,4);
    assert(!ev[SPI_IRQ]);
    for (unsigned i=0;i<25;i++) {
        if (i==16) {
            for (unsigned j=16;j<25;j++) spi_access(0x48030138,true,0);
            assert(ev[SPI_IRQ]==0x20000);
            spi_access(0x48030118,true,0x20000);
        }
        assert(regs[0x13c]==(i<5?0:i-4));
        spi_access(0x4803013c,false,0);
    }
    assert(!ev[SPI_IRQ]);
    spi_access(0x48030110,true,2);
    assert(!spi_access(0x48030138,true,11));
}
#define W(a,v) radio_access(0x4819c000+(a), true, (v))
static void send(unsigned addr, const uint8_t *cmd, unsigned n) {
    W(0xac, addr); W(0x98,n); W(0xa4,0x8201);
    assert(ev[0]==0x4000);
    for (unsigned i=0;i<n;i++) W(0x9c,cmd[i]);
    assert(ev[0]==4);
    W(0x28,4);
    assert(!ev[0]);
}
int main(void) {
    test_spi();
    #define A(a,v) radio_access(0x4819e000+(a),true,(v))
    A(0xac,0x19); A(0x98,126); A(0xa4,0x8603);
    assert(!ev[AUDIO_IRQ]);
    ev[AUDIO_ENABLED] = 1;
    A(0xac,0x19); A(0x98,126); A(0xa4,0x8603);
    for (unsigned burst=0; burst<2; burst++) {
        assert(ev[AUDIO_IRQ]==0x4000 && regs[0xc0]==63);
        for (unsigned i=0;i<63;i++) A(0x9c,8+i);
        A(0x28,0x4000);
    }
    assert(ev[AUDIO_IRQ]==4);
    A(0x28,4);
    assert(!ev[AUDIO_IRQ]);
    A(0xac,0x20); A(0x98,1); A(0xa4,0x8603);
    assert(ev[AUDIO_IRQ]==2);
    A(0x10,2);
    assert(!ev[AUDIO_IRQ]);
    #undef A
    assert(radio_page(0x4819c098) && !radio_page(0x481a4000));
    W(0x10,2); assert(regs[0x90]==1);
    W(0xac,0x60); W(0x98,1); W(0xa4,0x8201); assert(ev[0]==2);
    W(0xac,0x61); W(0x98,65535); W(0xa4,0x8201); assert(ev[0]==2);
    for (unsigned addr=0x61;addr<=0x63;addr++) {
        send(addr,(uint8_t[]){2},1);
        W(0x98,9); W(0xa4,0x8001);
        assert(ev[0]==0x2000);
        uint8_t buf[9];
        for(unsigned i=0;i<9;i++) {
            buf[i]=regs[0x9c];
            radio_access(0x4819c09c,false,buf[i]);
        }
        assert(ev[0]==4 && buf[0]==0x80 && buf[2]==61 && buf[8]==6);
    }
    // All three PART_INFO transfers completed on the same simulated tick.
    tuner_gpio_write(0x481ac038, 0x1c0000);
    ev[M3_TICKS]=2; tuner_tick(); assert(!ev[TUNER_GPIO]);
    ev[M3_TICKS]=3; tuner_tick(); assert(ev[TUNER_GPIO]==0x100000);
    tuner_gpio_write(0x481ac030,0x80000);
    assert(ev[TUNER_GPIO]==0x100000 && !ev[TUNER_ACKS]);
    for (unsigned bit=0;bit<3;bit++) {
        assert(regs[0x30]==(1u<<(18+(bit+2)%3)));
        tuner_gpio_write(0x481ac030,0x1c0000);
    }
    assert(!ev[TUNER_GPIO] && ev[TUNER_ACKS]==3);
    tuner_gpio_write(0x481ac03c,0x1c0000);
    ev[M3_TICKS]=0xfffffffe;
    send(0x61,(uint8_t[]){2},1);
    ev[M3_TICKS]=1; tuner_tick(); assert(!ev[TUNER_GPIO]);
    tuner_gpio_write(0x481ac038,0x1c0000);
    assert(ev[TUNER_GPIO]==0x100000);
    tuner_gpio_write(0x481ac030,0x100000);
    // Leave pin 20 pending and deliver a second completion on pin 18.
    send(0x61,(uint8_t[]){2},1);
    ev[M3_TICKS]+=2; send(0x61,(uint8_t[]){2},1);
    ev[M3_TICKS]++; tuner_tick(); assert(ev[TUNER_GPIO]==0x100000);
    send(0x63,(uint8_t[]){2},1);
    ev[M3_TICKS]+=3; tuner_tick(); assert(regs[0x30]==0x100000);
    tuner_gpio_write(0x481ac030,0x100000);
    assert(regs[0x30]==0x40000);
    tuner_gpio_write(0x481ac030,0x40000);
    assert(!ev[TUNER_GPIO]);
    send(0x61,(uint8_t[]){0x13,0,1,2,3,4},6);
    send(0x61,(uint8_t[]){0x14,0,1,2},4);
    assert(tuners[0].reply[2]==3 && tuners[0].reply[3]==4 && !tuners[1].property[258]);
    ev[M3_TICKS]=45000;
    send(0x61,(uint8_t[]){0x30,0x40,0x22,0x6a},4);
    assert(ev[FM_SCAN_START]==45000);
    ev[M3_TICKS]=45030;
    send(0x62,(uint8_t[]){0x30,0,0x27,0x10},4);
    ev[M3_TICKS]=45032;
    send(0x61,(uint8_t[]){0x35,0},2);
    send(0x63,(uint8_t[]){0x30,0},2);
    send(0x61,(uint8_t[]){0x30,0,0,0,0,0,0,0},8);
    assert(ev[FM_SCAN_START]==45030);
    send(0x62,(uint8_t[]){0x32,0},2);
    assert(tuners[1].reply[0]==0x81 && tuners[1].reply[3]==0x27 && tuners[1].reply[4]==0x10);
    assert(tuners[1].reply[2]==1);
    send(0x62,(uint8_t[]){0x32,1},2);
    assert(tuners[1].reply[2]==1 && !tuners[1].complete);
    send(0x62,(uint8_t[]){0x32,0},2);
    assert(!tuners[1].reply[2]);
    send(0x63,(uint8_t[]){0x30,0,0,0},4);
    send(0x63,(uint8_t[]){0x32,1},2);
    assert(!tuners[2].reply[2]);
    send(0x63,(uint8_t[]){0x40,0,3,0xe8},4);
    send(0x63,(uint8_t[]){0x42,1},2);
    assert(!tuners[2].reply[2]);
    assert(tuners[2].frequency==1000 && tuners[1].frequency==10000);
    send(0x62,(uint8_t[]){0x13,0,0,0,4,4},6);
    ev[M3_TICKS]+=3;
    tuner_tick();
    assert(!tuner_busy);
    send(0x62,(uint8_t[]){0x32,1},2);
    send(0x62,(uint8_t[]){0x35,0},2);
    assert(!tuner_busy && tuners[1].reply[0]==0x80);
    send(0x61,(uint8_t[]){0x35,0},2);
    send(0x63,(uint8_t[]){0x32,1},2);
    assert(tuner_busy==5);
    send(0x62,(uint8_t[]){0x30,0,0x27,0x10},4);
    assert(tuner_busy==7);
    ev[M3_TICKS]+=3;
    tuner_tick();
    send(0x62,(uint8_t[]){0x32,1},2);
    assert(tuner_busy==2 && tuners[1].reply[2]==1);
    // Only the observed 0x61 setup can start an early EDMA window.
    unsigned last=ev[FM_SCAN_START], freq=tuners[0].frequency;
    ev[M3_TICKS]=76000;
    uint8_t setup[]={0x1a,3,0,0,0};
    send(0x61,setup,5);
    send(0x61,(uint8_t[]){0x13,0,0,0,4,4},6);
    send(0x61,setup,5);
    assert(ev[FM_SCAN_START]==last);
    ev[EDMA_ENABLED]=1;
    send(0x62,setup,5);
    send(0x61,setup,4);
    send(0x61,(uint8_t[]){0x1a,2,0,0,0},5);
    assert(ev[FM_SCAN_START]==last);
    send(0x61,setup,5);
    assert(ev[FM_SCAN_START]==76000 && tuners[0].frequency==freq);
    ev[M3_TICKS]=81000;
    send(0x61,(uint8_t[]){0x40,0x40,2},3);
    assert(ev[FM_SCAN_START]==76000);
    send(0x61,(uint8_t[]){0x40,0x40,2,28},4);
    assert(ev[FM_SCAN_START]==76000 && ev[AM_SCAN_START]==81000 && tuners[0].frequency==540);
    ev[M3_TICKS]=81060;
    send(0x63,(uint8_t[]){0x40,0x40,2,28},4);
    assert(ev[FM_SCAN_START]==81060 && ev[AM_SCAN_START]==81000);
}
""", text=True, check=True)
            subprocess.run([exe], check=True)
