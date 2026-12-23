#!/usr/bin/env python3
"""scan.py - фото документа -> ровный чистый скан. Только пиксели оригинала.
python3 scan.py фото1.jpg [фото2.jpg ...] -o "имя (скан)" [--corners x,y,x,y,x,y,x,y] [--flat]
  [--size a4|a5|ШxВ мм] [--rotate 90] [--keep x0,y0,x1,y1] [--erase x0,y0,x1,y1] [--gray] [--work папка]
corners: углы листа на фото, от левого верхнего по часовой. flat: вход уже скан (чистка).
keep: светлая серая плашка, которую нельзя принять за тень. erase: дефект на пустом месте (обе в точках готовой страницы)."""
import argparse, os, sys, cv2, numpy as np
from PIL import Image, ImageOps
from scipy.interpolate import RectBivariateSpline
G = lambda a, s: cv2.GaussianBlur(a, (0, 0), s, borderType=cv2.BORDER_REPLICATE)
E = lambda k: cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (k | 1, k | 1))
DPI = 300 / 25.4

def order(q):
    q = np.float32(q); s = q.sum(1); d = q[:, 0] - q[:, 1]
    return np.float32([q[s.argmin()], q[d.argmax()], q[s.argmax()], q[d.argmin()]])

def corners(img):
    """Лист отделяется от стола (grabCut), стороны уточняются прямыми по его контуру."""
    cv2.setRNGSeed(1); k = 700 / max(img.shape[:2]); a = cv2.resize(img, None, fx=k, fy=k, interpolation=cv2.INTER_AREA); h, w = a.shape[:2]
    L = cv2.morphologyEx(a, cv2.MORPH_CLOSE, E(15)); best = None
    for t in ('grab', 'otsu'):
        if t == 'grab':
            m = np.full((h, w), cv2.GC_PR_FGD, np.uint8); b = max(3, int(.012 * w))
            m[:b] = m[-b:] = cv2.GC_BGD; m[:, :b] = m[:, -b:] = cv2.GC_BGD
            m[int(.3*h):int(.7*h), int(.3*w):int(.7*w)] = cv2.GC_FGD
            try: cv2.grabCut(L, m, None, np.zeros((1, 65)), np.zeros((1, 65)), 6, cv2.GC_INIT_WITH_MASK)
            except cv2.error: continue
            m = np.isin(m, (1, 3)).astype(np.uint8)
        else: m = cv2.threshold(L.min(2), 0, 1, cv2.THRESH_BINARY + cv2.THRESH_OTSU)[1]
        m = cv2.morphologyEx(m, cv2.MORPH_OPEN, E(15)); n, l, s, _ = cv2.connectedComponentsWithStats(m)
        if n < 2: continue
        m = (l == 1 + s[1:, 4].argmax()).astype(np.uint8); c = max(cv2.findContours(m, 0, 1)[0], key=cv2.contourArea)
        hull = cv2.convexHull(c); P = cv2.arcLength(hull, True); q = None
        for e in np.arange(.01, .12, .004):
            p = cv2.approxPolyDP(hull, e * P, True)
            if len(p) == 4: q = order(p[:, 0]); break
        if q is None: q = order(cv2.boxPoints(cv2.minAreaRect(hull)))
        A = cv2.contourArea(q); iou = 2 * m.sum() / (A + m.sum()) if A else 9
        sc = -abs(1 - A / max(m.sum(), 1)) - (A < .2 * h * w) * 5
        if best is None or sc > best[0] + .03: best = (sc, q, c[:, 0].astype(np.float32))
    if best is None: return None, 0
    sc, q, c = best; Ls = []
    for i in range(4):
        a0, b0 = q[i], q[(i + 1) % 4]; d = b0 - a0; ln = np.linalg.norm(d); d /= ln; r = c - a0
        t = r @ d; e = r[:, 0] * d[1] - r[:, 1] * d[0]; o = (t > .08 * ln) & (t < .92 * ln) & (abs(e) < .03 * ln)
        if o.sum() > 20: vx, vy, x, y = cv2.fitLine(c[o], cv2.DIST_HUBER, 0, .01, .01).ravel(); Ls.append((vy, -vx, vy * x - vx * y))
        else: Ls.append((d[1], -d[0], d[1] * a0[0] - d[0] * a0[1]))
    Q = [np.linalg.solve([Ls[i - 1][:2], Ls[i][:2]], [Ls[i - 1][2], Ls[i][2]]) for i in range(4)]
    return np.float32(Q) / k, sc

