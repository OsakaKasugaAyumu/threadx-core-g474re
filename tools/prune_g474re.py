#!/usr/bin/env python3
"""Replay the two C units of an ORIGINAL bundled G474RE build. No installation/flash.
Default audits the checked-in pruning. --write creates a NEW set (never overwrites it).
"""
import argparse
from collections import Counter
from dataclasses import dataclass, field
import hashlib
import json
from pathlib import Path
import re
from tempfile import TemporaryDirectory

from build_profile import CPU, CFLAGS, ROOT, check, run, sha
from count_source_lines import count
from profile_branches import LEX, DIRECTIVE, OPEN

BOARD = ROOT/'boards/nucleo-g474re'
CORE = ROOT/'threadx_core'
DEST = BOARD/'pruned'
REPORT = ROOT/'reports/g474re-prune/manifest.json'
C_UNITS = ('board_threadx.c', 'system_stm32g4xx.c')
DEFINE = ['-DSTM32G474xx', '-DUSER_VECT_TAB_ADDRESS']
HEADERS = ('cmsis/core', 'cmsis/device')
START = 'startup_stm32g474xx.s'
LD = 'STM32G474RETX_FLASH.ld'
# The hardware/GNU choices become unconditional, but a second inclusion must still be safe.
GUARDS = {'__CORE_CM4_H_GENERIC', '__CORE_CM4_H_DEPENDANT', '__CMSIS_COMPILER_H',
          '__CMSIS_GCC_H', '__CMSIS_VERSION_H', 'ARM_MPU_ARMV7_H', '__STM32G474xx_H',
          '__STM32G4xx_H', '__SYSTEM_STM32G4XX_H'}
MARK = re.compile(r'^TXBOARD_PROBE_(open|arm)_(\d+)_(\d+)$')
NOTICE = b'/* Project modification: inactive preprocessor branches removed for STM32G474xx / GNU Cortex-M4F. */\n'

def digest(b): return hashlib.sha256(b).hexdigest()

def raw_stats(b, n):
    physical, code = count(b, Path(n).suffix, cpp_profile=True)
    return dict(physical=physical, effective=code, sha256=digest(b))

@dataclass
class Arm:
    first: int
    last: int
    op: str
    expr: str

@dataclass
class Group:
    arms: list
    end: int = 0
    last: int = 0


def inspect(name, raw, uid):
    # Work on original bytes, including vendor comments that are not UTF-8. Only ASCII
    # C directives are interpreted here. The compiler, NOT a Python evaluator, selects arms.
    lines = raw.splitlines(keepends=True); i = 0; block = False; stack = []; groups = []; out = []
    def marker(kind, n): return f'TXBOARD_PROBE_{kind}_{uid}_{n}\n'.encode('ascii')
    def line(n): return f'#line {n}\n'.encode('ascii')
    while i < len(lines):
        first = i + 1; logical = lines[i].rstrip(b'\r\n'); i += 1
        while re.search(rb'\\[ \t]*$', logical) and i < len(lines):
            logical = re.sub(rb'\\[ \t]*$', b'', logical) + lines[i].rstrip(b'\r\n'); i += 1
        # Latin-1 is a reversible one-byte mapping for the scanner, not an output encoding.
        text = logical.decode('latin1'); j = 0; clean = ''
        while j < len(text):
            if block:
                end = text.find('*/', j)
                if end < 0: break
                j = end + 2; block = False
            m = LEX.search(text, j)
            if not m:
                clean += text[j:]; break
            clean += text[j:m.start()]; token = m[0]; j = m.end()
            if token == '//': break
            if token == '/*': block = True; clean += ' '
            else: clean += token
        d = DIRECTIVE.match(clean); op = d[1] if d else None
        if op in OPEN:
            g = Group([]); stack.append(g); groups.append(g); out += [marker('open', first), line(first)]
        out.extend(lines[first-1:i])
        if d:
            check(not block and stack, f'Unusable marker location {name}:{first}')
            if op == 'endif': g = stack.pop(); g.end, g.last = first, i
            else:
                stack[-1].arms.append(Arm(first, i, op, ' '.join(d[2].split())))
                out.append(marker('arm', first))
            out.append(line(i+1))
    check(not stack and not block, 'Unbalanced source: '+name)
    return lines, groups, b''.join(out)


