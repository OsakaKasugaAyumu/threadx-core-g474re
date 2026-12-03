#!/usr/bin/env python3
"""Run a built G474RE ELF in a minimal Renode model. No debugger or USB access."""
import argparse
from pathlib import Path
import re
import shutil
import subprocess
import tempfile

MODEL = Path(__file__).resolve().parents[3] / 'boards/nucleo-g474re/demo-smoke.repl'
WATCH = (['_tx_timer_system_clock'] + [f'thread_{i}_counter' for i in range(8)] +
         ['thread_1_messages_sent', 'thread_2_messages_received'])


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--renode', required=True, type=Path, help='Renode executable (tested: 1.17.1)')
    ap.add_argument('--elf', required=True, type=Path, help='the ELF from build_g474re.py')
    args = ap.parse_args()
    commands = ['mach create', 'machine LoadPlatformDescription $ORIGIN/model.repl',
                'sysbus LoadELF $ORIGIN/firmware.elf']
    for _ in range(3):
        commands.append('emulation RunFor "0.50"')
        commands += [f'sysbus ReadDoubleWord `sysbus GetSymbolAddress "{s}"`' for s in WATCH]
        commands += ['sysbus ReadDoubleWord 0xE000ED28', 'sysbus ReadDoubleWord 0xE000ED2C']
    with tempfile.TemporaryDirectory(prefix='threadx-smoke-') as tmp:
        folder = Path(tmp)
        shutil.copyfile(args.elf, folder/'firmware.elf')
        shutil.copyfile(MODEL, folder/'model.repl')
        script = folder/'check.resc'
        script.write_text('\n'.join(commands + ['quit']) + '\n', encoding='ascii')
        run = subprocess.run([str(args.renode.resolve(strict=True)), '--disable-gui', '--plain', '--console',
                              str(script)], input='', stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                             text=True, encoding='utf-8', errors='replace', timeout=90)
    values = [int(v, 16) for v in re.findall(r'^\s*(0x[0-9a-fA-F]+)\s*$', run.stdout, re.M)]
    width = len(WATCH) + 2
    if run.returncode or len(values) != width * 3:
        raise SystemExit('Could not collect three samples:\n' + run.stdout[-4000:])
    rows = [values[i:i+width] for i in range(0, len(values), width)]
    print('symbol / 0.50 s / 1.00 s / 1.50 s (virtual time)')
    for name, a, b, c in zip(WATCH + ['CFSR', 'HFSR'], *rows):
        print(f'{name}: {a} / {b} / {c}')
        ok = a == b == c == 0 if name in ('CFSR', 'HFSR') else 0 < a < b < c
        if not ok:
            raise SystemExit('FAIL: ' + name)
    print('PASS | Cortex-M4 simulation only; no physical board was accessed.')


if __name__ == '__main__':
    main()
