"""Local K3345 HMI state. Never import guest paths or executable content."""
import datetime
import fcntl
import json
import os
from pathlib import Path
import re
import tempfile

FREQUENCIES = {88300, 95100, 102500}
BOUNDS = {
    **{k: (-9, 9) for k in ('Bass','Treble','Balance','Fader')},
    'NoiseCompensation': (0, 7), 'DoorLockingAutoLock': (0, 3),
    'DoorLockingUnlockingMode': (0, 8), 'DoorLockingComfortOpenSettings': (0, 63),
    'ClockFormat': (0, 4), 'DateFormat': (0, 8),
    **{k: (0, 1) for k in ('DoorLockingClBootLock','DoorLockingMirrorProtection',
         'DoorLockingConfirmation','EasyEntrySteeringColumn','WiperRainSensorOnOff',
         'ClockDayLightSaving','DoorLockingAutoUnlock')},
}
EVENT = re.compile(rb'AUDI-SAVE ([A-Za-z]+) ([0-9,:-]{1,1024})!')


def valid(key, value):
    if not isinstance(value, str) or len(value)>1024:
        return False
    if key == 'Presets':
        slots=set()
        for item in value.split(',') if value else ():
            if not re.fullmatch(r'[1-9][0-9]?:[0-9]{5,6}', item):
                return False
            slot, freq=map(int,item.split(':'))
            if freq not in FREQUENCIES or slot in slots:
                return False
            slots.add(slot)
        return True
    if key=='ClockOffset':
        return bool(re.fullmatch(r'-?[0-9]{1,10}',value)) and abs(int(value))<3162240000
    if not re.fullmatch(r'-?[0-9]{1,9}',value):
        return False
    n=int(value)
    if key=='Station':
        return n in FREQUENCIES
    if key=='ClockDate':
        try:
            return len(value)==8 and 2000<=datetime.datetime.strptime(value,'%Y%m%d').year<=2099
        except ValueError:
            return False
    if key=='ClockTime':
        return 0<=n<86400
    return key in BOUNDS and BOUNDS[key][0]<=n<=BOUNDS[key][1]


class Profile:
    def __init__(self, directory, name=None):
        self.offset=0
        self.values={}
        self.path=None
        if name is None:
            return
        if not re.fullmatch('[a-zA-Z0-9_-]{1,48}',name):
            raise ValueError('Invalid profile name')
        directory=Path(directory)
        directory.mkdir(mode=0o700,exist_ok=True,parents=True)
        self.path=directory/(name+'.json')
        self.lock=(directory/(name+'.lock')).open('a')
        try:
            fcntl.flock(self.lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError:
            self.lock.close()
            raise ValueError('Profile in use. Wait for the other session to close or choose another profile') from None
        try:
            if self.path.exists():
                self.values=json.loads(self.path.read_text())
                if not isinstance(self.values,dict) or not all(valid(k,v) for k,v in self.values.items()):
                    raise ValueError('Invalid K3345 profile data')
        except Exception:
            self.lock.close()
            raise

    def library(self):
        now=datetime.datetime.now()+datetime.timedelta(seconds=int(self.values.get('ClockOffset',0)))
        defaults=dict(ClockDate=now.strftime('%Y%m%d'),ClockTime=now.hour*3600+now.minute*60+now.second)
        defaults.update(self.values)
        data=''.join(f'{k}={v}\n' for k,v in sorted(defaults.items()))
        return 'labgl/audi.properties',data.encode('ascii'),''

    def tick(self, serial):
        if not self.path or len(serial)==self.offset:
            return
        changed=False
        for match in EVENT.finditer(serial,self.offset):
            key,value=(part.decode('ascii') for part in match.groups())
            self.offset=match.end()
            if not valid(key,value) or key=='ClockOffset':
                continue
            if key in ('ClockTime','ClockDate'):
                # Keep the simulated wall clock running while QEMU is off.
                now=datetime.datetime.now().replace(microsecond=0)
                prev=now+datetime.timedelta(seconds=int(self.values.get('ClockOffset',0)))
                if key=='ClockTime':
                    edited=datetime.datetime.combine(prev.date(),datetime.time())+datetime.timedelta(seconds=int(value))
                else:
                    edited=datetime.datetime.combine(datetime.datetime.strptime(value,'%Y%m%d').date(),prev.time())
                key,value='ClockOffset',str(int((edited-now).total_seconds()))
            if self.values.get(key)!=value:
                self.values[key]=value
                changed=True
        self.offset=max(self.offset,len(serial)-1100)
        if changed:
            with tempfile.NamedTemporaryFile(mode='w',dir=self.path.parent,delete=False) as tmp:
                json.dump(self.values,tmp,sort_keys=True,indent=2)
                tmp.flush()
                os.fsync(tmp.fileno())
            os.replace(tmp.name,self.path)

    def close(self):
        if self.path:
            self.lock.close()