def select(name, data, groups, uid, votes, originals):
    keep = [True] * (len(data)+1); evidence = []; protected = set()
    def remove(lo, hi): keep[lo:hi+1] = [False]*max(0,hi-lo+1)
    for g in groups:
        o = g.arms[0]; entered = [v['open',uid,o.first] for v in votes]
        hits = [[v['arm',uid,a.first] for v in votes] for a in g.arms]
        live = [i for i,h in enumerate(hits) if sum(h)]
        check(all(sum(h[k] for h in hits) <= c for k,c in enumerate(entered)), 'Marker accounting error')
        if not keep[o.first]:
            check(not any(entered) and not live, 'Unexpected hit in removed outer arm'); mode = 'outer-not-entered'
        else:
            check(sum(entered)>0, f'No evidence for live group {name}:{o.first}')
            if o.op=='ifndef' and o.expr in GUARDS:
                check(live==[0] and len(g.arms)==1, 'Unexpected include guard'); protected.add(o.expr); mode='include-guard'
            elif not live: remove(o.first,g.last); mode='no-arm'
            elif len(live)==1 and sum(entered)==sum(hits[live[0]]): mode='one-arm'
            else: mode='context-sensitive'
            if mode in ('one-arm','context-sensitive'):
                # With differing include contexts, retain the tests; never strip a live alternative.
                for i,a in enumerate(g.arms):
                    if mode=='one-arm': remove(a.first,a.last)
                    if i not in live: remove(a.last+1, (g.arms[i+1].first if i+1<len(g.arms) else g.end)-1)
                if mode=='one-arm': remove(g.end,g.last)
        evidence.append(dict(line=o.first,end=g.last,condition=o.op+' '+o.expr,mode=mode,
                             reached=entered,arms=[dict(line=a.first,selected=h) for a,h in zip(g.arms,hits)]))
    result=b''.join(x for n,x in enumerate(data,1) if keep[n]);
    if result!=originals: result=NOTICE+result
    return result,evidence,protected


def inputs_from_db(db):
    entries = json.loads(db.read_bytes()); normalized = {}
    for n in C_UNITS:
        rec, = (r for r in entries if Path(r['file'])==BOARD/n)
        a=rec['arguments']; gcc=Path(a[0]); pre=a[1:a.index('-c')]; core_inc=['-I',str(CORE)]
        expected=[*CPU,*CFLAGS,*DEFINE,*core_inc,'-I',str(BOARD/HEADERS[0]),'-I',str(BOARD/HEADERS[1])]
        check(pre[:len(expected)]==expected and pre[len(expected):len(expected)+2]==['-MMD','-MF'] and
              len(pre)==len(expected)+4 and pre[-1].startswith('-fmacro-prefix-map='), 'Unrecognized original compiler flags: '+n)
        normalized[n]=(gcc,expected,pre[-1]);
    check(normalized[C_UNITS[0]]==normalized[C_UNITS[1]],'Different GCC profiles for two board C units')
    gcc, flags, mapped=normalized[C_UNITS[0]]
    version=run([gcc,'--version'],ROOT).splitlines()[0]
    check(version.endswith('(GNU Tools for STM32 14.3.rel1.20251027-0700) 14.3.1 20250623') and
          run([gcc,'-dumpmachine'],ROOT).strip()=='arm-none-eabi','Unexpected toolchain')
    return gcc, flags, mapped, version