def light(o, keep=()):
    """Освещение бумаги (тень, желтизна) без текста, цветных плашек и заливок с резким краем."""
    H, W = o.shape[:2]; s = 4; a = cv2.resize(o, (W // s, H // s), interpolation=cv2.INTER_AREA).astype(np.float32) + 1
    h, w = a.shape[:2]; g = a.mean(2); q = cv2.medianBlur(np.clip(g, 0, 255).astype(np.uint8), 3)
    clo = np.maximum(G(cv2.morphologyEx(q, cv2.MORPH_CLOSE, E(15)).astype(np.float32), 1), 2)
    ink = cv2.dilate((g < .9 * clo).astype(np.uint8), np.ones((3, 3)))
    ch = np.dstack([a[:, :, 0] / g, a[:, :, 2] / g]); ch = np.dstack([G(ch[:, :, i], 3) for i in (0, 1)])
    f = np.dstack([np.log(clo), np.log(ch)]); f = np.dstack([G(f[:, :, i], 1.) for i in range(3)])
    edge = np.maximum(np.hypot(*(cv2.Sobel(f[:, :, 0], 5, *d) / 8 for d in ((1, 0), (0, 1)))) / .035, np.hypot(*(np.abs(cv2.Sobel(f[:, :, 1:], 5, *d)).max(2) / 8 for d in ((1, 0), (0, 1)))) / .02) > 1; lc = f[:, :, 0]
    n, l, st, _ = cv2.connectedComponentsWithStats((~edge).astype(np.uint8), connectivity=4); fill = np.zeros((h, w), np.uint8)
    main = 1 + st[1:, 4].argmax()
    for i in range(1, n):
        if i == main or st[i, 4] < 150: continue
        m = (l == i).astype(np.uint8); ring = (cv2.dilate(m, E(13)) > 0) & (l == main)
        if ring.sum() > 20 and (np.median(lc[m > 0]) < np.median(lc[ring]) - .05 or np.abs(np.median(f[m > 0], 0) - np.median(f[ring], 0))[1:].max() > .05): fill |= cv2.dilate(m, E(9))
    # оттенок бумаги меняется плавно (тень теплее света), поэтому эталон местный
    pm = ((ink == 0) & (fill == 0)).astype(np.float32); u = pm
    for _ in range(3): d = G(u, 40) + 1e-4; ref = np.dstack([G(ch[:, :, i] * u, 40) for i in (0, 1)]) / d[..., None]; col = np.abs(ch / np.maximum(ref, .05) - 1).max(2); u = pm * (col < .06)
    pm = (pm > 0) & (col < .08)
    for x0, y0, x1, y1 in keep: pm[y0 // s:y1 // s + 1, x0 // s:x1 // s + 1] = 0
    b = max(2, w // 200); pm[:b] = pm[-b:] = 0; pm[:, :b] = pm[:, -b:] = 0
    m = pm.astype(np.float32); bg = None
    for sg in (90, 35, 12, 4):
        d = G(m, sg); v = np.dstack([G(a[:, :, i] * m, sg) for i in range(3)]) / np.maximum(d, 1e-6)[..., None]
        if bg is None: bg = v; continue
        t = np.clip(d / .35, 0, 1)[..., None]; t = t * t * (3 - 2 * t); bg = bg * (1 - t) + v * t
    return cv2.resize(bg, (W, H), interpolation=cv2.INTER_CUBIC), cv2.resize(((col > .12) | (fill > 0)).astype(np.uint8), (W, H), interpolation=0)

def features(r):
    """r: яркость 0..1 после снятия тени. Базовые линии строк, линейки бланка, левые края, наклон вертикальных штрихов."""
    H, W = r.shape; g = G(r, 1.2); b = (g < .68).astype(np.uint8); m = int(.012 * W); b[:m] = b[-m:] = 0; b[:, :m] = b[:, -m:] = 0
    rows = []; rules = []; vr = []
    for hor in (1, 0):
        k = np.ones((1, 61) if hor else (61, 1), np.uint8); op = cv2.morphologyEx(cv2.dilate(b, np.ones((3, 1) if hor else (1, 3))), cv2.MORPH_OPEN, k)
        n, l, s, _ = cv2.connectedComponentsWithStats(op)
        for i in range(1, n):
            x, y, w, h, _ = s[i]; ln, th = (w, h) if hor else (h, w)
            if ln < 160 or th > .06 * ln + 12: continue
            c = l[y:y+h, x:x+w] == i; c = c if hor else c.T; j = np.arange(4, ln - 4, 12)
            v = (c * np.arange(th)[:, None]).sum(0) / np.maximum(c.sum(0), 1)
            if np.median(c.sum(0)) > 14: continue
            P = np.c_[x + j, y + v[j]] if hor else np.c_[x + v[j], y + j]; (rules if hor else vr).append(P.astype(float))
        b = b & ~cv2.dilate(op, np.ones((3, 3), np.uint8))
    n, l, s, _ = cv2.connectedComponentsWithStats(b)
    hh = s[1:, 3][(s[1:, 4] > 40) & (s[1:, 3] > 12) & (s[1:, 3] < 200)]
    if len(hh) < 20: return rows, rules, vr, [], []
    ok = [i for i in range(1, n) if s[i, 4] > 50 and 12 < s[i, 3] < 260 and s[i, 2] < 5 * s[i, 3] + 40]
    wide = np.zeros_like(b)
    for i in ok:
        x, y, w, h, _ = s[i]; wide[y + h // 3:y + h - h // 4 + 1, max(0, x - 2):x + w + int(1.1 * h) + 4] = 1
    n2, l2, _, _ = cv2.connectedComponentsWithStats(wide); grp = {}
    for i in ok: grp.setdefault(l2[s[i, 1] + s[i, 3] // 2, s[i, 0] + s[i, 2] // 2], []).append(i)
    left = []
    for k, mm in grp.items():
        if len(mm) < 5: continue
        S = s[mm]; h0 = np.median(S[:, 3])
        if (S[:, 3].max() > 4 * h0): continue
        X = S[:, 0] + S[:, 2] / 2; B = np.empty(len(mm))
        for q, (x, y, w, h, _) in enumerate(S):
            y0 = max(0, y + h - 8); sub = g[y0:y + h + 5, x:x + w].min(1); j = np.where(sub < .68)[0].max()
            B[q] = y0 + (j + (.68 - sub[j]) / max(sub[j + 1] - sub[j], 1e-3) if j + 1 < len(sub) else j)
        o = np.argsort(X); X, B = X[o], B[o]
        md = np.array([np.median(B[max(0, i - 6):i + 7]) for i in range(len(B))]); f = abs(B - md) < max(3, .09 * h0)
        if f.sum() < 5: continue
        a = S[S[:, 0].argmin()]; rows.append(np.c_[X, B][f]); left.append((a[0], a[1] + a[3] / 2, a[3]))
    # наклон штрихов по тайлам
    gx = cv2.Sobel(g, 5, 1, 0) / 8; gy = cv2.Sobel(g, 5, 0, 1) / 8; w = np.hypot(gx, gy); T = []; t = 170
    th = np.where(abs(gx) > 1e-4, gy / np.where(abs(gx) > 1e-4, gx, 1), 9.)
    for y in range(0, H - t, t):
        for x in range(0, W - t, t):
            u = w[y:y+t, x:x+t] > .06; v = th[y:y+t, x:x+t][u]; v = v[abs(v) < .35]
            if len(v) < 500: continue
            c = 0.
            for z in (.2, .12, .07): c = np.median(v[abs(v - c) < z]) if (abs(v - c) < z).sum() > 200 else c
            T.append((x + t / 2, y + t / 2, -c))
    return rows, rules, vr, left, T

def degs(d): return [(i, j) for i in range(d + 1) for j in range(d + 1 - i)]
def basis(p, d, W, H, der=None):
    x = p[:, 0] / W * 2 - 1; y = p[:, 1] / H * 2 - 1; V = np.polynomial.legendre
    def leg(t, n, dv): c = np.eye(d + 1)[n]; return V.legval(t, V.legder(c)) if dv else V.legval(t, c)
    return np.stack([leg(x, i, 0) * leg(y, j, der == 'y') * (2 / H if der == 'y' else 1) for i, j in degs(d)], 1)

def solve(cons, d, W, H, lam):
    """cons: (точки, вес, ключ или None, производная, цель, масштаб робастности). Ищем смещение d(p); у строки одно неизвестное постоянное."""
    nb = len(degs(d)); keys = {}
    for c in cons:
        if c[2] is not None: keys.setdefault(c[2], len(keys))
    A = []; b = []; w = []; rb = []
    for P, we, k, der, t, s in cons:
        a = np.zeros((len(P), nb + len(keys)), np.float32); a[:, :nb] = basis(P, d, W, H, der)
        if k is not None: a[:, nb + keys[k]] = -1
        A.append(a); b.append(np.broadcast_to(t, len(P))); w.append(np.full(len(P), we)); rb.append(np.full(len(P), s))
    A = np.vstack(A).astype(float); b = np.concatenate(b).astype(float); w = np.concatenate(w); rb = np.concatenate(rb)
    dg = np.array([i + j for i, j in degs(d)]); R = np.r_[lam * np.maximum(dg, .5) ** 1.6, np.full(len(keys), 1e-4)]
    rw = np.ones(len(b))
    for _ in range(15):
        q = rw * w * w; N = (A * q[:, None]).T @ A + np.diag(R ** 2); s = np.linalg.solve(N, (A * q[:, None]).T @ b)
        e = A @ s - b; rw = 1 / (1 + (e / rb) ** 2) ** 2
    return s[:nb]

def flatten(img, q, W, H, log, curved=True):
    M = cv2.getPerspectiveTransform(np.float32([[0, 0], [W, 0], [W, H], [0, H]]), np.float32(q)); st = 16
    gx = np.arange(0, W + st, st, float); gy = np.arange(0, H + st, st, float); X, Y = np.meshgrid(gx, gy); DX = np.zeros_like(X); DY = np.zeros_like(X)
    ratio = np.linalg.norm(q[1] - q[0]) / W; src = G(img, .45 * ratio) if ratio > 1.3 else img
    def render(full):
        s = [RectBivariateSpline(gy, gx, v, kx=3, ky=3)(np.arange(H), np.arange(W)) for v in (X + DX, Y + DY)]
        z = M[2, 0] * s[0] + M[2, 1] * s[1] + M[2, 2]; mx = (M[0, 0] * s[0] + M[0, 1] * s[1] + M[0, 2]) / z; my = (M[1, 0] * s[0] + M[1, 1] * s[1] + M[1, 2]) / z
        return cv2.remap(src, mx.astype(np.float32), my.astype(np.float32), cv2.INTER_LANCZOS4 if full else cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
    for it in range(4 if curved else 0):
        o = render(0); bg, _ = light(o); f = features(np.clip(o.astype(np.float32).mean(2) / bg.mean(2), 0, 1.1)); wave(f, log, f'проход {it}')
        if it == 3: break
        rows, rules, vr, left, T = f; d = 5 if it == 0 else 8; lam = (.05, .02, .012)[it] * 10
        V = [(P, 1 / np.sqrt(len(P) / 20 + 1), ('r', i), None, -P[:, 1] + np.median(P[:, 1]), 2.) for i, P in enumerate(rows + rules)]
        U = [(P, 1 / np.sqrt(len(P) / 20 + 1), ('v', i), None, -P[:, 0] + np.median(P[:, 0]), 2.) for i, P in enumerate(vr)]
        if T:
            T = np.array(T); med = np.median(T[:, 2])
            if abs(med) < .05: U.append((T[:, :2], 200., None, 'y', -T[:, 2], .012))
        if left:                       # общий левый край у 4 и более строк
            Lf = np.array(left, float); a = Lf[Lf[:, 0].argsort()]; i = 0; tol = 14 if it == 0 else 7
            while i < len(a):
                j = i + 1
                while j < len(a) and a[j, 0] - a[j - 1, 0] < tol / 2 and a[j, 0] - a[i, 0] < 2.5 * tol: j += 1
                if j - i >= 4: U.append((a[i:j, :2], .8, ('l', i), None, -a[i:j, 0] + np.median(a[i:j, 0]), 3.))
                i = j
        g = np.c_[X.ravel()[::7], Y.ravel()[::7]]; z = (g, .004, None, None, 0., 50.)   # слабая привязка к углам листа
        B = basis(np.c_[X.ravel(), Y.ravel()], d, W, H); P = np.c_[X.ravel(), Y.ravel()]
        for C, A in ((V, 1), (U, 0)):
            if not C: continue
            c = solve(C + [z], d, W, H, lam); e = (B @ c).reshape(X.shape); e = np.clip(e, -80, 80)
            # точка p должна попасть в p+e(p): обратное отображение берётся в p-e
            Q = P.copy()
            for _ in range(4): Q[:, A] = P[:, A] - basis(Q, d, W, H) @ c
            sh = np.clip(Q - P, -80, 80)
            for D in (DX, DY): D[:] = RectBivariateSpline(gy, gx, D)(np.clip(Q[:, 1], 0, gy[-1]), np.clip(Q[:, 0], 0, gx[-1]), grid=False).reshape(X.shape)
            (DY if A else DX)[:] += sh[:, A].reshape(X.shape)
    return render(1)

def wave(f, log, name):
    rows, rules, vr, left, T = f; w = []; sl = []
    for P in rows + rules:
        if np.ptp(P[:, 0]) < 200: continue
        w.append(np.percentile(abs(P[:, 1] - np.median(P[:, 1])), 80)); sl.append(np.polyfit(P[:, 0], P[:, 1], 1)[0])
    t = np.array(T)[:, 2] if T else np.zeros(1)
    log.append(f"{name}: строк {len(rows)}, линеек {len(rules)}+{len(vr)}; волна строк: типично {np.median(w) if w else 0:.1f}, худшая {max(w) if w else 0:.1f} точек; "
               f"наклон штрихов {np.degrees(np.median(t)):+.2f}, разброс {np.degrees(np.std(t)):.2f} град.")
    return w

def finish(o, a, log):
    """Белая бумага, чёткий текст, цвет без изменений, пыль только на пустых местах."""
    H, W = o.shape[:2]; bg, colr = light(o, a.keep); r = np.clip(o.astype(np.float32) / np.maximum(bg, 4), 0, 1.15)
    g = r.mean(2); pap = g[(g > .85) & (colr == 0)]; nz = pap.std() if len(pap) else .02; wp = float(np.clip(1 - 2.2 * nz, .88, .96))
    ik = g[g < .6]; bp = float(np.clip(np.percentile(ik, 10) * .8, .02, .3)) if len(ik) > 500 else .1
    sh = r + .55 * (r - np.dstack([G(r[:, :, i], 1.8) for i in range(3)])); t = np.clip((sh - bp) / (wp - bp), 0, 1)
    s2 = np.dstack([G(r[:, :, i], 2.) for i in range(3)]); sat = (s2.max(2) - s2.min(2)) / np.maximum(s2.max(2), .1); k = np.clip((sat - .05) / .07, 0, 1)[..., None]
    n = t.mean(2, keepdims=True); t = n * (1 - k) + t * k
    m = t.min(2); low = (m < .9).astype(np.uint8); c, l, s, _ = cv2.connectedComponentsWithStats(low, connectivity=8)
    mn = np.ones(c); np.minimum.at(mn, l.ravel(), m.ravel()); area = s[:, 4]
    solid = np.zeros(c, bool); solid[1:] = (area[1:] >= 45) & (mn[1:] < .62) | (area[1:] >= 1500) | ((area[1:] >= 160) & (mn[1:] < .82))
    core = solid[l].astype(np.uint8); near = cv2.dilate(core, E(41))          # рядом с текстом мелкие точки не трогаем
    drop = np.zeros(c, bool); Lr = []
    for i in range(1, c):
        x, y, w, h, A = s[i]
        if solid[i]:
            if (max(w, h) > 8 * min(w, h) and min(w, h) < 14 and mn[i] > .45) : Lr.append((x, y, x + w, y + h))
            continue
        nr = near[y:y+h, x:x+w][l[y:y+h, x:x+w] == i].any()
        drop[i] = not nr or (mn[i] > .72 and A < 30)
    keepm = cv2.dilate((low & ~drop[l].astype(np.uint8) & 1), E(7)); al = G(keepm.astype(np.float32), 1.)[..., None]; out = t * al + 1 * (1 - al)
    for x0, y0, x1, y1 in a.erase: out[y0:y1, x0:x1] = 1
    # стол, видный у самого края листа: длинные полосы вдоль края, не уходящие вглубь
    lw = (out.min(2) < .9).astype(np.uint8); ne, le, se, _ = cv2.connectedComponentsWithStats(cv2.morphologyEx(lw, cv2.MORPH_CLOSE, np.ones((9, 9), np.uint8)))
    for i in range(1, ne):
        x, y, w, h, A = se[i]; tl, tb = x < 6 or x + w > W - 6, y < 6 or y + h > H - 6
        if (tl and w < 60 and h > 1.5 * w) or (tb and h < 60 and w > 1.5 * h): out[y:y+h, x:x+w][cv2.dilate((le[y:y+h, x:x+w] == i).astype(np.uint8), E(5)) > 0] = 1
    low = (out.min(2) < .9).astype(np.uint8); b = 10; e = low.copy(); e[b:-b, b:-b] = 0; big = int((drop[1:] & (area[1:] > 25) & (mn[1:] < .6)).sum())
    log.append(f'убрано пятнышек на пустых местах: {int(drop.sum())}' + (f', из них заметных {big}' if big else ''))
    if Lr: log.append('проверить глазами, бледные тонкие полоски (дефект или часть бланка): ' + ' '.join(','.join(map(str, q)) for q in Lr[:12]))
    if e[:b].mean() > .02 or e[-b:].mean() > .02 or e[:, :b].mean() > .02 or e[:, -b:].mean() > .02: log.append('проверить края: у границы листа есть тёмное (стол, загиб или плашка бланка)')
    return (np.clip(out, 0, 1) * 255).round().astype(np.uint8)

def page(path, a, i):
    log = []; img = cv2.cvtColor(np.asarray(ImageOps.exif_transpose(Image.open(path)).convert('RGB')), cv2.COLOR_RGB2BGR)
    if a.rotate: img = np.rot90(img, -(a.rotate // 90)).copy()
    h, w = img.shape[:2]; full = np.float32([[0, 0], [w, 0], [w, h], [0, h]])
    e = max(4, w // 100); rim = np.concatenate([v.reshape(-1, 3) for v in (img[:e], img[-e:], img[:, :e], img[:, -e:])]).min(1)
    if a.flat or (not a.corners and (rim > 205).mean() > .7):
        q, sc = full, 0
        if not a.flat: log.append('по краям белая бумага, стола не видно: принято за готовый скан; если это фото, задать --corners')
    elif a.corners: q, sc = np.float32(a.corners).reshape(4, 2), 0
    else:
        q, sc = corners(img)
        if q is None or cv2.contourArea(q) < .15 * h * w: q, sc = full, -1; log.append('УГЛЫ НЕ НАЙДЕНЫ: посмотреть фото и задать --corners')
        elif sc < -.06 or (q < -.02 * h).any() or (q > np.float32([w, h]) + .02 * h).any(): log.append('углы ненадёжны: сверить по картинке углов, при ошибке задать --corners')
    p = img.copy(); cv2.polylines(p, [q.astype(int)], True, (0, 0, 255), max(3, w // 300)); f = 1100 / max(h, w); cv2.imwrite(f'{a.work}/{i}-углы.jpg', cv2.resize(p, None, fx=f, fy=f, interpolation=cv2.INTER_AREA))
    ww = (np.linalg.norm(q[1] - q[0]) + np.linalg.norm(q[2] - q[3])) / 2; hh = (np.linalg.norm(q[3] - q[0]) + np.linalg.norm(q[2] - q[1])) / 2; land = ww > hh; ra = max(ww, hh) / min(ww, hh)
    SZ = dict(a4=(210, 297), a5=(148, 210), a6=(105, 148))
    if a.size: mm = SZ.get(a.size) or tuple(float(v) for v in a.size.lower().replace('х', 'x').split('x'))
    elif 1.28 < ra < 1.56: mm = SZ['a4']
    else: mm = (210, 210 * ra) if ra * 210 <= 297 else (297 / ra, 297); log.append(f'пропорции листа {ra:.2f}, это не A4: лист положен на белый A4, при известном размере задать --size')
    mm = sorted(mm); mm = mm[::-1] if land else mm; W, H = (int(round(v * DPI)) for v in mm); log.append(f'углы {q.round().astype(int).ravel().tolist()}; фото {ww / mm[0] * 25.4:.0f} точек на дюйм')
    if ww / mm[0] * 25.4 < 150: log.append('МЕЛКО: меньше 150 точек на дюйм, лучше переснять')
    o = flatten(img, q, W, H, log); cv2.imwrite(f'{a.work}/{i}-ровный.jpg', o); u = finish(o, a, log)
    A4 = (3508, 2480) if land else (2480, 3508)
    if (W, H) != A4: c = np.full((A4[1], A4[0], 3), 255, np.uint8); x, y = (A4[0] - W) // 2, (A4[1] - H) // 2; c[y:y+H, x:x+W] = u; u = c
    if a.gray: u = cv2.cvtColor(cv2.cvtColor(u, cv2.COLOR_BGR2GRAY), cv2.COLOR_GRAY2BGR)
    g = u.astype(np.float32).mean(2) / 255; w2 = wave(features(g), log, 'ГОТОВО')
    if w2 and (np.median(w2) > 1.5 or np.percentile(w2, 90) > 4): log.append('ВОЛНА ЕЩЁ ЕСТЬ: проверить строки по кропам')
    print(f'--- {os.path.basename(path)}'); print('\n'.join(log)); return u

def main():
    box = lambda s: tuple(int(float(v)) for v in s.split(',')); p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('photos', nargs='+'); p.add_argument('-o', '--out', required=True); p.add_argument('--corners', type=lambda s: [float(v) for v in s.split(',')]); p.add_argument('--flat', action='store_true')
    p.add_argument('--size'); p.add_argument('--rotate', type=int, default=0); p.add_argument('--keep', type=box, action='append', default=[]); p.add_argument('--erase', type=box, action='append', default=[])
    p.add_argument('--gray', action='store_true'); p.add_argument('--work', default='/tmp/scan-work'); a = p.parse_args(); os.makedirs(a.work, exist_ok=True); P = []
    for i, f in enumerate(a.photos, 1):
        im = Image.fromarray(page(f, a, i)[:, :, ::-1]); P.append(im); im.save(a.out + (f' {i}' if len(a.photos) > 1 else '') + '.jpg', quality=95, subsampling=0, dpi=(300, 300))
    P[0].save(a.out + '.pdf', save_all=True, append_images=P[1:], resolution=300., quality=95, subsampling=0); print('сохранено:', a.out + '.pdf', len(P), 'стр.')
if __name__ == '__main__': main()
