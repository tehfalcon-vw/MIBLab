"""Compile all four host plugin configurations once, at package time."""
import os
from pathlib import Path
import shutil
import sys
import tempfile

from boot import compile_plugin
from miblab import check_network

check_network()
root = Path(sys.argv[1]).resolve()
angle = Path(os.environ.get('MIBLAB_ANGLE','/Applications/Arduino IDE.app/Contents/Frameworks/Electron Framework.framework/Versions/A/Libraries'))
(root/'Angle').mkdir(exist_ok=True)
for name in ('libEGL.dylib','libGLESv2.dylib','libvk_swiftshader.dylib','vk_swiftshader_icd.json'):
    shutil.copy2(angle/name, root/'Angle'/name)
(root/'Plugins').mkdir(exist_ok=True)
os.environ['MIBLAB_LIVE']='1'
with tempfile.TemporaryDirectory() as tmp:
    for name in ('delphi','ts','vw','audi'):
        compile_plugin(Path(tmp),display=name=='delphi',mmx=name in ('vw','audi'),gl=True,audi=name=='audi')
        shutil.copy2(Path(tmp)/'uart.dylib',root/'Plugins'/(name+'.dylib'))
