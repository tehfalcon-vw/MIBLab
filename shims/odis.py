"""Offline 5F parameter memory. Never send diagnostic requests to a physical ECU."""
import json
from pathlib import Path
import re
import xml.etree.ElementTree as ET

MAX_XML = 8 << 20
LIMIT = 1 << 20
# Same address and record sizes on the four supplied trains.
MAPPED = {0x280:('further',22,202),0x2d00:('languages',389,201)}
memory = {}


def parse(raw):
    if len(raw)>MAX_XML or b'\0' in raw or re.search(br'<!\s*(DOCTYPE|ENTITY)',raw,re.I):
        raise ValueError('Use a UTF-8 ODIS file without DTDs or entities, up to 8 MiB')
    result = {}
    for node in ET.fromstring(raw.decode('utf-8-sig')).iter():
        if node.tag.split('}')[-1] != 'PARAMETER_DATA':
            continue
        if int(node.attrib['DIAGNOSTIC_ADDRESS'],16)!=0x5f:
            raise ValueError('Only address 005F is supported')
        address = int(node.attrib['START_ADDRESS'],16)
        text = (node.text or '').strip()
        if len(node) or not re.fullmatch(r'0[xX][0-9a-fA-F]{2}(?:\s*,\s*0[xX][0-9a-fA-F]{2})*,?',text):
            raise ValueError('Expected comma-separated ODIS byte values')
        data = bytes.fromhex(''.join(re.findall('0[xX](..)',text)))
        if not 0 <= address <= 0xffffff or len(data)+address > 0x1000000:
            raise ValueError('Invalid parameter address')
        if any(address < prior+len(value) and prior < address+len(data) for prior,value in result.items()):
            raise ValueError('Overlapping ODIS records')
        if address in MAPPED and len(data)!=MAPPED[address][1]:
            raise ValueError('Unexpected parameter size at '+hex(address))
        if address==0x2d00 and data[0]>64:
            raise ValueError('Invalid language count')
        result[address]=data
        if len(result)>128 or sum(map(len,result.values()))>LIMIT:
            raise ValueError('Dataset exceeds VM parameter memory')
    if not result:
        raise ValueError('No 005F PARAMETER_DATA entries')
    return result


def read_source(source):
    if not source.is_file() or source.suffix.lower()!='.xml':
        raise ValueError('Choose a regular ODIS .xml file')
    with source.open('rb') as f:
        return parse(f.read(MAX_XML+1))


def serialize(records):
    body = []
    for address, value in sorted(records.items()):
        body.append(f'<PARAMETER_DATA DIAGNOSTIC_ADDRESS="0x005F" START_ADDRESS="0x{address:06X}">')
        body.append(','.join('0x%02X'%x for x in value))
        body.append('</PARAMETER_DATA>')
    return ('<MESSAGE>'+''.join(body)+'</MESSAGE>').encode()


def configure(folder, source, clear):
    global memory
    path = folder/'desktop.ods'
    if clear:
        path.unlink(missing_ok=True)
    memory=parse(path.read_bytes()) if path.exists() else {}
    if source is not None:
        combined={**memory,**read_source(source)}
        raw=serialize(combined)
        records=parse(raw)
        tmp=path.with_suffix('.ods.new')
        tmp.write_bytes(raw)
        tmp.replace(path)
        memory=records
    if memory:
        print('ODIS',len(memory),'blocks',sum(map(len,memory.values())),'bytes',flush=True)


def guest():
    for address, data in memory.items():
        yield 'labmedia/odis/%06x'%address,data,''
        if address in MAPPED:
            yield 'labmedia/'+MAPPED[address][0],data,''


def save(folder):
    if not memory: return
    records=[]
    for address,data in memory.items():
        info=dict(address=f'0x{address:06X}',bytes=len(data),guest=f'/labmedia/odis/{address:06x}')
        if address in MAPPED:
            name,size,key=MAPPED[address]
            info.update(record=name,namespace=52166966,key=key)
            if name=='languages':
                info['requested']=[data[i:i+5].decode('ascii','replace') for i in range(1,1+6*data[0],6)]
            else:
                info['requested']=[data[i:i+5].decode('ascii','replace') for i in (0,6,12)]
        else: info['status']='Stored only'
        records.append(info)
    (folder/'odis.json').write_text(json.dumps(records,indent=2))



def preview(records):
    rows=[f'{len(records)} parameter blocks · {sum(map(len,records.values())):,} bytes']
    supported={'en_US','es_MX','fr_CA'}
    if 0x280 in records:
        default=records[0x280][:5].decode('ascii','replace')
        rows.append('Default interface language · '+default)
        if default not in supported:
            rows.append('This locale is absent from the US build. Expect firmware fallback.')
    if 0x2d00 in records:
        raw=records[0x2d00]
        locales=[raw[i:i+5].decode('ascii','replace') for i in range(1,1+raw[0]*6,6)]
        rows.append('Visible languages · '+str(len(locales)))
        rows.append('Matching US resources · '+(', '.join(sorted(set(locales)&supported)) or 'none'))
        if not set(locales)<=supported:
            rows.append('Unsupported entries can cause the entire list to be rejected.')
    if 0x3000 in records:
        rows.append('Audio parameters · stored without DSP processing')
    rest = sorted(set(records)-set(MAPPED))
    if rest:
        rows.append('Storage only · '+', '.join(f'0x{a:06X}' for a in rest[:12])+(' …' if len(rest)>12 else ''))
    return '\n'.join(rows)


if __name__=='__main__':
    import sys
    try:
        print(preview(read_source(Path(sys.argv[1]))))
    except (KeyError,ValueError,ET.ParseError,OSError) as exc:
        print('Invalid 5F XML. '+str(exc)[:180])
        raise SystemExit(1)
