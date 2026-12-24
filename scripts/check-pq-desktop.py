"""Verify a completed, sustained Technisat desktop run with a MENU event."""
import json
from pathlib import Path
import re
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from miblab import check_network
from j5 import validate, validate_dsp, validate_services


def check(folder):
    summary = json.loads((folder/'summary.json').read_text())
    imx = (folder/'console.txt').read_text(errors='replace')
    board = (folder/'j5.log').read_text(errors='replace')
    status = (folder/'j5-status.txt').read_text().strip()
    print(folder.name, status)
    match = re.fullmatch(r'PCIe link=2 TX=(\d+) RX=(\d+) GPIO=(\d+)/(\d+) '
                         r'watchdog responses=(\d+) accepted=(\d+) CarCom=(\d+)/(\d+)', status)
    if not match or min(map(int, match.groups())) == 0:
        return ['missing two-way PCIe or service traffic']
    ticks = max(map(int, re.findall(r'M3-1 slice (\d+) pc', board)), default=0)
    errors = validate(board, ticks) + validate_dsp(board, ticks)
    errors += validate_services(board, imx, *map(int, match.groups()[4:]))
    if ticks < 24000:
        errors.append('short session')
    if 'tsd.mibstd2.cpu.root -main=10.200.1.2' not in imx or 'labj5.so' in (folder/'shims.json').read_text():
        errors.append('native CPU root')
    checks = summary['checks']
    if not all(checks.values()) or not checks.get('checkpoint') or not checks.get('input_ready'):
        errors.append('desktop checks')
    if not any(e.get('logged') and e.get('context') == 'Menu' and e.get('frame')
               and (folder/e['frame']).is_file() for e in summary['events']):
        errors.append('MENU event with captured frame')
    return errors


if __name__ == '__main__':
    check_network()
    if not sys.argv[1:]:
        sys.exit('Provide one or more completed session directories')
    failed = False
    for arg in sys.argv[1:]:
        errors = check(Path(arg))
        print(', '.join(errors) if errors else 'Passed')
        failed |= bool(errors)
    sys.exit(failed)
