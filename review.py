"""Local, script-free comparison of completed MIBLab cycles."""
from html import escape
import json
from pathlib import Path
import re


HEAD = """<!doctype html><html lang="en"><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; img-src 'self' file:; style-src 'unsafe-inline'">
<title>MIBLab · Test evidence</title>
<style>
*{box-sizing:border-box}body{background:#101419;color:#edf1f6;font:15px/1.5 system-ui;margin:0}
main{max-width:1290px;padding:34px 4%;margin:auto}h1{font-size:32px;letter-spacing:-.8px;margin:6px 0}
header,section{border-bottom:1px solid #39414c;padding:18px 0}
small,figcaption{font:12px ui-monospace,monospace;color:#acb9c8}a{color:#9bcaff;text-decoration:none}
a:hover{text-decoration:underline}strong{color:#67dbc8}b{color:#ffb174}
div{display:flex;align-items:baseline;gap:18px;flex-wrap:wrap}h2{font-size:18px;margin:0}
code{font-size:13px;overflow-wrap:anywhere;background:#222b36;padding:3px 7px;border-radius:4px}
article{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:12px;margin:14px 0}
figure{margin:0}img{width:100%;display:block;background:black;border:1px solid #39414c}
figcaption{margin-top:6px}nav{display:flex;gap:18px;flex-wrap:wrap}p{color:#bac6d2}
@media(max-width:680px){article{grid-template-columns:1fr}}
</style><main><small>MIBLAB &nbsp; / &nbsp; LOCAL QEMU EVIDENCE</small>"""


def pictures(summary):
    if 'events' in summary:
        return [event.get('frame') for event in summary['events'][:3]]
    proof = summary.get('visual', {})
    if 'restored' in proof:
        return [names[-1] if names else None for names in
                [proof['menu'], proof.get('fm_presets') or proof['radio'], proof['restored']]]
    return [proof.get(name, {}).get('path') for name in ('menu','radio','return')]


def render(folder):
    folder = Path(folder)
    data = json.loads((folder/'cycle.json').read_text())
    stages = data.get('stages') or {r['stage']:r for r in data['runs']}
    if set(stages) != {'baseline','patched','reset'}:
        raise ValueError('Expected a complete three-boot cycle')
    passed = data.get('passed',data.get('checks_passed',False))
    visual = data.get('visual_cycle',data.get('interaction_verified',False))
    title = escape(folder.name.rsplit('-cycle-',1)[0].title())
    family = {'technisat':'TechniSat','harman':'Harman','delphi-boots':'Delphi'}.get(folder.parent.name,'')
    lines = [HEAD, f'<header><h1>{family} {title}</h1><div>',
             '<strong>Checks passed</strong>' if passed else '<b>Checks failed</b>',
             '<strong>Input verified on all three boots</strong>' if visual else '<b>Visual cycle unverified</b>',
             '<a href="cycle.json">Cycle data</a></div>',
             '<p>Each row shows one disposable guest. Select a capture to inspect it at full resolution. '
             'The observation comes from the running application or its launcher. See the console for service warnings.</p></header>']
    for stage in ('baseline','patched','reset'):
        item=stages[stage]
        path=folder/stage
        summary=json.loads((path/'summary.json').read_text())
        observed=escape(' / '.join(map(str,item.get('observed',[]))) or 'No matching observation')
        if family=='Delphi':
            observed='JDSI PoolThreadCount = '+observed
        digest=escape(item.get('image',item.get('guest',''))[:16])
        lines += [f'<section><div><h2>{stage.title()}</h2><code>{observed}</code>',
                  f'<small>Guest SHA-256 {digest}…</small></div><article>']
        for label, name in zip(('Menu','Radio','Return to menu'), pictures(summary)):
            if not name or not re.fullmatch(r'[a-z0-9_-]+\.png',name) or not (path/name).is_file():
                lines.append(f'<figure>{label} capture unavailable</figure>')
                continue
            src=f'{stage}/{name}'
            lines.append(f'<figure><a href="{src}"><img src="{src}" alt="{stage} {label}"></a>'
                         f'<figcaption>{label} · {name}</figcaption></figure>')
        lines.append('</article><nav>')
        for name,label in [('console.txt','Console'),('summary.json','Checks'),('shims.json','Shims'),
                           ('overlay.json','Patch'),('calls.log','Graphics calls')]:
            if (path/name).is_file():
                lines.append(f'<a href="{stage}/{name}">{label}</a>')
        lines.append('</nav></section>')
    dest=folder/'review.html'
    dest.write_text('\n'.join(lines+['</main></html>']))
    return dest
