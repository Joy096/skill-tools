#!/usr/bin/env python3
"""Готовит фото, скан или PDF нот к чтению: выравнивает, режет на строки, увеличивает.

    crops.py ноты.jpg [ещё.pdf ...] -o папка      обзор страницы + по два куска на каждую строку
    crops.py ноты.jpg --box x0,y0,x1,y1 -o папка  одно место крупно (координаты - по обзору)

Нужны: cv2, numpy, а для PDF - pdftoppm. Сильно мятый или снятый под углом лист
сначала прогнать через scan.py из scan-to-clean-pdf.
"""
import argparse, glob, os, subprocess, tempfile
import cv2
import numpy as np


def pages(path):
    if not path.lower().endswith('.pdf'):
        img = cv2.imdecode(np.fromfile(path, np.uint8), cv2.IMREAD_COLOR)  # поворот EXIF учитывается
        if img is None:
            raise SystemExit(f'Не открывается: {path}')
        return [img]
    with tempfile.TemporaryDirectory() as d:
        subprocess.run(['pdftoppm', '-r', '300', '-png', path, d + '/p'], check=True)
        return [cv2.imread(f) for f in sorted(glob.glob(d + '/p*.png'))]


def flatten(img):
    """Ровный белый фон без теней."""
    g = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    k = max(31, min(g.shape) // 25 | 1)
    small = cv2.resize(g, None, fx=.25, fy=.25, interpolation=cv2.INTER_AREA)
    bg = cv2.medianBlur(cv2.dilate(small, np.ones((k // 4 | 1,) * 2)), min(255, k // 4 | 1))
    return cv2.divide(g, cv2.resize(bg, g.shape[::-1]), scale=255)


def rotate(g, a):
    h, w = g.shape
    return cv2.warpAffine(g, cv2.getRotationMatrix2D((w / 2, h / 2), a, 1), (w, h),
                          flags=cv2.INTER_CUBIC, borderValue=255)


def deskew(g):
    s = 1000 / max(g.shape)
    small = cv2.resize(g, None, fx=s, fy=s, interpolation=cv2.INTER_AREA) if s < 1 else g
    score = lambda a: float(np.var(np.diff((255 - rotate(small, a)).sum(1, dtype=np.float64))))
    best = max(np.arange(-6, 6.1, .5), key=score)
    best = max(np.arange(best - .5, best + .51, .1), key=score)
    return (rotate(g, best) if abs(best) > .05 else g), float(best)


def staves(g):
    """Строки нот: (верх, низ) пяти линий и расстояние между линиями."""
    # местный порог: бледные строки на мятом фото не теряются
    b = cv2.adaptiveThreshold(g, 255, cv2.ADAPTIVE_THRESH_MEAN_C, cv2.THRESH_BINARY_INV, max(g.shape) // 60 | 1, 8)
    h, w = b.shape
    lines = cv2.morphologyEx(b, cv2.MORPH_OPEN, np.ones((1, max(25, w // 40)), np.uint8))
    # шаг линий: самое частое расстояние между соседними линиями по столбцам
    gaps = []
    for x in range(w // 8, w - w // 8, max(1, w // 60)):
        y = np.flatnonzero(np.diff((lines[:, x] > 0).astype(np.int8)) == 1)
        gaps += np.diff(y).tolist()
    gaps = np.array([q for q in gaps if 5 <= q <= h / 25])
    if len(gaps) < 20:
        return [], 0
    hist = np.convolve(np.bincount(gaps), [1, 1, 1], 'same')
    sp = float(np.median(gaps[abs(gaps - hist.argmax()) <= 2]))
    prof = (lines > 0).mean(1)
    prof = np.convolve(prof, np.ones(int(sp * 1.3) | 1), 'same')  # сколько линий рядом
    on = np.concatenate([[0], (prof > .3 * np.percentile(prof, 97)).astype(int), [0]])
    d = np.diff(on)
    out = []
    for a, z in zip(np.flatnonzero(d == 1), np.flatnonzero(d == -1)):
        a, z = a + sp * .6, z - sp * .6
        if z - a >= 2.8 * sp:
            out.append((int(a), int(z)))
    return out, sp


def save(path, img):
    cv2.imencode('.png', img)[1].tofile(path)
    print(path)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('files', nargs='+')
    ap.add_argument('-o', default='crops')
    ap.add_argument('--box')
    ap.add_argument('--parts', type=int, default=2, help='на сколько частей резать строку')
    a = ap.parse_args()
    os.makedirs(a.o, exist_ok=True)
    n = 0
    for f in a.files:
        for img in pages(f):
            n += 1
            g, ang = deskew(flatten(img))
            h, w = g.shape
            if a.box:
                x0, y0, x1, y1 = map(int, a.box.split(','))
                c = g[max(0, y0):y1, max(0, x0):x1]
                k = max(1., min(6., 1600 / max(c.shape)))
                save(f'{a.o}/{n}-место.png', cv2.resize(c, None, fx=k, fy=k, interpolation=cv2.INTER_CUBIC))
                continue
            st, sp = staves(g)
            print(f'стр. {n}: {w}x{h}, наклон {ang:.1f}, строк {len(st)}, между линиями {sp:.0f} точек'
                  + (' - МЕЛКО, добавочные линии и цифры могут не читаться' if 0 < sp < 9 else ''))
            if not st:
                print('  строки не найдены: смотреть обзор и резать через --box')
            else:
                print('  сверить число строк с обзором: на мятом или бледном листе строка могла потеряться')
            view = cv2.cvtColor(g, cv2.COLOR_GRAY2BGR)
            for i, (y0, y1) in enumerate(st, 1):
                cv2.rectangle(view, (2, y0), (w - 3, y1), (0, 0, 255), 2)
                cv2.putText(view, str(i), (4, y0 - 4), 0, 1.2, (0, 0, 255), 3)
                # с запасом до середины соседнего стана и дальше: басы, аппликатура, надписи
                top = max(0, y0 - 9 * sp if i == 1 else max(y0 - 9 * sp, st[i - 2][1] + sp))
                bot = min(h, y1 + 9 * sp if i == len(st) else min(y1 + 9 * sp, st[i][0] - sp))
                k = min(5., max(1., 28 / sp))
                step = w / a.parts
                for p in range(a.parts):
                    c = g[int(top):int(bot), int(max(0, p * step - w * .04)):int(min(w, (p + 1) * step + w * .04))]
                    save(f'{a.o}/{n}-{i:02d}{"абвгд"[p] if a.parts <= 5 else p}.png',
                         cv2.resize(c, None, fx=k, fy=k, interpolation=cv2.INTER_CUBIC))
            save(f'{a.o}/{n}-обзор.png', view)


if __name__ == '__main__':
    main()
