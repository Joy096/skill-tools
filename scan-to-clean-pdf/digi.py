#!/usr/bin/env python3
"""digi.py - помощник оцифровки: печати и подписи со скана, сверка с оригиналом. Пиксели только оригинала.
cut СКАН x0,y0,x1,y1 -o печать.png  вырезка для рисования ПОВЕРХ набранного текста на том же месте. Способ:
  --mode color  цветная ручка или печать: чёрный текст под ней отделяется по цвету (по умолчанию)
  --mode shape [--poly x,y,x,y,...]  чёрная печать: непрозрачный кусок скана по контуру (без poly овал по рамке)
  --mode black --typed СТРАНИЦА  чёрная подпись: штрихи, которых нет в набранной странице без подписи
compare СКАН СТРАНИЦА -o папка [--layer печать.png,x0,y0]  что пропало, что лишнее, сдвиги, слой поверх текста
Координаты в точках ровного скана A4 300 dpi (сначала scan.py). СТРАНИЦА: PDF, JPG или PNG."""
import argparse, os, subprocess, tempfile, cv2, numpy as np
G = lambda a, s: cv2.GaussianBlur(a, (0, 0), s, borderType=cv2.BORDER_REPLICATE)
E = lambda k: cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (k | 1, k | 1))

def load(p, size=None):
    if p.lower().endswith('.pdf'):
        with tempfile.TemporaryDirectory() as d:
            subprocess.run(['pdftoppm', '-r', '300', '-png', '-f', '1', '-singlefile', p, d + '/p'], check=True); return load(d + '/p.png', size)
    a = cv2.imdecode(np.fromfile(p, np.uint8), cv2.IMREAD_UNCHANGED)
    if a.ndim == 2: a = cv2.cvtColor(a, cv2.COLOR_GRAY2BGR)
    if a.shape[2] == 4: k = a[:, :, 3:] / 255.; a = (a[:, :, :3] * k + 255 * (1 - k)).round().astype(np.uint8)
    size = size or ((3508, 2480) if a.shape[1] > a.shape[0] else (2480, 3508))
    return a if (a.shape[1], a.shape[0]) == size else cv2.resize(a, size, interpolation=cv2.INTER_AREA if a.shape[1] > size[0] else cv2.INTER_CUBIC)

def save(p, a): cv2.imencode(os.path.splitext(p)[1], a)[1].tofile(p)

def white(a):
    """Бумага становится белой: делим на местный фон."""
    a = a.astype(np.float32); s = cv2.resize(a, None, fx=.25, fy=.25, interpolation=cv2.INTER_AREA)
    bg = G(cv2.morphologyEx(cv2.medianBlur(np.clip(s, 0, 255).astype(np.uint8), 5), cv2.MORPH_CLOSE, E(31)).astype(np.float32), 8)
    return np.clip(a / np.maximum(cv2.resize(bg, (a.shape[1], a.shape[0]), interpolation=cv2.INTER_CUBIC), 40), 0, 1)

def register(mov, ref):
    """Сдвиг и наклон mov относительно ref (аффинно), результат в координатах ref."""
    k = .4; f = lambda a: cv2.resize(cv2.cvtColor(a, cv2.COLOR_BGR2GRAY), None, fx=k, fy=k, interpolation=cv2.INTER_AREA); a, b = f(ref), f(mov)
    cv2.setRNGSeed(1); sf = cv2.SIFT_create(6000); (ka, da), (kb, db) = sf.detectAndCompute(a, None), sf.detectAndCompute(b, None); C = []; M0 = np.eye(2, 3)
    if da is not None and db is not None and min(len(ka), len(kb)) > 10:
        g = [m for m, *n in cv2.BFMatcher().knnMatch(da, db, k=2) if n and m.distance < .8 * n[0].distance]
        if len(g) > 10:
            A, _ = cv2.estimateAffine2D(np.float32([ka[m.queryIdx].pt for m in g]), np.float32([kb[m.trainIdx].pt for m in g]), method=cv2.RANSAC, ransacReprojThreshold=3)
            if A is not None and .6 < np.linalg.det(A[:, :2]) < 1.6: C.append(A)
    C.append(M0); h = lambda v: G(255 - v.astype(np.float32), 1.5); best = (-1, M0); a, b = h(a), h(b)
    for A in C:
        try: cc, A = cv2.findTransformECC(a, b, np.float32(A), cv2.MOTION_AFFINE, (3, 100, 1e-6), None, 3)
        except cv2.error: continue
        if cc > best[0]: best = (cc, A)
        if cc > .7: break
    cc, M = best; M = np.array(M, float); M[:, 2] = (M[:, 2] + .5 * (M[:, :2].sum(1) - 1)) / k - .5 * (M[:, :2].sum(1) - 1)
    return cv2.warpAffine(mov, np.float32(M), (ref.shape[1], ref.shape[0]), flags=cv2.INTER_CUBIC | cv2.WARP_INVERSE_MAP, borderValue=(255,) * 3), cc

