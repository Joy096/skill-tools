#!/usr/bin/env python3
"""retext.py: замена текста на сканах и в PDF с сохранением макета.

  retext.py blocks книга.pdf -p 8,11 -o work --lang ita   найти тексты и аккорды, сделать черновик задания
  retext.py apply  work/zadanie.json -o "книга (укр).pdf"  стереть оригинал, вписать перевод, проверить

Инструкция: retext.md. Нужны cv2, numpy, Pillow, pdftoppm, tesseract.
"""
import argparse, csv, io, json, os, re, subprocess, sys, tempfile
from concurrent.futures import ThreadPoolExecutor
import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont

DARK = 150                       # темнее этого = краска
FONTS = {
    'comic': ('Comic Relief', 'Comic Neue', 'Balsamiq Sans', 'DejaVu Sans'),
    'serif': ('Liberation Serif', 'Tinos', 'FreeSerif', 'DejaVu Serif'),
    'sans': ('Liberation Sans', 'Arimo', 'DejaVu Sans'),
    'heavy': ('Inter Black', 'Rubik Black', 'Liberation Sans', 'DejaVu Sans'),
}


def die(msg):
    sys.exit('ОШИБКА: ' + msg)


# ---------- страницы ----------
def page_count(src):
    if not src.lower().endswith('.pdf'):
        return 1
    out = subprocess.run(['pdfinfo', src], capture_output=True, text=True).stdout
    m = re.search(r'Pages:\s+(\d+)', out)
    return int(m.group(1)) if m else die('не прочитать PDF: ' + src)


def load_page(src, n, dpi):
    if src.lower().endswith('.pdf'):
        with tempfile.TemporaryDirectory() as d:
            subprocess.run(['pdftoppm', '-r', str(dpi), '-f', str(n), '-l', str(n), '-png', src, d + '/p'], check=True)
            im = cv2.imread(os.path.join(d, os.listdir(d)[0]))
    else:
        im = cv2.imdecode(np.fromfile(src, np.uint8), cv2.IMREAD_COLOR)
    if im is None:
        die(f'не открыть {src}, страница {n}')
    return im


def parse_pages(s, total):
    if not s:
        return list(range(1, total + 1))
    r = []
    for part in s.split(','):
        a, _, b = part.partition('-')
        r += range(int(a), int(b or a) + 1)
    if any(p < 1 or p > total for p in r):
        die(f'в файле {total} стр., запрошено {s}')
    return r


# ---------- шрифты ----------
_fc = {}


def font_path(name, bold=False, italic=False):
    if os.path.exists(name):
        return name
    key = (name, bold, italic)
    if key not in _fc:
        style = {(0, 0): 'Regular', (1, 0): 'Bold', (0, 1): 'Italic', (1, 1): 'Bold Italic'}[(int(bold), int(italic))]
        for fam in FONTS.get(name, (name,)):
            real, _, extra = fam.partition(' Black')
            pat = f'{real}:style={"Black" if fam.endswith("Black") else style}:lang=uk'
            got = subprocess.run(['fc-match', '-f', '%{family}|%{file}', pat], capture_output=True, text=True).stdout
            f, _, path = got.partition('|')
            if real.lower() in f.lower():
                _fc[key] = path
                break
        else:
            die(f'нет шрифта с украинскими буквами для «{name}»; поставить или указать путь к .ttf')
    return _fc[key]


def get_font(it, size):
    return ImageFont.truetype(font_path(it.get('font', 'sans'), it.get('bold', False), it.get('italic', False)), size)


# ---------- стирание ----------
def comps(ink, cen=False):
    _, lab, st, c = cv2.connectedComponentsWithStats(ink.astype(np.uint8), connectivity=8)
    return (lab, st, c) if cen else (lab, st)


def inside_mask(ink, box, dpi):
    """Буквы: краска, центр которой в рамке, а выход за рамку мал. Контуры и рисунки выходят дальше и остаются."""
    H, W = ink.shape
    x0, y0, x1, y1 = box
    m = max(3, round(dpi * .04))
    X0, Y0, X1, Y1 = max(x0 - m, 0), max(y0 - m, 0), min(x1 + m, W), min(y1 + m, H)
    lab, st, cen = comps(ink[Y0:Y1, X0:X1], True)
    h, w = lab.shape
    ok = ((st[:, 0] > 0) | (X0 == 0)) & ((st[:, 1] > 0) | (Y0 == 0)) & \
         ((st[:, 0] + st[:, 2] < w) | (X1 == W)) & ((st[:, 1] + st[:, 3] < h) | (Y1 == H))
    ok &= (cen[:, 0] + X0 >= x0) & (cen[:, 0] + X0 <= x1) & (cen[:, 1] + Y0 >= y0) & (cen[:, 1] + Y0 <= y1)
    ok[0] = False
    out = np.zeros_like(ink, bool)
    out[Y0:Y1, X0:X1] = ok[lab]
    return out


