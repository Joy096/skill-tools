#!/usr/bin/env python3
"""Сборка нот: лист.ly -> PDF и JPG 300 dpi (A4 2480x3508).

python3 notes.py лист.ly -o "папка/Название (оцифровка)"

notes.ily берётся из папки скрипта, свои шрифты из папки fonts рядом с листом.
"""
import argparse, os, re, shutil, subprocess, sys, tempfile
from pathlib import Path

VERSION = '2.25.12'   # на ней проверены notes.ily и готовые листы


def lilypond():
    try:
        import lilypond as lp
    except ImportError:
        print('Ставлю LilyPond', VERSION)
        subprocess.run([sys.executable, '-m', 'pip', 'install', '-q', f'lilypond=={VERSION}'], check=True)
        import importlib
        importlib.invalidate_caches()
        import lilypond as lp
    return str(lp.executable())


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('ly', type=Path)
    ap.add_argument('-o', '--out', type=Path, help='имя без расширения (по умолчанию как у листа)')
    a = ap.parse_args()
    out = a.out or a.ly.with_suffix('')
    base = Path(__file__).with_name('notes.ily')
    serif = re.findall(r'fonts\.serif = "([^"]+)"', base.read_text('utf-8') + a.ly.read_text('utf-8'))[-1]
    if not subprocess.run(['fc-list', serif], capture_output=True, text=True).stdout:
        print(f'НЕТ ШРИФТА {serif}, будет другой: apt-get install fonts-urw-base35 (P052) или fonts-liberation')
    exe = lilypond()
    with tempfile.TemporaryDirectory() as t:   # LilyPond не любит кириллицу в путях
        t = Path(t)
        shutil.copy(a.ly, t / 'sheet.ly')
        shutil.copy(base, t)
        if (a.ly.parent / 'fonts').is_dir():
            shutil.copytree(a.ly.parent / 'fonts', t / 'fonts')
            with open(t / 'notes.ily', 'a') as f:
                f.write('\n#(ly:font-config-add-directory "fonts")\n')
        r = subprocess.run([exe, '-o', 'sheet', 'sheet.ly'], cwd=t, env={**os.environ, 'LC_ALL': 'C.UTF-8'},
                           capture_output=True, text=True, errors='replace')
        if r.returncode or not (t / 'sheet.pdf').exists():
            sys.exit('ОШИБКА, PDF не собран:\n' + r.stderr[-2000:])
        for line in r.stderr.splitlines():
            if re.search('warning', line):
                print(line)
        subprocess.run(['pdftoppm', '-r', '300', '-x', '0', '-y', '0', '-W', '2480', '-H', '3508',
                        '-jpeg', '-jpegopt', 'quality=95', 'sheet.pdf', 'p'], cwd=t, check=True)
        fonts = subprocess.run(['pdffonts', 'sheet.pdf'], cwd=t, capture_output=True, text=True).stdout
        out.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(t / 'sheet.pdf', f'{out}.pdf')
        pages = sorted(t.glob('p-*.jpg'))
        for n, p in enumerate(pages, 1):
            name = out.name
            if len(pages) > 1:
                tail = ' (оцифровка)' if name.endswith(' (оцифровка)') else ''
                name = f'{name.removesuffix(tail)}, стр. {n}{tail}'
            shutil.copy(p, out.with_name(name + '.jpg'))
    names = sorted({l.split()[0].split('+')[-1] for l in fonts.splitlines()[2:]})
    print(f'Готово: {out}.pdf, страниц: {len(pages)}. Шрифты в PDF: {", ".join(names)}')


if __name__ == '__main__':
    main()