def clean(mask, amin):
    n, l, s, _ = cv2.connectedComponentsWithStats(mask.astype(np.uint8), connectivity=8); k = s[:, 4] >= amin; k[0] = False; return k[l]

def shift(tg, g):
    b = cv2.copyMakeBorder(tg, 12, 12, 12, 12, cv2.BORDER_CONSTANT, value=255); _, v, _, p = cv2.minMaxLoc(cv2.matchTemplate(G(b, 1), G(g, 1), cv2.TM_CCOEFF_NORMED)); dx, dy = 12 - p[0], 12 - p[1]
    print(f'сдвиг набранного текста относительно скана {dx},{dy} точек (совпадение {v:.2f})' + ('; БОЛЬШЕ 3 ТОЧЕК: сначала поправить набор' if max(abs(dx), abs(dy)) > 3 else '')); return dx, dy

def bridge(core, gap):
    """Штрих, прерванный буквами: соединяем ближайшие концы кусков, чтобы это место тоже взять со скана."""
    n, l, s, _ = cv2.connectedComponentsWithStats(core.astype(np.uint8), connectivity=8); C = {}; out = core.astype(np.uint8)
    for i in range(1, n):
        c = np.vstack([q[:, 0] for q in cv2.findContours((l == i).astype(np.uint8), cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)[0]]).astype(np.float32); C[i] = c
    th = 2 * np.median(cv2.distanceTransform(core.astype(np.uint8), cv2.DIST_L2, 5)[core]) if core.any() else 4
    for i in C:
        for j in C:
            if j <= i or (s[i, 0] - gap > s[j, 0] + s[j, 2]) or (s[j, 0] - gap > s[i, 0] + s[i, 2]) or (s[i, 1] - gap > s[j, 1] + s[j, 3]) or (s[j, 1] - gap > s[i, 1] + s[i, 3]): continue
            d = np.linalg.norm(C[i][:, None] - C[j][None], axis=2); p, q = np.unravel_index(d.argmin(), d.shape)
            if d[p, q] < gap: cv2.line(out, *(tuple(int(v) for v in u) for u in (C[i][p], C[j][q])), 1, max(3, int(round(2 * th))))
    return out > 0