def bubble_region(ink, box):
    """Внутренность облачка или ленты, в которой стоит рамка. None, если контур разорван."""
    H, W = ink.shape
    x0, y0, x1, y1 = box
    bw, bh = x1 - x0, y1 - y0
    px, py = int(bw * 1.2) + 60, int(bh * 1.5) + 60
    X0, Y0, X1, Y1 = max(x0 - px, 0), max(y0 - py, 0), min(x1 + px, W), min(y1 + py, H)
    sub = ink[Y0:Y1, X0:X1]
    _, lab, st, _ = cv2.connectedComponentsWithStats((~sub).astype(np.uint8), connectivity=4)
    core = lab[y0 - Y0:y1 - Y0, x0 - X0:x1 - X0]
    cnt = np.bincount(core.ravel(), minlength=len(st)); cnt[0] = 0
    big = int(cnt.argmax())
    if not cnt[big]:
        return None
    reg = (lab == big).astype(np.uint8)
    # вытекло через разрыв контура?
    x, y, w, h = st[big][:4]
    edge = (x == 0 and X0 > 0) + (y == 0 and Y0 > 0) + (x + w == reg.shape[1] and X1 < W) + (y + h == reg.shape[0] and Y1 < H)
    if edge:
        # закрыть щели контура и попробовать ещё раз
        return None
    cs, _ = cv2.findContours(reg, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)
    reg[:] = 0
    cv2.drawContours(reg, cs, -1, 1, -1)
    # буквы, слипшиеся с контуром, оставляют в области зазубрины: закрыть их в пределах рамки
    k = max(9, min(bh // 3, 61)) | 1
    pad = cv2.copyMakeBorder(reg, k, k, k, k, cv2.BORDER_REPLICATE)
    clo = cv2.morphologyEx(pad, cv2.MORPH_CLOSE, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (k, k)))[k:-k, k:-k]
    fr = np.zeros_like(reg); fr[y0 - Y0:y1 - Y0, x0 - X0:x1 - X0] = 1
    reg = np.where(fr > 0, clo, reg)
    out = np.zeros_like(ink, bool)
    out[Y0:Y1, X0:X1] = reg > 0
    return out


def erase(im, mask, tone, limit, ink, inverse):
    """Залить маску фоном. На растре (мелкие точки) берёт узор рядом, на чистой бумаге её цвет."""
    ys, xs = np.nonzero(mask)
    if not len(ys):
        return
    m = 14
    Y0, Y1, X0, X1 = max(ys.min() - m, 0), ys.max() + m + 1, max(xs.min() - m, 0), xs.max() + m + 1
    a = im[Y0:Y1, X0:X1]
    k = np.ones((3, 3), np.uint8)
    mk = cv2.dilate(mask[Y0:Y1, X0:X1].astype(np.uint8), k, iterations=2) > 0
    mk &= ~ink[Y0:Y1, X0:X1] | mask[Y0:Y1, X0:X1]        # чужие линии не трогать
    if tone:
        todo, src = mk.copy(), a.copy()
        h, w = mk.shape
        steps = sorted(((dx, dy) for dx in range(-90, 91, 9) for dy in range(-90, 91, 9) if dx or dy), key=lambda s: abs(s[0]) + abs(s[1]))
        good = ~mk & limit[Y0:Y1, X0:X1]
        for dx, dy in steps:
            if not todo.any():
                return
            yy, xx = np.nonzero(todo)
            sy, sx = yy + dy, xx + dx
            ok = (sy >= 0) & (sy < h) & (sx >= 0) & (sx < w)
            yy, xx, sy, sx = yy[ok], xx[ok], sy[ok], sx[ok]
            ok = good[sy, sx]
            a[yy[ok], xx[ok]] = src[sy[ok], sx[ok]]
            todo[yy[ok], xx[ok]] = False
        mk = todo
    g = cv2.cvtColor(a, cv2.COLOR_BGR2GRAY)
    near = (cv2.dilate(mk.astype(np.uint8), k, iterations=8) > 0) & ~mk & ((g < DARK) if inverse else (g > DARK))
    a[mk] = np.median(a[near], axis=0) if near.any() else (0, 0, 0) if inverse else (255, 255, 255)


# ---------- набор ----------
SYM = None


def runs(t, font):
    """Знаки, которых нет в шрифте (например, повтор такта \U0001d10e), берутся из музыкального шрифта."""
    global SYM
    if font.getname()[0] == 'Comic Relief':       # в этом шрифте у кириллической «о» лишний просвет справа
        t = t.replace('о', 'o')
    out = []
    for q in re.split('([\U0001d100-\U0001d1ff\u266d-\u266f])', t):
        if not q: continue
        if re.match('[\U0001d100-\U0001d1ff\u266d-\u266f]', q):
            if SYM is None:
                SYM = subprocess.run(['fc-match', '-f', '%{file}', ':charset=1d10e'], capture_output=True, text=True).stdout
            out.append((q, ImageFont.truetype(SYM, int(font.size * 1.5))))
        else:
            out.append((q, font))
    return out


def length(t, font):
    return sum(f.getlength(q) for q, f in runs(t, font))


def wrap(words, font, widths):
    """Жадная раскладка по строкам переменной ширины. None, если не помещается."""
    lines, i = [], 0
    for w in widths:
        cur = ''
        while i < len(words):
            if words[i] == '\n':
                i += 1
                break
            t = (cur + ' ' + words[i]).strip()
            if length(t, font) > w:
                break
            cur = t; i += 1
        lines.append(cur)
    return lines if i >= len(words) else None


def tokens(text):
    out = []
    for k, part in enumerate(text.split('\n')):
        out += (['\n'] if k else []) + part.split()
    # короткие слова не отрывать от следующего
    res = []
    for w in out:
        if res and res[-1] != '\n' and w != '\n' and re.fullmatch(r'[(«]?\w{1,2}|№', res[-1].split('\u00a0')[-1]) and not res[-1][-1].isdigit():
            res[-1] += '\u00a0' + w
        elif res and res[-1] != '\n' and re.fullmatch(r'[—–-]', w):
            res[-1] += '\u00a0' + w
        else:
            res.append(w)
    return res


def fit_shape(it, reg, dpi):
    """Уложить текст в область произвольной формы: строки по ширине облачка на своей высоте, всё по центру."""
    ys, xs = np.nonzero(reg)
    y0, y1, x0, x1 = ys.min(), ys.max() + 1, xs.min(), xs.max() + 1
    r = reg[y0:y1, x0:x1].astype(np.uint8)
    h, w = r.shape
    k = max(3, int(min(h, w) * 0.45)) | 1         # убрать хвостик облачка
    p = cv2.copyMakeBorder(r, k, k, k, k, cv2.BORDER_CONSTANT, value=0)
    H, W = reg.shape
    if y0 == 0: p[:k] = p[k]                      # облачко срезано краем страницы
    if y1 == H: p[-k:] = p[-k - 1]
    if x0 == 0: p[:, :k] = p[:, k:k + 1]
    if x1 == W: p[:, -k:] = p[:, -k - 1:-k]
    body = cv2.morphologyEx(p, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (k, k)))[k:-k, k:-k]
    rows = np.nonzero(body.any(1))[0]; cols = np.nonzero(body.any(0))[0]
    if not len(rows):
        return None
    top, bot = rows[0], rows[-1] + 1
    cx = (cols[0] + cols[-1] + 1) / 2 + it.get('dx', 0)
    cy = (top + bot) / 2 + it.get('dy', 0)
    pad = it.get('pad', round(dpi * 0.055))
    half = np.zeros(h)
    for y in range(top, bot):
        c = np.nonzero(body[y])[0]
        half[y] = max(0, min(cx - c[0], c[-1] + 1 - cx) - pad) if len(c) else 0
    toks = tokens(it['text'])
    smax = it.get('size', round(dpi * 0.15)); smin = it.get('min', 1)
    for s in range(int(smax), max(int(smin), 8) - 1, -1):
        f = get_font(it, s)
        lh = s * it.get('lh', 1.12)
        for n in range(1, 40):
            tot = n * lh
            if tot > (bot - top) - pad:
                break
            t = cy - tot / 2
            wd = []
            for i in range(n):
                a, b = int(t + i * lh + s * .1), int(t + (i + 1) * lh - s * .1)
                a, b = max(a, 0), min(b, h)
                wd.append(2 * half[a:b].min() if b > a else 0)
            ls = wrap(toks, f, wd)
            if ls and all(ls):
                # ровнее: сузить, пока число строк то же
                best = ls
                for q in (.97, .94, .91, .88, .85, .8, .75, .7):
                    l2 = wrap(toks, f, [v * q for v in wd])
                    if not l2 or not all(l2):
                        break
                    best = l2
                return s, lh, [(x0 + cx, y0 + t + (i + .5) * lh, q) for i, q in enumerate(best)]
    return None