def main():
    ap=argparse.ArgumentParser(description=__doc__); ap.add_argument('--compile-db',type=Path,required=True,
        help='compile_commands.json from build_g474re.py --original-board');ap.add_argument('--write',action='store_true');args=ap.parse_args()
    gcc, flags, mapped, version=inputs_from_db(args.compile_db)
    lock=json.loads((BOARD/'cmsis-lock.json').read_bytes())['files'];
    for n,v in lock.items(): check(sha(BOARD/n)==v['sha256'], 'Changed original vendor input: '+n)
    names=sorted([n for n in lock if Path(n).suffix in ('.c','.h','.s')]+['board_threadx.c',LD]);check(len(names)==12,'Wrong board scope')
    originals={n:(BOARD/n).read_bytes() for n in names}; outputs={}; records={}; votes=[]; file_guards=set()
    if args.write: check(not DEST.exists() and not REPORT.exists(),'Output already exists; use the default read-only audit.')
    with TemporaryDirectory(prefix='g4-cpp-') as tmp:
        probe=Path(tmp)/'probe'; cut=Path(tmp)/'pruned'; src={}
        def put(root,n,b):
            p=root/n;p.parent.mkdir(parents=True,exist_ok=True);p.write_bytes(b)
        def cpp(root,n,extra=(),file=None):
            inc={str(BOARD/h):str(root/h) for h in HEADERS}
            return run([gcc,*[inc.get(a,a) for a in flags],mapped,*extra,'-E','-P',file or root/n],ROOT)
        def output_lines(txt): return [l.strip() for l in txt.splitlines() if l.strip()]
        for uid,n in enumerate(names):
            if Path(n).suffix in ('.s','.ld'):
                # GAS -x assembler and GNU ld -T consume these bytes directly, without CPP.
                continue
            lines,groups,test=inspect(n,originals[n],uid);src[n]=(lines,groups);put(probe,n,test)
        for n in C_UNITS:
            before=cpp(BOARD,n); marked=cpp(probe,n); stripped=[]; counts=Counter()
            for l in output_lines(marked):
                m=MARK.fullmatch(l)
                if m: counts[m[1],int(m[2]),int(m[3])]+=1
                else: stripped.append(l)
            check(stripped==output_lines(before),'Probe changed GCC output: '+n);votes.append(counts)
        for uid,n in enumerate(names):
            raw=originals[n]; result=raw; decisions=[]
            if n in src:
                result,decisions,guards=select(n,*src[n],uid,votes,raw); file_guards|=guards
            put(cut,n,result);outputs[n]=result
            records[n]=dict(before=raw_stats(raw,n),after=raw_stats(result,n),groups=decisions)
        check(file_guards==GUARDS,'Lost include guard(s): '+str(GUARDS-file_guards))
        parity={}
        for n in C_UNITS:
            # -dD also sees definitions in unused inline functions / unused device macros;
            # the image alone could never prove those were retained. -dM checks final definitions.
            a,b=(output_lines(cpp(r,n,['-dD'])) for r in (BOARD,cut));check(a==b,'Preprocessed source or macro history changed in '+n)
            x,y=(sorted(output_lines(cpp(r,n,['-dM']))) for r in (BOARD,cut));check(x==y,'Final macro table changed in '+n)
            parity[n]=dict(preprocessed_lines=len(a),final_macros=len(x))
        # Guard regression: include the public device header and all live headers a second time.
        includes=['stm32g4xx.h']+[Path(n).name for n in names if n.endswith('.h')]
        test=Path(tmp)/'repeat.c';test.write_text(''.join(f'#include "{h}"\n' for h in includes*2),encoding='ascii')
        x,y=(output_lines(cpp(r,'',file=test)) for r in (BOARD,cut));check(x==y,'Repeat-include output changed')
        for root in (BOARD,cut):
            inc={str(BOARD/h):str(root/h) for h in HEADERS};run([gcc,*[inc.get(a,a) for a in flags],'-fsyntax-only','-Werror',test],ROOT)
        manifest=dict(profile='NUCLEO-G474RE / C11 / GNU / M4F hard-float; board-only',compiler=version,
            flags=CPU+CFLAGS+DEFINE,autoconf_sha256=sha(CORE/'autoconf.h'),contexts=list(C_UNITS),parity=parity,
            repeated_includes_checked=True,files=records)
        report=(json.dumps(manifest,indent=1)+'\n').encode('ascii')
        if args.write:
            for n,b in outputs.items(): put(DEST,n,b)
            REPORT.parent.mkdir(parents=True, exist_ok=True); REPORT.write_bytes(report)
        else:
            check({p.relative_to(DEST).as_posix() for p in DEST.rglob('*') if p.is_file()}==set(names),'Wrong checked-in board file set')
            for n,b in outputs.items():check((DEST/n).read_bytes()==b,'Derived file differs: '+n)
            check(REPORT.read_bytes()==report,'Derived manifest differs')
    print('PASS | 12 board files | GCC preprocessing + macro parity in both C units | repeat includes OK')
    print('Effective lines:',*[sum(r[k]['effective'] for r in records.values()) for k in ('before','after')]); print('Conditional groups:',dict(Counter(g['mode'] for r in records.values() for g in r['groups'])))

if __name__=='__main__':
    try:main()
    except (ValueError,OSError,RuntimeError) as exc:raise SystemExit(str(exc))