def cut(a):
    S = load(a.scan); x0, y0, x1, y1 = a.box; pad = 60; H, W = S.shape[:2]
    X0, Y0, X1, Y1 = max(0, x0 - pad), max(0, y0 - pad), min(W, x1 + pad), min(H, y1 + pad); w = white(S[Y0:Y1, X0:X1]); sl = np.s_[y0 - Y0:y1 - Y0, x0 - X0:x1 - X0]
    if a.mode == 'color':
        D = -np.log(np.clip(w, .02, 1)); Ds = np.dstack([G(D[:, :, i], .7) for i in range(3)]); chroma = Ds.max(2) - Ds.min(2); hot = chroma > max(.12, np.percentile(chroma, 99.5) * .45)
        if hot.sum() < 200: raise SystemExit('цветных чернил не видно: для чёрной печати --mode shape, для чёрной подписи --mode black')
        c = np.median(Ds[hot] / Ds[hot].max(1, keepdims=True), 0)                                    # цвет штриха как он есть
        d = c - c.mean(); kd = lambda q: np.maximum(((q - q.mean(2, keepdims=True)) @ d) / (d @ d), 0); k = kd(Ds); full = np.percentile(k[hot], 60)
        k2 = kd(np.dstack([G(D[:, :, i], 2.2) for i in range(3)])); den = Ds.max(2); lo = Ds.min(2); tb = lo - k * c.min()                # tb: чёрная часть плотности
        # чёрный текст: тёмное ядро без цвета и его края; в нём верим только явному цвету, а вне его берём всё, даже бледное
        seed = clean((lo > a.black) & (tb > .75 * a.black) & (chroma < .45 * den), 6); weak = (lo > .4) & (chroma < .38 * den) | seed
        _, l = cv2.connectedComponents(weak.astype(np.uint8), connectivity=8); ids = np.unique(l[seed]); core = np.isin(l, ids[ids > 0])
        if a.typed:
            tg = cv2.cvtColor(load(a.typed)[Y0:Y1, X0:X1], cv2.COLOR_BGR2GRAY); g = cv2.cvtColor((w * 255).astype(np.uint8), cv2.COLOR_BGR2GRAY); dx, dy = shift(tg, g)
            core |= cv2.warpAffine((tg < 150).astype(np.uint8), np.float32([[1, 0, dx], [0, 1, dy]]), (g.shape[1], g.shape[0])) > 0
        text = cv2.dilate(core.astype(np.uint8), E(9 if a.typed else 5)) > 0; hull = np.zeros(hot.shape, np.uint8)
        big = cv2.dilate(clean(hot, 30).astype(np.uint8), E(41)); [cv2.fillConvexPoly(hull, cv2.convexHull(q), 1) for q in cv2.findContours(big, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)[0]]; near = cv2.erode(hull, E(25)) > 0
        full2 = max(np.percentile(k2[hot & ~text], 50) if (hot & ~text).any() else full, 1e-3); inside = text & (k2 > .42 * full2) & (k > .3 * full)
        al = np.where(text, np.clip((k / full - .2) / .45, 0, 1) * inside, np.clip((den - .07) / (.55 * np.percentile(den[hot], 50)), 0, 1) * near)
        al[~clean(al > .12, 14)] = 0; under = inside & (tb > .3)
        col = np.where((under | (text & inside))[..., None], np.exp(-np.minimum(k, 1.2 * full)[..., None] * c), w)
        need = 1 - col.min(2); al = np.where(al > 0, np.maximum(al, need * (al > .25)), 0); rgb = np.clip((col - (1 - al[..., None])) / np.maximum(al[..., None], .05), 0, 1)
        print(f'цвет чернил BGR {(np.exp(-full * c) * 255).round().astype(int).tolist()}, под чёрным текстом {100 * under.sum() / max((al > .5).sum(), 1):.0f}% штрихов')
    elif a.mode == 'shape':
        m = np.zeros(w.shape[:2], np.uint8)
        if a.poly: cv2.fillPoly(m, [np.int32(a.poly).reshape(-1, 2) - [X0, Y0]], 255, cv2.LINE_AA)
        else: cv2.ellipse(m, (((x0 + x1) / 2 - X0, (y0 + y1) / 2 - Y0), (x1 - x0, y1 - y0), 0), 255, -1, cv2.LINE_AA)
        al = m / 255.; rgb = w
    else:
        T = load(a.typed); t = T[Y0:Y1, X0:X1]; g = cv2.cvtColor((w * 255).astype(np.uint8), cv2.COLOR_BGR2GRAY); tg = cv2.cvtColor(t, cv2.COLOR_BGR2GRAY)
        dx, dy = shift(tg, g)
        tm = cv2.warpAffine((tg < 170).astype(np.uint8), np.float32([[1, 0, dx], [0, 1, dy]]), (g.shape[1], g.shape[0])); ink = g < 185
        core = clean(ink & (cv2.dilate(tm, E(7)) == 0), 40); core = bridge(core, a.gap); near = cv2.dilate(core.astype(np.uint8), E(2 * a.grow + 5)) > 0; st = clean((core | (ink & near)), 60)
        m = cv2.morphologyEx(cv2.dilate(st.astype(np.uint8), E(2 * a.grow + 1)), cv2.MORPH_CLOSE, E(5)); al = np.clip(G(m.astype(np.float32), .8), 0, 1); rgb = w
    out = np.dstack([rgb * 255, al * 255])[sl]; save(a.out, np.clip(out, 0, 255).round().astype(np.uint8)); e = al[sl] > .5; b = [int(e[:3].sum()), int(e[-3:].sum()), int(e[:, :3].sum()), int(e[:, -3:].sum())]
    if a.mode != 'shape' and max(b) > 6: print('ШТРИХ УПИРАЕТСЯ В КРАЙ РАМКИ (верх, низ, лево, право):', b, 'расширить рамку')
    print(f'{a.out}: рисовать поверх текста в точке {x0},{y0}, размер {x1 - x0}x{y1 - y0} (в PDF x*0.24 pt)')

