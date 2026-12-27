"""Offline evidence checks using synthetic process snapshots and bitmaps."""
from pathlib import Path
import struct
import tempfile
import unittest
import zlib

import technisat


class TechnisatTest(unittest.TestCase):
    def test_screen_uart(self):
        row = '   40967 /sbin/screen -c /usr/lib/graphics/iMX6X/graphics.conf'
        log = '17301000000   INFO [0x800000, 0x1000000, 0xe6c15f22] Coding: AUX: false'
        for prefix, expected in [(log, True), ('echo ', False), (row+'\n'+log, False)]:
            checks = {}
            technisat.hmi_status(f'SNAPSHOT\n{prefix}{row}\nFINAL-PROCESSES\n{row}\nFINAL-END\n', checks)
            self.assertEqual(checks['screen'], expected)

    def test_screen_after_j9_persistence_warning(self):
        row = '   40967 /sbin/screen -c /usr/lib/graphics/iMX6X/graphics.conf'
        warning = ('56238971469   WARN [0x1, 0x20, 0xe6c15f22] Could not load declaration data for '
                   'module Media, peristableId = 7( namespace = 5057, key = 34342961152) \n'
                   'Using defaults values instead! Cause: Invalid data for NS=5057, key=0 cause=data is null')
        for first, expected in [(warning+row, True), (warning.replace('\n', '\n\n')+row, True),
                                (warning.replace('NS=5057', 'NS=5058')+row, False),
                                (warning+row.replace('40967', '40968'), False),
                                (warning+'echo '+row, False), (warning+row+'\n'+row, False)]:
            checks = {}
            technisat.hmi_status(f'SNAPSHOT\n{first}\nFINAL-PROCESSES\n{row}\nFINAL-END\n', checks)
            self.assertEqual(checks['screen'], expected)

    def test_root_after_j9_error(self):
        log = '58774000000  ERROR [0x80, 0x8, 0xe6c15f22] Service is not registered!'
        row = '  409611 /tsd/bin/root/tsd.mibstd2.cpu.root -main=10.200.1.2 -file=/proc/boot/cpu.lab'
        for first, expected in [(log+row, True), (log+row.replace('409611', '409610'), False),
                                (log+row+'changed', False), ('ERROR '+row, False),
                                (log+row+'\n'+log+row, False)]:
            text = f'SNAPSHOT\n{first}\nFINAL-PROCESSES\n{row}\nFINAL-END\n'
            self.assertEqual(technisat.serial_identity(text, 'root'), expected)

    def test_initial_split_after_logger(self):
        log = '63444993772   INFO [0x40000, 0x1, 0xbbad0b83] First view start'
        for pid in [' 1302542', '  102542', '   72542']:
            row = pid + ' /j9/bin/j9 ' + 'x'*2100 + ' de.vw.mib.MIBMain'
            initial = log + row[:1024] + '\n' + log + '\n' + row[1024:]
            for first, ok in [(initial, True), (initial.replace('2542', '2543'), False),
                              (initial.replace('xxx', 'xx', 1), False),
                              (initial + '\n' + initial, False),
                              (initial.replace('\n'+log, '\nunrelated'), False)]:
                uart = f'SNAPSHOT\n{first}\nFINAL-PROCESSES\n{row}\nFINAL-END\n'
                self.assertEqual(technisat.serial_identity(uart, 'mibmain'), ok)

    def test_declaration_warning_between_j9_command_chunks(self):
        row = '  234567 /j9/bin/j9 ' + 'x'*1080 + 'y'*1100 + ' de.vw.mib.MIBMain'
        warning = ('37457000000   WARN [0x1, 0x20, 0xe6c15f22] Could not load declaration data for '
                   'module Test, peristableId = 1( namespace = 5060, key = 8573157376) \n'
                   'Using defaults values instead! Cause: Invalid data for NS=5060, key=0 cause=data is null')
        log = '37923000000   INFO [0x1, 0x1, 0xe6c15f22] startup'
        nested = '00:00:31.511\t[Error]\t[iMX6.tsd.display.Window]\ttest'
        marker = log + 'TS-PERSISTENCE-EMPTY\n'
        for record, ok in [(warning, True), (warning.replace('\n', '\n\n'), True),
                           (warning+nested+'\n', True), (marker, True),
                           (warning+nested.replace('iMX6.', 'other.')+'\n', False),
                           (marker.replace('-EMPTY', '-UNKNOWN'), False),
                           (warning.replace('NS=5060', 'NS=5051')+nested+'\n', False),
                           (warning.replace('NS=5060', 'NS=5057'), False),
                           (warning.splitlines()[1], False), (warning+' garbage', False),
                           (warning+'\nunrelated', False), (warning+'\n'+row, False)]:
            gap = record+'\n'+log+'\n'+warning+'\n'
            split = row[:1024]+gap+row[1024:2048]+log+row[2048:]
            for first, last in ((split, row), (row, split)):
                text = f'SNAPSHOT\n{first}\nFINAL-PROCESSES\n{last}\nFINAL-END\n'
                self.assertEqual(technisat.serial_identity(text, 'mibmain'), ok)
                for source, change in (('234567','234568'), ('yyy','yzy')):
                    self.assertFalse(technisat.serial_identity(text.replace(source,change,1), 'mibmain'))

    def test_delayed_logger_terminator_at_second_pidin_boundary(self):
        row = ' 1122318 /j9/bin/j9 ' + 'A'*1030 + 'B'*1070 + ' de.vw.mib.MIBMain'
        log = '57232808166   INFO [0x40000, 0x2, 0xbbad0b83] DM I enterView'
        for start, end, ok in [(log+'\n'+log, '\n', True), ('', '\n', False),
                               (log+'\n', '\n', False), (log, '\n\n', False),
                               (log, 'X\n', False), ('unknown', '\n', False)]:
            split = row[:1024] + start + row[1024:2048] + end + row[2048:]
            for left, right in [(split, row), (row, split)]:
                uart = f'SNAPSHOT\n{left}\nFINAL-PROCESSES\n{right}\nFINAL-END\n'
                self.assertEqual(technisat.serial_identity(uart, 'mibmain'), ok)
                self.assertFalse(technisat.serial_identity(
                    uart.replace('1122318', '1122320', 1), 'mibmain'))

    def test_final_j9_split(self):
        row = ' 1150990 /j9/bin/j9 ' + 'x'*2100 + ' de.vw.mib.MIBMain'
        log = '129121680818   INFO [0x1, 0x1, 0xe6c15f22] startup'
        for gap, expected in [(log+'\njava.lang.Exception: test\n\tat a.b.C\n'+log, True),
                              (log+'\nother process\n'+log, False)]:
            last = row[:2048] + gap + row[2048:]
            text = f'SNAPSHOT\n{row}\nFINAL-PROCESSES\n{last}\nFINAL-END\n'
            self.assertEqual(technisat.serial_identity(text, 'mibmain'), expected)

    def test_both_j9_boundaries_in_either_sample(self):
        row = ' 1003534 /j9/bin/j9 ' + 'x'*1020 + 'y'*1090 + ' de.vw.mib.MIBMain'
        log = '45355000000   INFO [0x400, 0x40000000, 0xe6c15f22] startup'
        full = (log+row[:1024]+'\n'+log+'\n'+row[1024:2048]+log+'\n'+row[2048:])
        both = row[:1024]+log+'\n'+log+row[1024:2048]+'\n'+log+row[2048:]
        for split, expected in [(full, True), (both, True), (full.replace('1003534','1003535'), False),
                                (full.replace('yyy', 'yzy', 1), False),
                                (both.replace('\n'+log, '\nforeign', 1), False),
                                (both+'\n'+row, False), ('shell> '+full, False),
                                (row[:1100]+log+'\n'+row[1100:], False),
                                (row.replace('xxx', 'xxy', 1), False)]:
            for first, last in ((split, row), (row, split)):
                text=f'SNAPSHOT\n{first}\nFINAL-PROCESSES\n{last}\nFINAL-END\n'
                checks={}
                technisat.hmi_status(text, checks)
                self.assertEqual(checks['mibmain'], expected)
        self.assertFalse(technisat.serial_identity(
            f'SNAPSHOT\n{both}\nFINAL-PROCESSES\n{full}\nFINAL-END\n', 'mibmain'))

    def test_mibmain_identity(self):
        command=' 123 /j9/bin/j9 -Xmx126m de.vw.mib.MIBMain'
        for first,last,expected in [(command,command,True),('',command,False),
                                    (command,command.replace('123','456'),False),
                                    ('+ '+command,'+ '+command,False)]:
            checks={}
            text=f'boot\nSNAPSHOT\n{first}\nFINAL-PROCESSES\n{last}\nFINAL-END\n'
            technisat.hmi_status(text,checks)
            self.assertEqual(checks['mibmain'],expected)

    def test_bmp_row_next_to_startup_exception(self):
        header = bytearray(54)
        header[:2] = b'BM'
        struct.pack_into('<IIiiHH', header, 10, 54, 40, 64, -1, 1, 32)
        image = header + bytes(range(256))
        payload = zlib.compress(image).hex()
        rows = ['BMP ' + payload[i:i+256] for i in range(0, len(payload), 256)]
        trace = ('java.lang.Exception: (SOUTHSIDE)Domain timeout(s) for: '
                 '13[DOMAINID_STARTUP_DOMAIN_POST] (state: 8),\n'
                 '\tat de.vw.mib.asl.framework.internal.startupv7r.operation.'
                 'StartDomainsOperation.handleTimeout(Unknown Source)')
        rows[0] += trace
        text = ('boot\nBMP-BEGIN /dev/screen/0/win-0/win-0-2.bmp\n'
                + '\n'.join(rows) + '\nBMP-END\n')
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)
            name = 'win-0-2.bmp'
            self.assertIn(name, technisat.extract_frames(path, text))
            self.assertEqual((path/name).read_bytes(), image)
            for broken in (text.replace(trace, 'unknown'),
                           text.replace('\tat de.vw.mib.', '\tat unrelated.'),
                           text.replace(trace, '00' + trace),
                           text.replace(rows[0], rows[0][:258] + trace),
                           text.replace(rows[0][:6], 'BMP 00', 1),
                           text.replace('BMP-END', 'BMP-EN')):
                self.assertFalse(technisat.extract_frames(path, broken))

    def test_bmp_capture(self):
        header=bytearray(54)
        header[:2]=b'BM'
        struct.pack_into('<IIiiHH',header,10,54,40,2,-1,1,32)

        def uart(number,pixels):
            payload=zlib.compress(header+pixels).hex()
            return (f'BMP-BEGIN /dev/screen/0/win-0/win-0-{number}.bmp\n'
                    f'BMP {payload}\nBMP-END\n')

        log = '148908751984   INFO [0x1, 0x1, 0xe6c15f22] startup'
        mixed = uart(1,bytes(8)).replace('.bmp\n', '.bmp'+log+'\n').replace('BMP ',log+'BMP ').replace('BMP-END','BMP-END'+log)
        with tempfile.TemporaryDirectory() as folder:
            self.assertIn('win-0-1.bmp', technisat.extract_frames(Path(folder),'boot\n'+mixed))
            both = uart(1, bytes(8)).replace('BMP-BEGIN', log+'BMP-BEGIN').replace('BMP-END', log+'BMP-END')
            self.assertIn('win-0-1.bmp', technisat.extract_frames(Path(folder), 'boot\n'+both))
            self.assertFalse(technisat.extract_frames(Path(folder), 'boot\n'+both.replace('BMP-END','BMP-EN')))
            early = mixed.replace('148908751984', '87392472848')
            self.assertIn('win-0-1.bmp', technisat.extract_frames(Path(folder), 'boot\n'+early))
            self.assertFalse(technisat.extract_frames(Path(folder),'boot\n'+mixed.replace('BMP ', 'BMP ff')))
        text='boot\n'+uart(1,bytes(8))+uart(2,b'abcdef12')+uart(3,bytes(7))
        with tempfile.TemporaryDirectory() as folder:
            frames=technisat.extract_frames(Path(folder),text)
            self.assertEqual(set(frames),{'win-0-1.bmp','win-0-2.bmp'})
            self.assertTrue(frames['win-0-1.bmp']['uniform'])
            self.assertFalse(frames['win-0-2.bmp']['uniform'])
            self.assertEqual((Path(folder)/'win-0-2.bmp').read_bytes(),header+b'abcdef12')

    def test_keyboard_and_swap_evidence(self):
        # Simulate log interleaving and animation. Matching images outside the
        # expected key interval must not pass.
        uart = b''
        calls = []
        frames = []
        for i, (key,context) in enumerate((('MENU','Menu'),('RADIO','Tuner'),('RETURN','Menu'))):
            uart += f'TS-{key}-INPUT\r\nContextChangeEvent - context: {context}\r\n'.encode()
            calls.append(f'frame {i} capture {i} uart {len(uart)}')
            frames.append(dict(path=f'frame-{i:05d}.png',uniform=False,
                               menu_tiles=technisat.MENU_TILES['plus'] if i!=1 else '',
                               fm_controls=technisat.FM_CONTROLS if i==1 else ''))
        def check():
            return technisat.visual_status('plus',frames,'\n'.join(calls),uart)['round_trip']
        self.assertTrue(check())
        for reviewed in (technisat.AM_1170_CONTROLS, technisat.AM_1170_COMPACT,
                         technisat.AM_1170_SCALE, technisat.AM_1170_NAR_SCALE, technisat.FM_883_COMPACT):
            frames[1]['fm_controls']=reviewed
            self.assertTrue(check())
        frames[1]['uniform']=True
        self.assertFalse(check())
        frames[1]['uniform']=False
        for reviewed in technisat.FM_997_RESTORED:
            frames[1]['fm_controls']=reviewed
            self.assertFalse(check())
        frames[1]['fm_controls']=technisat.RESTORED_FM['plus']
        self.assertFalse(check())
        uart=b'PQ-VAULT-RESTORED\n'+uart
        calls=[line.rsplit(' ',1)[0]+' '+str(int(line.rsplit(' ',1)[1])+len(b'PQ-VAULT-RESTORED\n')) for line in calls]
        self.assertTrue(check())
        for reviewed in technisat.FM_997_RESTORED:
            frames[1]['fm_controls']=reviewed
            self.assertTrue(check())
        frames[1]['fm_controls']=technisat.RESTORED_FM['nav']
        self.assertFalse(check())
        frames[1]['fm_controls']=technisat.FM_CONTROLS
        frames[2]['uniform']=True
        self.assertFalse(check())
        frames[2]['uniform']=False
        calls[1]=calls[1].split('uart')[0]+'uart 0'
        self.assertFalse(check())
        calls[1]=calls[1].split('uart')[0]+f"uart {uart.index(b'TS-RETURN')}"
        self.assertTrue(check())
        uart=uart.replace(b'context: Tuner',b'context: Media')
        self.assertFalse(check())

    def test_unknown_entry_fails_closed(self):
        for body in (b'echo no-entry', b' de.vw.mib.MIBMain de.vw.mib.MIBMain'):
            with self.assertRaises(ValueError):
                technisat.dsi_launcher(body)
        body=b'j9 de.vw.mib.MIBMain'
        self.assertEqual(technisat.dsi_launcher(body),b'j9 -classpath /j9 TechnisatDsi de.vw.mib.MIBMain')