def fit_box(it, box, dpi):
    x0, y0, x1, y1 = box
    w = it.get('width', x1 - x0)
    toks = tokens(it['text'])
    n_max = it.get('lines')
    for s in range(int(it.get('size', round((y1 - y0) * 1.0))), 7, -1):
        f = get_font(it, s)
        lh = s * it.get('lh', 1.15)
        n = n_max or max(1, int((y1 - y0 + s * .45) // lh))
        ls = wrap(toks, f, [w] * n)
        if ls:
            while ls and not ls[-1]: ls.pop()
            al = it.get('align', 'left')
            x = {'left': x0, 'center': (x0 + x1) / 2, 'right': x1}[al] + it.get('dx', 0)
            t = (y0 + y1) / 2 - len(ls) * lh / 2 + it.get('dy', 0)
            return s, lh, [(x, t + (i + .5) * lh, q) for i, q in enumerate(ls)]
    return None


def draw(im, it, layout, anchor):
    s, lh, lines = layout
    K = 4                                         # крупнее и уменьшить: ровные промежутки между буквами
    f = get_font(it, s * K)
    asc = -f.getbbox('Н', anchor='ls')[1]
    H, W = im.shape[:2]
    wmax = max(length(t, f) for _, _, t in lines) / K
    X = min(x for x, _, _ in lines) - (0 if anchor[0] == 'l' else wmax if anchor[0] == 'r' else wmax / 2)
    m = 2 * s + (wmax if it.get('angle') else 0)
    ox, oy = int(X - m), int(lines[0][1] - m)
    w, h = int(wmax + 2 * m) + int(max(x for x, _, _ in lines) - min(x for x, _, _ in lines)), int(lines[-1][1] - lines[0][1] + 2 * m)
    ly = Image.new('L', (w * K, h * K), 0)
    d = ImageDraw.Draw(ly)
    for x, yc, t in lines:
        t = t.replace('\u00a0', ' ')
        n = length(t, f)
        xx = (x - ox) * K - {'l': 0, 'm': n / 2, 'r': n}[anchor[0]]
        for q, g in runs(t, f):
            d.text((xx, (yc - oy) * K + asc / 2), q, font=g, fill=255, anchor='ls')
            xx += g.getlength(q)
    if it.get('angle'):
        ly = ly.rotate(it['angle'], Image.BICUBIC, center=((lines[0][0] - ox) * K, (lines[0][1] - oy) * K))
    ly = np.asarray(ly.resize((w, h), Image.BOX))
    a0, b0, a1, b1 = max(ox, 0), max(oy, 0), min(ox + w, W), min(oy + h, H)
    ly = ly[b0 - oy:b1 - oy, a0 - ox:a1 - ox]
    ys, xs = np.nonzero(ly)
    if not len(ys):
        return None
    b = (a0 + xs.min(), b0 + ys.min(), a0 + xs.max() + 1, b0 + ys.max() + 1)
    a = ly[ys.min():ys.max() + 1, xs.min():xs.max() + 1, None].astype(np.float32) / 255
    col = np.array(it.get('color', [255, 255, 255] if it.get('inverse') else [0, 0, 0])[::-1], np.float32)
    v = im[b[1]:b[3], b[0]:b[2]]
    v[:] = (v * (1 - a) + col * a + .5).astype(np.uint8)
    return b


# ---------- аккорды ----------
ROOT = {'DO': 'C', 'RE': 'D', 'MI': 'E', 'FA': 'F', 'SOL': 'G', 'LA': 'A', 'SI': 'B'}
CH = re.compile(r'^(DO|RE|MI|FA|SOL|LA|SI)([#b♯♭]?)(m?)((?:maj|dim|sus|\d|[+\-]|/(?=\d))*)\.?(?:/(do|re|mi|fa|sol|la|si)([#b]?))?$')


def chord(t):
    """LAm -> Am, SIb -> Bb, LA/mi -> A/E. None, если это не аккорд."""
    t = re.sub(r'^(do|re|mi|fa|sol|la|si)(?=[m#b♯♭\d/]|$)', lambda q: q[0].upper(), t.strip(), flags=re.I) if t[:1].isupper() else t.strip()
    m = CH.match(t.replace(' ', '').replace('S0L', 'SOL').replace('D0', 'DO').replace('Ml', 'MI').replace('M1', 'MI').replace('S1', 'SI').replace('Sl', 'SI'))
    if not m:
        return None
    r = ROOT[m[1]] + m[2] + m[3] + m[4]
    return r + ('/' + ROOT[m[5].upper()] + m[6] if m[5] else '')


def tess(img, lang, psm, *cfg):
    ok, b = cv2.imencode('.png', img)
    r = subprocess.run(['tesseract', '-', '-', '-l', lang, '--psm', str(psm), *cfg, 'tsv'], input=b.tobytes(), capture_output=True, env={**os.environ, 'OMP_THREAD_LIMIT': '1'})
    if r.returncode:
        die('tesseract: ' + r.stderr.decode()[-200:])
    return list(csv.DictReader(io.StringIO(r.stdout.decode()), delimiter='\t', quoting=csv.QUOTE_NONE))


def find_chords(gray, dpi, skip):
    """Все короткие «слова» на странице собираются в один лист и читаются разом."""
    ink = gray < DARK
    lab, st = comps(ink)
    lo, hi = dpi * .045, dpi * .13
    keep = (st[:, 3] > lo * .55) & (st[:, 3] < hi) & (st[:, 2] < hi * 3) & (st[:, 4] > 12)
    keep[0] = False
    m = keep[lab].astype(np.uint8)
    gap = int(dpi * .05)
    j = cv2.dilate(m, np.ones((1, gap), np.uint8))
    _, st2 = comps(j > 0)
    cand = []
    for x, y, w, h, _ in st2[1:]:
        if lo < h < hi and h * 1.1 < w < h * 6 and not any(a <= x + w / 2 <= c and b <= y + h / 2 <= d for a, b, c, d in skip):
            cand.append((int(x), int(y), int(x + w), int(y + h)))
    if not cand:
        return []
    R, S = 110, 56
    def read(sheet_c):
        W = max(int((c[2] - c[0] + 16) * S / (c[3] - c[1])) for c in sheet_c) + 80
        sh = np.full((R * len(sheet_c), W), 255, np.uint8)
        for i, c in enumerate(sheet_c):
            a = gray[max(c[1] - 2, 0):c[3] + 2, max(c[0] - 2, 0):c[2] + 2]
            a = cv2.resize(a, None, fx=S / a.shape[0], fy=S / a.shape[0], interpolation=cv2.INTER_CUBIC)
            sh[i * R + 27:i * R + 27 + a.shape[0], 40:40 + a.shape[1]] = a[:, :W - 40]
        got = {}
        for r in tess(sh, 'eng', 6, '-c', 'tessedit_char_whitelist=DOREMIFASLdoremifasl#bmju0123456789+-/.', '-c', 'load_system_dawg=0', '-c', 'load_freq_dawg=0'):
            if r['level'] == '5' and r['text'].strip():
                got.setdefault((int(r['top']) + int(r['height']) // 2) // R, []).append(r['text'])
        return [''.join(got.get(i, [])) for i in range(len(sheet_c))]
    parts = [cand[i:i + 40] for i in range(0, len(cand), 40)]
    with ThreadPoolExecutor(2) as ex:
        txt = [t for p in ex.map(read, parts) for t in p]
    out = []
    for c, t in zip(cand, txt):
        t = re.sub(r'(?<=^LA|^MI|^RE|^DO|^SI|^FA)M', 'm', t) if len(t) > 2 else t
        n = chord(t)
        if n:
            ys, xs = np.nonzero(ink[c[1]:c[3], c[0]:c[2]])
            out.append(dict(type='chord', box=[c[0] + int(xs.min()), c[1], c[0] + int(xs.max()) + 1, c[3]], src=t, text=n))
    if out:                                       # выбросы по высоте и толщине = не подписи
        hm = np.median([o['box'][3] - o['box'][1] for o in out])
        out = [o for o in out if abs(o['box'][3] - o['box'][1] - hm) < hm * .35]
    return out


# ---------- команда blocks ----------
def cmd_blocks(a):
    os.makedirs(a.out, exist_ok=True)
    pages = []
    for n in parse_pages(a.pages, page_count(a.src)):
        im = load_page(a.src, n, a.dpi)
        g = cv2.cvtColor(im, cv2.COLOR_BGR2GRAY)
        ink = g < DARK
        g = cv2.medianBlur(g, 3) if a.dpi >= 250 else g
        ln = {}
        for r in tess(g, a.lang, 11):
            t = (r.get('text') or '').strip()
            if r['level'] == '5' and float(r['conf']) > 35 and re.search(r'\w', t):
                ln.setdefault((r['block_num'], r['par_num'], r['line_num']), []).append((int(r['left']), int(r['top']), int(r['left']) + int(r['width']), int(r['top']) + int(r['height']), t))
        L = []
        for ws in ln.values():
            t = ' '.join(w[4] for w in ws)
            b = [min(w[0] for w in ws), min(w[1] for w in ws), max(w[2] for w in ws), max(w[3] for w in ws)]
            if len(re.findall(r'[^\W\d_]', t)) >= 3 and any(chord(w[4]) is None and re.search(r'[^\W\d_]', w[4]) for w in ws) and b[3] - b[1] < a.dpi * .5:
                L.append([b, t])
        L.sort(key=lambda q: q[0][1])
        B = []                                    # склеить строки в абзацы
        for b, t in L:
            h = b[3] - b[1]
            for q in B:
                c = q['box']; ph = q['h']
                ov = min(b[2], c[2]) - max(b[0], c[0])
                if -h * .3 < b[1] - c[3] < h * .8 and ov > .5 * min(b[2] - b[0], c[2] - c[0]) and .55 < h / ph < 1.8:
                    q['box'] = [min(b[0], c[0]), min(b[1], c[1]), max(b[2], c[2]), max(b[3], c[3])]
                    q['src'] += ' ' + t; q['h'] = h; q['n'] += 1
                    break
            else:
                B.append(dict(box=b, src=t, h=h, n=1))
        items = []
        for q in B:
            m = round(a.dpi * .02)
            b = [max(q['box'][0] - m, 0), max(q['box'][1] - m, 0), min(q['box'][2] + m, im.shape[1]), min(q['box'][3] + m, im.shape[0])]
            inv = ink[b[1]:b[3], b[0]:b[2]].mean() > .5
            bub = not inv and bubble_region(ink, b) is not None
            it = dict(type='bubble' if bub else 'text', box=b, src=q['src'], text='')
            it['font'] = 'comic' if bub else 'serif'
            it['size'] = round((q['box'][3] - q['box'][1]) / (q['n'] - .15) / 1.22) if q['n'] > 1 else round(q['h'] * 1.05)
            if inv: it.update(inverse=True, font='heavy', align='center')
            items.append(it)
        if a.chords:
            items += find_chords(cv2.cvtColor(im, cv2.COLOR_BGR2GRAY), a.dpi, [i['box'] for i in items])
        ov = im.copy()
        for i, it in enumerate(items):
            x0, y0, x1, y1 = it['box']
            c = {'bubble': (0, 140, 0), 'text': (200, 60, 0), 'chord': (0, 0, 220)}[it['type']]
            cv2.rectangle(ov, (x0, y0), (x1, y1), c, 3)
            cv2.putText(ov, it['text'] if it['type'] == 'chord' else str(i), (x1 + 4, y0 + 24), cv2.FONT_HERSHEY_SIMPLEX, 1.0, c, 3)
        cv2.imwrite(f'{a.out}/{n:03d}-блоки.jpg', ov, [cv2.IMWRITE_JPEG_QUALITY, 80])
        pages.append(dict(page=n, items=items))
        k = sum(i['type'] == 'chord' for i in items)
        print(f'стр. {n}: текстов {len(items) - k}, аккордов {k}')
    p = f'{a.out}/zadanie.json'
    if os.path.exists(p) and not a.force:
        p = f'{a.out}/zadanie-new.json'
    with open(p, 'w') as f:
        f.write(json_text(dict(src=os.path.abspath(a.src), dpi=a.dpi, pages=pages)))
    print('черновик:', p, '| рамки: NNN-блоки.jpg')


def json_text(z):
    """Один блок = одна строка: удобно читать и править."""
    s = '{"src": %s, "dpi": %d, "styles": %s, "pages": [\n' % (json.dumps(z['src'], ensure_ascii=False), z['dpi'], json.dumps(z.get('styles', {}), ensure_ascii=False))
    s += ',\n'.join(' {"page": %d, "items": [\n%s\n ]}' % (p['page'], ',\n'.join('  ' + json.dumps(i, ensure_ascii=False) for i in p['items'])) for p in z['pages'])
    return s + '\n]}\n'


# ---------- команда apply ----------
def do_page(z, pg, out, lang):
    dpi = z['dpi']; n = pg['page']; warn = []
    im = load_page(z['src'], n, dpi)
    orig = im.copy()
    H, W = im.shape[:2]
    g0 = cv2.cvtColor(im, cv2.COLOR_BGR2GRAY)
    allowed = np.zeros((H, W), bool)
    jobs = []
    for i, it in enumerate(pg['items']):
        it = {**z.get('styles', {}).get(it.get('style') or it['type'], {}), **it}
        tag = f'стр. {n}, блок {i} «{(it.get("text") or it.get("src") or "")[:28]}»'
        if it['type'] not in ('bubble', 'text', 'chord', 'erase'):
            die(f'{tag}: неизвестный type')
        if it['type'] != 'erase' and not it.get('text', '').strip():
            warn.append(f'{tag}: нет перевода, оставлен оригинал')
            continue
        x0, y0, x1, y1 = [int(v) for v in it['box']]
        x0, y0, x1, y1 = max(x0, 0), max(y0, 0), min(x1, W), min(y1, H)
        if x1 <= x0 or y1 <= y0:
            die(f'{tag}: пустая рамка')
        box = (x0, y0, x1, y1)
        ink = (g0 > 255 - 105) if it.get('inverse') else (g0 < DARK)
        reg = None
        fr = np.zeros((H, W), bool); fr[y0:y1, x0:x1] = True
        if it['type'] == 'bubble':
            reg = bubble_region(ink, box)
            if reg is None:
                warn.append(f'{tag}: контур облачка разорван, текст уложен по рамке')
        mask = inside_mask(ink, box, dpi)
        limit = fr
        if reg is not None:
            k = np.ones((3, 3), np.uint8)
            safe = cv2.erode(cv2.copyMakeBorder(reg.astype(np.uint8), 4, 4, 4, 4, cv2.BORDER_REPLICATE), k, iterations=2)[4:-4, 4:-4] > 0
            mask |= ink & safe & fr
            limit = reg | fr
        if it.get('force'):
            f2 = fr
            if isinstance(it['force'], list):
                a, b, c, d = it['force']
                f2 = np.zeros((H, W), bool); f2[b:d, a:c] = True
            mask |= ink & f2
        sm = dpi / 300 * 14
        lab, st = comps(mask)
        speck = np.flatnonzero(st[:, 4] < sm)
        tone = it.get('tone')
        if tone is None:
            tone = len(speck) > 60 * (y1 - y0) * (x1 - x0) / dpi ** 2 * 2
        if tone:
            mask &= ~np.isin(lab, speck)
        jobs.append((it, tag, box, reg, mask, limit, tone, ink))
    for it, tag, box, reg, mask, limit, tone, ink in jobs:       # сначала стереть всё, потом набирать
        if not mask.any():
            warn.append(f'{tag}: в рамке нечего стирать, проверить координаты')
        erase(im, mask, tone, limit, ink, it.get('inverse'))
        allowed |= cv2.dilate(mask.astype(np.uint8), np.ones((5, 5), np.uint8)) > 0
    drawn = np.zeros((H, W), bool)
    clean = im.copy()
    ink1 = cv2.cvtColor(clean, cv2.COLOR_BGR2GRAY) < DARK
    for it, tag, box, reg, mask, limit, tone, ink in jobs:
        if it['type'] == 'erase':
            continue
        x0, y0, x1, y1 = box
        if it['type'] == 'chord':
            it = {'font': 'serif', 'bold': True, **it}
            f = get_font(it, 200)
            cap = -f.getbbox('H', anchor='ls')[1] / 200
            s = it.get('size') or max(10, round((y1 - y0) / cap))
            lay = (s, s, [(x0, (y0 + y1) / 2, it['text'])]); anc = 'ls'
        elif reg is not None:
            lay = fit_shape(it, reg, dpi); anc = 'ms'
            if lay is None:
                lay = fit_box({'align': 'center', **it}, box, dpi); anc = {'left': 'ls', 'center': 'ms', 'right': 'rs'}[it.get('align', 'center')]
                warn.append(f'{tag}: форма облачка не подошла, текст уложен по рамке')
        else:
            if it['type'] == 'bubble': it.setdefault('align', 'center')
            lay = fit_box(it, box, dpi); anc = {'left': 'ls', 'center': 'ms', 'right': 'rs'}[it.get('align', 'left')]
        if lay is None:
            warn.append(f'{tag}: НЕ ПОМЕСТИЛСЯ'); continue
        want = it.get('size')
        if want and lay[0] < want * .75:
            warn.append(f'{tag}: шрифт уменьшен с {want} до {lay[0]}')
        layer = np.full_like(im, 255)
        b = draw(layer, {**it, 'inverse': False, 'color': [0, 0, 0]}, lay, anc)
        if b:
            t = np.zeros((H, W), bool); t[b[1]:b[3], b[0]:b[2]] = layer[b[1]:b[3], b[0]:b[2], 0] < 128
            if min(b[0], b[1]) <= 2 or b[2] >= W - 2 or b[3] >= H - 2:
                warn.append(f'{tag}: текст у самого края страницы')
            ref = ~ink1 if it.get('inverse') else ink1
            lab, st = comps(ref[b[1]:b[3], b[0]:b[2]])
            hit = t[b[1]:b[3], b[0]:b[2]] & (st[:, 4] >= dpi / 300 * 40)[lab] & (lab > 0)
            if hit.sum() > dpi / 300 * 12:
                warn.append(f'{tag}: НАЕЗЖАЕТ на рисунок или линию')
            allowed |= layer[..., 0] < 255
            drawn[b[1]:b[3], b[0]:b[2]] = True
        draw(im, it, lay, anc)
    bad = (np.abs(im.astype(np.int16) - orig).max(2) > 0) & ~allowed
    if bad.any():
        warn.append(f'стр. {n}: изменено {int(bad.sum())} точек вне текста')
    # что осталось на исходном языке
    if lang:
        left = []
        for r in tess(cv2.cvtColor(im, cv2.COLOR_BGR2GRAY), lang, 11):
            t = (r.get('text') or '').strip()
            if r['level'] == '5' and float(r['conf']) > 60 and re.search(r'[^\W\d_]{3,}', t):
                x, y, w, h = (int(r[k]) for k in ('left', 'top', 'width', 'height'))
                if drawn[y:y + h, x:x + w].mean() < .2:
                    left.append(t)
        if left:
            warn.append(f'стр. {n}: осталось от оригинала: ' + ', '.join(left))
    pair = np.hstack([orig, np.full((H, 20, 3), 128, np.uint8), im])
    pair = cv2.resize(pair, None, fx=.6, fy=.6, interpolation=cv2.INTER_AREA)
    cv2.imwrite(f'{out}/{n:03d}-было-стало.jpg', pair, [cv2.IMWRITE_JPEG_QUALITY, 85])
    return im, warn


def cmd_apply(a):
    z = json.load(open(a.task))
    total = page_count(z['src'])
    spec = {p['page']: p for p in z['pages']}
    want = parse_pages(a.pages, total) if a.pages else (range(1, total + 1) if a.all else sorted(spec))
    d = a.work or os.path.dirname(os.path.abspath(a.task))
    os.makedirs(d, exist_ok=True)

    def one(n):
        if n not in spec:
            return n, load_page(z['src'], n, z['dpi']), [f'стр. {n}: нет в задании, вставлена без перевода']
        return (n, *do_page(z, spec[n], d, a.lang))
    ims = []
    with ThreadPoolExecutor(2) as ex:
        for n, im, w in ex.map(one, want):
            gray = np.ptp(im.astype(np.int16), axis=2).max() < 12
            ims.append(Image.fromarray(im[..., 0] if gray else im[..., ::-1]))
            if a.bw:
                ims[-1] = ims[-1].convert('L').point(lambda v: 255 * (v > 140)).convert('1')
            if a.png:
                ims[-1].save(f'{d}/{n:03d}.png', dpi=(z['dpi'],) * 2)
            print(f'стр. {n}: ' + ('готово' if not w else 'проверить'))
            for t in w: print('   -', t)
    ims[0].save(a.out, 'PDF', resolution=z['dpi'], save_all=True, append_images=ims[1:], **({} if a.bw else {'quality': 88}))
    print('PDF:', a.out, f'({os.path.getsize(a.out) / 1e6:.1f} МБ) | сравнение: {d}/NNN-было-стало.jpg')


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    s = p.add_subparsers(dest='cmd', required=True)
    b = s.add_parser('blocks'); b.add_argument('src'); b.add_argument('-p', '--pages'); b.add_argument('-o', '--out', default='work')
    b.add_argument('--lang', default='ita'); b.add_argument('--dpi', type=int, default=300)
    b.add_argument('--chords', action='store_true', help='искать подписи аккордов LAm, MI7 и переводить в буквы')
    b.add_argument('--force', action='store_true', help='перезаписать zadanie.json')
    q = s.add_parser('apply'); q.add_argument('task'); q.add_argument('-o', '--out', required=True); q.add_argument('-p', '--pages')
    q.add_argument('--all', action='store_true', help='включить в PDF и страницы без задания')
    q.add_argument('--lang', default='ita', help='исходный язык для поиска остатков, пусто = не искать')
    q.add_argument('--bw', action='store_true', help='чёрно-белый PDF, в разы меньше; для чёрно-белых сканов')
    q.add_argument('--work'); q.add_argument('--png', action='store_true')
    a = p.parse_args()
    {'blocks': cmd_blocks, 'apply': cmd_apply}[a.cmd](a)


if __name__ == '__main__':
    main()