def boxes(mask, gap, amin, ref):
    n, l, s, _ = cv2.connectedComponentsWithStats(cv2.dilate(mask.astype(np.uint8), E(gap))); r = []
    for i in range(1, n):
        x, y, w, h, _ = s[i]; k = int((mask[y:y+h, x:x+w] & (l[y:y+h, x:x+w] == i)).sum())
        if k >= amin: r.append((k, x, y, x + w, y + h))
    return sorted(r, reverse=True)

def compare(a):
    os.makedirs(a.out, exist_ok=True); P = load(a.page); S = load(a.scan, (P.shape[1], P.shape[0])); S = S if np.percentile(S.min(2), 60) > 247 else (white(S) * 255).astype(np.uint8); S, cc = register(S, P); gs, gp = (cv2.cvtColor(v, cv2.COLOR_BGR2GRAY) for v in (S, P))
    ov = np.dstack([gs, np.maximum(gs, gp) // 2 + np.minimum(gs, gp) // 2, gp]); save(a.out + '/наложение.png', ov)
    print(f'совмещение {cc:.3f}' + (' ПЛОХОЕ, сверка ненадёжна' if cc < .7 else '')); D = []; H, W = gp.shape; bs, bp = G(gs, 1.5), G(gp, 1.5)
    for y in range(40, H - 140, 100):
        for x in range(40, W - 240, 200):
            t = bp[y:y+100, x:x+200]
            if t.std() < 18: continue
            _, v, _, p = cv2.minMaxLoc(cv2.matchTemplate(bs[max(0, y-30):y+130, max(0, x-30):x+230], t, cv2.TM_CCOEFF_NORMED))
            D.append((x, y, p[0] - min(x, 30), p[1] - min(y, 30), v))
    D = np.array(D).reshape(-1, 5); q = D[D[:, 4] > .6]
    if len(q): r = np.hypot(q[:, 2], q[:, 3]); print(f'сдвиг блоков: типично {np.median(r):.0f}, худший {r.max():.0f} точек' + ''.join(f'; {int(x)},{int(y)}: {int(u):+d},{int(v):+d}' for x, y, u, v, _ in q[r > 4][:8]))
    # ближайшие чернила ищем с учётом местного сдвига
    si, pi = gs < 150, gp < 150; tol = a.tol; miss = si & (cv2.dilate((gp < 200).astype(np.uint8), E(2 * tol + 1)) == 0); ext = pi & (cv2.dilate((gs < 200).astype(np.uint8), E(2 * tol + 1)) == 0)
    n = 0
    for name, m in (('есть на скане, нет в наборе', miss), ('есть в наборе, нет на скане', ext)):
        B = boxes(m, 25, 25, P); print(f'{name}: {len(B)} мест'); n += 1
        for i, (k, x0, y0, x1, y1) in enumerate(B[:a.n]):
            c = 60; u = np.s_[max(0, y0-c):y1+c, max(0, x0-c):x1+c]; z = np.hstack([S[u], np.zeros((S[u].shape[0], 6, 3), np.uint8), P[u]]); f = min(3, 1600 / z.shape[1], 1200 / z.shape[0])
            save(f'{a.out}/{"нет" if n == 1 else "лишнее"}-{i + 1}.png', cv2.resize(z, None, fx=f, fy=f, interpolation=cv2.INTER_CUBIC)); print(f'  {i + 1}: {x0},{y0},{x1},{y1} ({k} точек)')
    # точки над i, умляуты, знаки препинания: ищем каждый мелкий знак на его месте с учётом сдвига строки
    for name, A, B, sg in (('мелкие знаки (точки, умляуты, запятые) пропали', gs, gp, -1), ('мелкие знаки лишние', gp, gs, 1)):
        c, _, st, _ = cv2.connectedComponentsWithStats((A < 140).astype(np.uint8), connectivity=8); L = []; Q = S if sg < 0 else P; tint = cv2.blur(((Q.min(2) < 225) & (A > 150)).astype(np.float32), (31, 31)); sk = 0
        for x, y, w, h, k in st[1:]:
            if not (12 <= k <= 160 and w < 22 and h < 22): continue
            if tint[y + h // 2, x + w // 2] > .3: sk += 1; continue      # край или фон цветной плашки
            dx = dy = 0
            if len(q): z = q[(np.hypot((q[:, 0] + 100 - x) / 2, q[:, 1] + 50 - y)).argmin()]; dx, dy = int(sg * z[2]), int(sg * z[3])
            if not any((B[max(0, y+v-2):y+v+h+2, max(0, x+u-2):x+u+w+2] < 175).sum() > .4 * k for u, v in ((dx, dy), (0, 0))): L.append((x, y))
        print(f'{name}: {len(L)}' + (f' (ещё {sk} на цветных плашках не проверены)' if sk else '') + (' в точках ' + ' '.join(f'{x},{y}' for x, y in L[:20]) if L else ''))
        if L:
            t = [cv2.resize(np.hstack([cv2.copyMakeBorder(V, 60, 60, 60, 60, cv2.BORDER_CONSTANT, value=(255,) * 3)[y:y+130, x:x+150] for V in (S, P)]), None, fx=2, fy=2) for x, y in L[:20]]
            while len(t) % 4: t.append(np.full_like(t[0], 255))
            save(f'{a.out}/{"знаки-нет" if sg < 0 else "знаки-лишние"}.png', np.vstack([np.hstack(t[i:i+4]) for i in range(0, len(t), 4)]))
    for L in a.layer:
        f, x, y = L.rsplit(',', 2); x, y = int(x), int(y); l = cv2.imdecode(np.fromfile(f, np.uint8), -1); u = P[y:y+l.shape[0], x:x+l.shape[1]]; m = l[:u.shape[0], :u.shape[1], 3] > 235
        bad = (np.abs(G(u.astype(np.float32), 1) - G(np.where(m[..., None], l[:u.shape[0], :u.shape[1], :3], u).astype(np.float32), 1)).max(2) > 60) & m
        print(f'слой {os.path.basename(f)}: перекрыт или не на месте {100 * bad.sum() / max(m.sum(), 1):.1f}% штрихов' + (' ОШИБКА, текст поверх печати или подписи' if bad.sum() > .01 * m.sum() else ', лежит поверх текста'))

def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter); q = p.add_subparsers(dest='cmd', required=True); nums = lambda s: [int(float(v)) for v in s.split(',')]
    c = q.add_parser('cut'); c.add_argument('scan'); c.add_argument('box', type=nums); c.add_argument('-o', '--out', required=True); c.add_argument('--mode', choices=['color', 'shape', 'black'], default='color'); c.add_argument('--poly', type=nums); c.add_argument('--typed'); c.add_argument('--black', type=float, default=.95); c.add_argument('--grow', type=int, default=4); c.add_argument('--gap', type=int, default=70)
    c = q.add_parser('compare'); c.add_argument('scan'); c.add_argument('page'); c.add_argument('-o', '--out', required=True); c.add_argument('--layer', action='append', default=[]); c.add_argument('--tol', type=int, default=6); c.add_argument('-n', type=int, default=12)
    a = p.parse_args(); (cut if a.cmd == 'cut' else compare)(a)
if __name__ == '__main__': main()
