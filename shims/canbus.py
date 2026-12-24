"""CANable 2 receive path to the existing OEM key adapter. No CAN transmit API."""
import fcntl
import plistlib
import subprocess
import os
import re
import termios
import time
import tty
from manual_input import send

active = None
# PQ mMFL_Tasten and later wheel variants share these non-conflicting keys.
BUTTONS = {0x09:'left',0x0a:'right',0x02:'right',0x03:'left',0x29:'return',
           0x1a:'phone',0x1c:'phone',0x20:'mute',0x2a:'voice',0x19:'voice'}
SPEEDS = (b'S6',b'S3',b'S4',b'S5')
LENGTHS = (*range(9),12,16,20,24,32,48,64)


def frame(line):
    if not re.fullmatch('[tTdDbB][0-9a-fA-F]{4,137}',line):
        raise ValueError('Invalid SLCAN data frame')
    width = 8 if line[0].isupper() else 3
    ident = line[1:1+width].upper()
    if len(ident)!=width or int(ident,16) >= (1 << (29 if width==8 else 11)) or len(line)<2+width:
        raise ValueError('Invalid CAN identifier')
    dlc = int(line[1+width],16)
    data = bytes.fromhex(line[2+width:])
    if len(data)!=LENGTHS[dlc] or (dlc>8 and line[0] in 'tT'):
        raise ValueError('Invalid CAN length')
    return ident,data


def ports(devices):
    found=set()
    def visit(device,match=False):
        if 'idVendor' in device:
            match = device.get('idVendor')==0x16d0 and device.get('idProduct')==0x117e
        path=device.get('IOCalloutDevice','')
        if match and re.fullmatch(r'/dev/cu\.usbmodem[A-Za-z0-9._-]+',path):
            found.add(path)
        for child in device.get('IORegistryEntryChildren',[]): visit(child,match)
    for device in devices: visit(device)
    return sorted(found)


def discover():
    raw=subprocess.check_output(['/usr/sbin/ioreg','-a','-r','-c','IOUSBHostDevice','-l','-w0'],timeout=3)
    return ports(plistlib.loads(raw)) if raw.strip() else []


class Bridge:
    def __init__(self):
        self.fd = None
        self.port = None
        self.buffer = b''
        self.count = self.errors = self.rate = 0
        self.deadline = self.publish_at = self.allow = self.scan = 0
        self.last = 'Listening'
        self.held = None

    def configure(self):
        self.commands = [b'C',SPEEDS[self.rate],b'M1',b'O']
        self.buffer = b''

    def connect(self):
        self.fd = os.open(self.port,os.O_RDWR|os.O_NOCTTY|os.O_NONBLOCK|os.O_NOFOLLOW)
        fcntl.ioctl(self.fd,termios.TIOCEXCL)
        self.original = termios.tcgetattr(self.fd)
        tty.setraw(self.fd,termios.TCSANOW)
        attr = termios.tcgetattr(self.fd)
        attr[4] = attr[5] = termios.B115200
        termios.tcsetattr(self.fd,termios.TCSANOW,attr)
        termios.tcflush(self.fd,termios.TCIFLUSH)
        self.configure()

    def close(self):
        if self.fd is not None:
            try:
                if hasattr(self,'original'):
                    os.write(self.fd,b'C\r')
                    termios.tcsetattr(self.fd,termios.TCSANOW,self.original)
            except OSError:
                pass
            finally:
                os.close(self.fd)
                self.fd = None

    def receive(self, folder, now, ident, data):
        self.count += 1
        if ident != '5C1' or len(data)!=4: return
        code = data[0]
        if self.held==code: return
        self.held=code
        if code not in BUTTONS or now<self.allow: return
        try:
            self.last = BUTTONS[code]
            send(folder,self.last)
            self.allow = now + 0.3
            print('CAN input',ident,self.last,flush=True)
        except (ValueError,OSError):
            self.errors += 1

    def tick(self, folder, now):
        if self.fd is None:
            if now<self.deadline: return
            self.deadline=now+3
            devices=discover()
            if len(devices)!=1:
                (folder/'can.status').write_text('No adapter' if not devices else 'Multiple adapters')
                return
            self.port=devices[0]
            self.connect()
            self.deadline=now
        try:
            chunk = os.read(self.fd,32768)
            if not chunk: raise OSError('Adapter disconnected')
        except BlockingIOError:
            chunk = b''
        if b'\x07' in chunk: raise OSError('SLCAN command rejected')
        lines = (self.buffer+chunk).replace(b'\n',b'\r').split(b'\r')
        self.buffer = lines.pop()
        if len(self.buffer)>160: raise OSError('Invalid SLCAN stream')
        if self.commands:
            if now >= self.deadline:
                command = self.commands.pop(0)+b'\r'
                if os.write(self.fd,command)!=len(command): raise OSError('Short serial write')
                self.deadline = now + .2
                self.scan = now + 2
            return
        for line in lines:
            if not line: continue
            try: sample = frame(line.decode('ascii'))
            except ValueError:
                self.errors += 1
                continue
            self.receive(folder,now,*sample)
        if not self.count and now>=self.scan:
            self.rate=(self.rate+1)%len(SPEEDS)
            self.configure()
        if now>=self.publish_at:
            self.publish_at = now+1
            (folder/'can.status').write_text(f'RX {self.count} · {self.last}' if self.count else 'Listening')


def poll(folder):
    global active
    if not (folder/'can.enabled').exists() or (folder/'closing').exists():
        if active is not None:
            active.close()
            active = None
        return
    if active is None: active = Bridge()
    try:
        active.tick(folder,time.monotonic())
    except (OSError,termios.error,subprocess.SubprocessError,plistlib.InvalidFileException) as exc:
        active.close()
        active = Bridge()
        active.deadline=time.monotonic()+5
        print('CAN stopped',exc,flush=True)
        (folder/'can.status').write_text('Disconnected')
