#!/usr/bin/env python3
"""Ноты для классической гитары -> MusicXML, который Dorico импортирует без потерь.

Библиотека:  from dorico import Score      (запись нот описана в dorico.md)
Проверка:    dorico.py check файл.musicxml
Сравнение:   dorico.py compare наш.musicxml экспорт_из_dorico.musicxml
Просмотр:    dorico.py preview файл.musicxml -o картинка.png
"""
import argparse, math, os, re, subprocess, sys, tempfile, urllib.request
import xml.etree.ElementTree as ET
from fractions import Fraction as F
from xml.sax.saxutils import escape

TYPES = {1: 'whole', 2: 'half', 4: 'quarter', 8: 'eighth', 16: '16th', 32: '32nd', 64: '64th'}
SEMI = dict(C=0, D=2, E=4, F=5, G=7, A=9, B=11)
ALTER = {'': 0, '#': 1, 'b': -1, '##': 2, 'bb': -2, 'n': 0}
ACC = {0: 'natural', 1: 'sharp', -1: 'flat', 2: 'double-sharp', -2: 'flat-flat'}
DYN = {'ppp', 'pp', 'p', 'mp', 'mf', 'f', 'ff', 'fff', 'sf', 'sfz', 'fp', 'rf', 'rfz', 'fz'}
ARTIC = {'>': 'accent', '.': 'staccato', '-': 'tenuto', '^': 'strong-accent'}
STANDARD = ('E5', 'B4', 'G4', 'D4', 'A3', 'E3')  # открытые струны 1-6, записанная высота
WJ = '\u2060'  # невидимый символ: Dorico не превращает слово в темп или знак повтора
AUTO = re.compile(r'(?i)^(rit|rall|accel|a tempo|poco|molto|d\.\s?[cs]|da capo|dal segno|fine|(to |al )?coda)')
ROMAN = re.compile(r'(?:1/2)?[BCВ]?(?:X{0,2}(?:IX|IV|V?I{0,3}))$')
POS_STYLE = 'font-family="Times New Roman" font-size="10" font-weight="bold"'
TXT_STYLE = 'font-family="Academico" font-size="9.22" font-style="italic" justify="left" xml:space="preserve"'
PITCH = re.compile(r'(~?)([A-G])(##|bb|#|b|n|)(\d)(~?)$')
TOKEN = re.compile(r'\{\d+:\d+|\}|(?:"[^"]*"|\[(?:"[^"]*"|[^\]"])*\]|[^\s\[\]"{}])+')
MOD = re.compile(r'_?"[^"]*"|\S+')


def midi(p):
    _, s, a, o, _ = PITCH.match(p).groups()
    return SEMI[s] + ALTER[a] + 12 * (int(o) + 1)


def direction(place, inner, sound=''):
    return (f'<direction placement="{place}"><direction-type>{inner}</direction-type>'
            f'<staff>1</staff>{sound}</direction>')


def words(txt, place='above', style=TXT_STYLE, guard=True):
    if guard and AUTO.match(txt):
        txt = WJ + txt
    return direction(place, f'<words {style}>{escape(txt)}</words>')


class Event:
    """Одна доля голоса: нота, аккорд или пауза."""
    def __init__(self, tok, ratio, where):
        m = re.match(r'([^\[]+?)/(\d+)(\.{0,2})(~?)(?:\[(.*)\])?$', tok)
        if not m:
            raise ValueError(f'{where}: не понимаю «{tok}»')
        head, d, dots, tie, mods = m.groups()
        d = int(d)
        if d not in TYPES:
            raise ValueError(f'{where}: нет длительности /{d} в «{tok}»')
        self.where, self.tok, self.ratio = where, tok, ratio
        self.type, self.dots, self.flags = TYPES[d], len(dots), max(0, int(math.log2(d)) - 2)
        self.dur = F(4, d) * {0: F(1), 1: F(3, 2), 2: F(7, 4)}[len(dots)]
        if ratio:
            self.dur *= F(ratio[1], ratio[0])
        self.grace = head.startswith('g:')
        if self.grace:
            head, self.dur = head[2:], F(0)
        self.rest, self.hidden = head in 'rz', head == 'z'
        self.notes, self.tup = [], None
        if not self.rest:
            for p in head.split('+'):
                q = PITCH.match(p)
                if not q:
                    raise ValueError(f'{where}: не понимаю ноту «{p}»')
                self.notes.append(dict(step=q[2], alt=ALTER[q[3]], oct=int(q[4]), midi=midi(p),
                                       stop=bool(q[1]), start=bool(q[5] or tie), lf=None, rf=None, st=None))
            if [n['midi'] for n in self.notes] != sorted({n['midi'] for n in self.notes}):
                raise ValueError(f'{where}: аккорд «{tok}» писать снизу вверх и без повторов')
        self.before, self.after, self.artic, self.nots = [], [], [], []
        self.head = self.stem = self.beambreak = None
        for x in MOD.findall(mods or ''):
            self.mod(x)

    def per_note(self, x, key, conv=lambda v: v):
        vals = x.split(',')
        if len(vals) > len(self.notes):
            raise ValueError(f'{self.where}: в «{self.tok}» меток больше, чем нот')
        for n, v in zip(self.notes, vals):
            if v != '_':
                n[key] = conv(v)

    def mod(self, x):
        if x.startswith(('"', '_"')):
            self.before.append(words(x.strip('_').strip('"'), 'below' if x[0] == '_' else 'above'))
        elif x[0] == '=' and x[1:] in DYN:
            self.before.append(direction('below', f'<dynamics><{x[1:]}/></dynamics>'))
        elif x in ('<<', '>>'):
            kind = 'crescendo' if x == '<<' else 'diminuendo'
            self.before.append(direction('below', f'<wedge type="{kind}"/>'))
        elif x == '!':
            self.before.insert(0, direction('below', '<wedge type="stop"/>'))
        elif x == '!!':
            self.after.append(direction('below', '<wedge type="stop"/>'))
        elif re.fullmatch(r'[0-4_](,[0-4_])*', x):
            self.per_note(x, 'lf')
        elif re.fullmatch(r'[pima_](,[pima_])*', x):
            self.per_note(x, 'rf')
        elif re.fullmatch(r's[1-6_](,[1-6_])*', x):
            self.per_note(x[1:], 'st', int)
        elif x in ARTIC:
            self.artic.append(f'<{ARTIC[x]}/>')
        elif x == '(':
            self.nots.append('<slur type="start" number="1"/>')
        elif x == ')':
            self.nots.insert(0, '<slur type="stop" number="1"/>')
        elif x == 'ferm':
            self.nots.append('<fermata type="upright"/>')
        elif x == 'arp':
            self.nots.append('<arpeggiate/>')
        elif x == 'x':
            self.head = 'x'
        elif x in ('up', 'down'):
            self.stem = x
        elif x == '|':
            self.beambreak = True
        elif ROMAN.match(x):
            self.before.append(words(x.replace('В', 'B'), 'above', POS_STYLE, False))
        else:
            raise ValueError(f'{self.where}: не понимаю метку «{x}» в «{self.tok}»')


class Score:
    def __init__(self, title, composer='', subtitle='', key=0, time='4/4', tempo=None, tempo_text='',
                 beam=None, stems=('up', 'down', 'down'), tuning=STANDARD):
        self.title, self.composer, self.subtitle = title, composer, subtitle
        self.key, self.time, self.tempo, self.tempo_text = key, time, tempo, tempo_text
        self.beam, self.stems = beam, stems
        self.tuning = [midi(p) for p in tuning]
        self.bars, self.errors, self.warnings, self._time = [], [], [], time

    def bar(self, *voices, **kw):
        """Такт: до трёх голосов строками (None = голоса в такте нет) и настройки, см. dorico.md."""
        known = {'key', 'time', 'line', 'pickup', 'short', 'repeat', 'volta', 'end', 'beam', 'segno',
                 'fine', 'dc', 'jump', 'label', 'raw', 'pos'}
        n = len(self.bars) + (0 if self.bars and self.bars[0]['pickup'] or kw.get('pickup') else 1)
        b = dict(n=n, pickup=False, **{k: None for k in known - {'pickup'}})
        if set(kw) - known:
            self.errors.append(f'такт {n}: неизвестные настройки {sorted(set(kw) - known)}')
        b.update(kw)
        if kw.get('time'):
            self._time = kw['time']
        num, den = map(int, self._time.split('/'))
        b['full'], b['den'], b['voices'] = F(4 * num, den), den, []
        for v, text in enumerate(voices, 1):
            evs, ratio, group = [], None, []
            for tok in TOKEN.findall(text or ''):
                if tok[0] == '{':
                    ratio, group = tuple(map(int, tok[1:].split(':'))), []
                elif tok == '}':
                    if group:
                        group[0].tup, group[-1].tup = 'start', 'stop'
                    ratio = None
                else:
                    try:
                        evs.append(Event(tok, ratio, f'такт {n}, голос {v}'))
                        group.append(evs[-1])
                    except ValueError as e:
                        self.errors.append(str(e))
            b['voices'].append(evs)
        lens = {v: sum(e.dur for e in evs) for v, evs in enumerate(b['voices'], 1) if evs}
        free = b['pickup'] or b['short']
        b['len'] = max(lens.values(), default=b['full']) if free else b['full']
        for v, ln in lens.items():
            if ln != b['len']:
                self.errors.append(f'такт {n}, голос {v}: {ln} четв. вместо {b["len"]}')
        self.bars.append(b)
        return self

    # ---------- проверки и расчёты ----------
    def _ties(self):
        for v in range(max((len(b['voices']) for b in self.bars), default=0)):
            seq = [e for b in self.bars if len(b['voices']) > v for e in b['voices'][v]]
            for i, e in enumerate(seq):
                nxt = seq[i + 1] if i + 1 < len(seq) else None
                for n in e.notes:
                    if not n['start']:
                        continue
                    hit = next((m for m in (nxt.notes if nxt else []) if m['midi'] == n['midi']), None)
                    if hit:
                        hit['stop'] = True
                    elif not any(m['stop'] and m['midi'] == n['midi'] for b in self.bars
                                 for w in b['voices'] for x in w for m in x.notes):
                        self.errors.append(f'{e.where}: лига от «{e.tok}» никуда не ведёт')

    def _guitar(self):
        lo, hi = min(self.tuning), max(self.tuning) + 20
        for b in self.bars:
            for evs in b['voices']:
                for e in evs:
                    for n in e.notes:
                        w = f'{e.where}, «{e.tok}»'
                        if not lo <= n['midi'] <= hi:
                            self.errors.append(f'{w}: нота вне диапазона гитары (высоты записанные, 6-я открытая = E3)')
                        if n['lf'] == '0' and n['midi'] not in self.tuning:
                            self.warnings.append(f'{w}: палец 0, но это не открытая струна')
                        if n['st']:
                            fret = n['midi'] - self.tuning[n['st'] - 1]
                            if not 0 <= fret <= 20:
                                self.warnings.append(f'{w}: на {n["st"]}-й струне этой ноты нет')
                            elif n['lf'] and (n['lf'] == '0') != (fret == 0):
                                self.warnings.append(f'{w}: {n["st"]}-я струна, лад {fret}, а палец {n["lf"]}')

    def _texts(self):
        out = [self.title, self.subtitle, self.composer, self.tempo_text]
        for b in self.bars:
            out += [b[k] for k in ('dc', 'jump', 'label') if isinstance(b[k], str)]
            out += [t for w in b['voices'] for e in w for d in e.before for t in re.findall(r'<words[^>]*>([^<]*)', d)]
        return language(out)

    def _accidentals(self, b, key):
        sharps, state = 'FCGDAEB', {}
        base = {s: 0 for s in SEMI}
        for s in (sharps[:key] if key > 0 else sharps[::-1][:-key] if key else ''):
            base[s] = 1 if key > 0 else -1
        seq = []
        for v, evs in enumerate(b['voices']):
            t = F(0)
            for e in evs:
                seq.append((t, v, len(seq), e))
                t += e.dur
        for *_, e in sorted(seq, key=lambda q: q[:3]):
            for n in e.notes:
                k = (n['step'], n['oct'])
                n['acc'] = ACC[n['alt']] if state.get(k, base[n['step']]) != n['alt'] and not n['stop'] else None
                state[k] = n['alt']

    def _beams(self, b, evs):
        unit = b['beam'] or self.beam
        if unit:
            groups = [F(x) for x in str(unit).split('+')]
        else:
            compound = b['den'] == 8 and (b['full'] * 2) % 3 == 0
            groups = [F(3, 2) if compound else F(1)]
        edges = [F(0)]
        while edges[-1] < b['full']:
            edges.append(edges[-1] + groups[(len(edges) - 1) % len(groups)])
        t = b['full'] - b['len'] if b['pickup'] else F(0)
        runs, last = [], None
        for e in evs:
            e.beams = []
            if e.grace:
                continue
            g = sum(x <= t for x in edges)
            if e.rest or not e.flags:
                last = None
            else:
                if last == g and not e.beambreak:
                    runs[-1].append(e)
                else:
                    runs.append([e])
                last = g
            t += e.dur
        for run in (r for r in runs if len(r) > 1):
            for lv in range(1, max(e.flags for e in run) + 1):
                on = [e.flags >= lv for e in run]
                for i, e in enumerate(run):
                    if on[i]:
                        p, n = i > 0 and on[i - 1], i + 1 < len(run) and on[i + 1]
                        kind = ('continue' if p and n else 'begin' if n else 'end' if p
                                else 'backward hook' if i else 'forward hook')
                        e.beams.append(f'<beam number="{lv}">{kind}</beam>')

    # ---------- запись ----------
    def _event(self, e, v, stem):
        dur = '' if e.grace else f'<duration>{int(e.dur * self.div)}</duration>'
        typ = f'<type>{e.type}</type>' + '<dot/>' * e.dots
        tm = f'<time-modification><actual-notes>{e.ratio[0]}</actual-notes><normal-notes>{e.ratio[1]}</normal-notes></time-modification>' if e.ratio else ''
        tup = f'<tuplet type="{e.tup}"/>' if e.tup else ''
        if e.rest:
            hide = ' print-object="no"' if e.hidden else ''
            nots = f'<notations>{tup}{"".join(e.nots)}</notations>' if tup or e.nots else ''
            return ''.join(e.before) + f'<note{hide}><rest/>{dur}<voice>{v}</voice>{typ}{tm}{nots}</note>' + ''.join(e.after)
        out = list(e.before)
        for j, n in enumerate(e.notes):
            alt = f'<alter>{n["alt"]}</alter>' if n['alt'] else ''
            x = ['<note>', '<grace slash="yes"/>' if e.grace else '', '<chord/>' if j else '',
                 f'<pitch><step>{n["step"]}</step>{alt}<octave>{n["oct"]}</octave></pitch>', dur]
            x += [f'<tie type="{k}"/>' for k in ('stop', 'start') if n[k]]
            x += [f'<voice>{v}</voice>', typ, f'<accidental>{n["acc"]}</accidental>' if n['acc'] else '', tm]
            if e.stem or stem:
                x.append(f'<stem>{e.stem or stem}</stem>')
            if e.head:
                x.append(f'<notehead>{e.head}</notehead>')
            x += e.beams if not j else []
            nots = [f'<tied type="{k}"/>' for k in ('stop', 'start') if n[k]]
            if not j:
                nots += [tup] + e.nots
                nots += [f'<articulations>{"".join(e.artic)}</articulations>'] if e.artic else []
            elif '<arpeggiate/>' in e.nots:
                nots.append('<arpeggiate/>')
            tech = f'<fingering>{n["lf"]}</fingering>' if n['lf'] else ''
            if n['rf']:
                tech += f'<pluck placement="{"below" if n["rf"] == "p" else "above"}">{n["rf"]}</pluck>'
            if n['st']:
                tech += f'<other-technical placement="below" smufl="guitarString{n["st"]}"/>'
            if tech:
                nots.append(f'<technical>{tech}</technical>')
            if any(nots):
                x.append(f'<notations>{"".join(nots)}</notations>')
            out.append(''.join(x) + '</note>')
        return ''.join(out + e.after)

    def _measure(self, i):
        b = self.bars[i]
        num = 'X0' if b['pickup'] else b['n']
        o = [f'<measure number="{num}"' + (' implicit="yes"' if b['pickup'] or b['short'] else '') + '>']
        if b['line'] and i:
            o.append('<print new-system="yes"/>')
        volta = lambda k: self.bars[k]['volta'] if 0 <= k < len(self.bars) else None
        vol, rep = b['volta'], b['repeat'] or ''
        vstart, vend = vol and volta(i - 1) != vol, vol and volta(i + 1) != vol
        if vstart or 'start' in rep:
            o.append('<barline location="left">' + ('<bar-style>heavy-light</bar-style>' if 'start' in rep else '')
                     + (f'<ending number="{vol}" type="start">{vol}.</ending>' if vstart else '')
                     + ('<repeat direction="forward"/>' if 'start' in rep else '') + '</barline>')
        at = f'<divisions>{self.div}</divisions>' if not i else ''
        if not i or b['key'] is not None:
            self._key = self.key if b['key'] is None else b['key']
            at += f'<key><fifths>{self._key}</fifths></key>'
        if not i or b['time']:
            beats, bt = (b['time'] or self.time).split('/')
            at += f'<time><beats>{beats}</beats><beat-type>{bt}</beat-type></time>'
        if not i:
            at += ('<clef><sign>G</sign><line>2</line></clef><transpose><diatonic>0</diatonic>'
                   '<chromatic>0</chromatic><octave-change>-1</octave-change></transpose>')
        if at:
            o.append(f'<attributes>{at}</attributes>')
        if not i and (self.tempo or self.tempo_text):
            inner = f'<words font-weight="bold">{escape(self.tempo_text)}</words>' if self.tempo_text else ''
            if self.tempo:
                inner += '</direction-type><direction-type>' if inner else ''
                inner += f'<metronome><beat-unit>quarter</beat-unit><per-minute>{self.tempo}</per-minute></metronome>'
            o.append(direction('above', inner, f'<sound tempo="{self.tempo}"/>' if self.tempo else ''))
        if b['segno']:
            o.append(direction('above', '<segno/>'))
        if b['label']:
            o.append(words(b['label'], 'above', 'font-family="Academico" font-size="11" font-weight="bold"'))
        if b['pos']:
            o.append(words(b['pos'], 'above', POS_STYLE, False))
        if b['jump']:  # переход с кодой: обычный текст под станом в начале такта
            parts = [p for p in re.split('(𝄋)', b['jump']) if p]
            o.append(direction('below', ''.join(
                '<words font-family="Bravura Text" font-size="14">𝄋</words>' if p == '𝄋' else
                f'<words {TXT_STYLE}>{WJ if not k else ""}{escape(p)}</words>' for k, p in enumerate(parts))))
        o.append(b['raw'] or '')
        self._accidentals(b, self._key)
        live, first = [k for k, evs in enumerate(b['voices']) if evs], True
        if not live:
            o.append(f'<note><rest measure="yes"/><duration>{int(b["len"] * self.div)}</duration><voice>1</voice></note>')
        for k in live:
            if not first:
                o.append(f'<backup><duration>{int(b["len"] * self.div)}</duration></backup>')
            first = False
            self._beams(b, b['voices'][k])
            stem = self.stems[k] if len(live) > 1 or k else None
            o += [self._event(e, k + 1, stem) for e in b['voices'][k]]
        if b['fine']:
            o.append(direction('above', '<words font-weight="bold">Fine</words>', '<sound fine="yes"/>'))
        if b['dc']:
            snd = 'dalsegno="segno"' if re.match(r'(?i)d\.\s?s|dal', b['dc']) else 'dacapo="yes"'
            o.append(direction('above', f'<words font-weight="bold">{escape(b["dc"])}</words>', f'<sound {snd}/>'))
        style = {'final': 'light-heavy', 'double': 'light-light'}.get(b['end'], '')
        if 'end' in rep:
            style = 'light-heavy'
        if style or vend:
            closed = 'stop' if 'end' in rep else 'discontinue'
            o.append('<barline location="right">' + f'<bar-style>{style or "regular"}</bar-style>'
                     + (f'<ending number="{vol}" type="{closed}"/>' if vend else '')
                     + ('<repeat direction="backward"/>' if 'end' in rep else '') + '</barline>')
        return ''.join(o) + '</measure>'

    def xml(self):
        durs = [e.dur for b in self.bars for w in b['voices'] for e in w] + [b['len'] for b in self.bars]
        self.div = math.lcm(2, *(d.denominator for d in durs))
        T, S, C = map(escape, (self.title, self.subtitle, self.composer))
        credit = lambda kind, just, y, size, txt, extra='': (
            f'<credit page="1"><credit-type>{kind}</credit-type><credit-words justify="{just}" valign="top" '
            f'default-x="{1100 if just == "right" else 595}" default-y="{y}" font-family="Times New Roman"{extra} '
            f'font-size="{size}">{txt}</credit-words></credit>') if txt else ''
        return ('<?xml version="1.0" encoding="UTF-8"?>\n<!DOCTYPE score-partwise PUBLIC "-//Recordare//DTD MusicXML 4.0 '
                'Partwise//EN" "http://www.musicxml.org/dtds/partwise.dtd">\n<score-partwise version="4.0">'
                f'<work><work-title>{T}</work-title></work><movement-title>{T}</movement-title><identification>'
                f'<creator type="composer">{C}</creator></identification>'
                + credit('title', 'center', 1600, 22, T, ' font-weight="bold"') + credit('subtitle', 'center', 1560, 14, S)
                + credit('composer', 'right', 1530, 12, C) +
                '<part-list><score-part id="P1"><part-name print-object="no">Classical Guitar</part-name>'
                '<part-name-display print-object="no"><display-text/></part-name-display><part-abbreviation '
                'print-object="no">Gtr.</part-abbreviation><part-abbreviation-display print-object="no"><display-text/>'
                '</part-abbreviation-display><score-instrument id="P1-I1"><instrument-name>Classical Guitar'
                '</instrument-name><instrument-sound>pluck.guitar.nylon-string</instrument-sound></score-instrument>'
                '</score-part></part-list><part id="P1">\n'
                + '\n'.join(self._measure(i) for i in range(len(self.bars))) + '\n</part></score-partwise>\n')

    def write(self, path):
        """Проверить и записать. При ошибках файл не создаётся."""
        self._ties()
        self._guitar()
        bad, notes = self._texts()
        self.errors += bad
        for w in self.warnings:
            print('ПРОВЕРИТЬ:', w)
        for w in notes:
            print('ТЕКСТ:', w)
        if self.errors:
            sys.exit('\n'.join('ОШИБКА: ' + e for e in self.errors) + '\nФайл не записан.')
        with open(path, 'w', encoding='utf-8') as f:
            f.write(self.xml())
        print(f'{path}: тактов {len(self.bars)}')
        if not validate(path):
            sys.exit(1)


def language(texts):
    """Русский текст - ошибка, остальная кириллица и латиница - на глаза."""
    bad, notes = [], []
    for t in dict.fromkeys(x.strip(WJ + ' ') for x in texts if x):
        if re.search('[ыэёъЫЭЁЪ]', t):
            bad.append(f'русский текст, перевести на украинский: «{t}»')
        elif re.search('[А-Яа-яІіЇїЄєҐґ]', t):
            notes.append(f'убедиться, что это украинский: «{t}»')
        elif re.search('[A-Za-z]{3}', t) and not AUTO.match(t) and not ROMAN.match(t):
            notes.append(f'не кириллица (итальянские термины оставить, о другом языке спросить): «{t}»')
    return bad, notes


def validate(path):
    d = os.path.join(tempfile.gettempdir(), 'musicxml-xsd')
    try:
        if not os.path.exists(f'{d}/ok'):
            os.makedirs(d, exist_ok=True)
            for n in ('musicxml.xsd', 'xml.xsd', 'xlink.xsd'):
                s = urllib.request.urlopen(f'https://raw.githubusercontent.com/w3c/musicxml/v4.0/schema/{n}', timeout=30).read().decode()
                with open(f'{d}/{n}', 'w') as f:
                    f.write(s.replace('http://www.musicxml.org/xsd/', ''))
            open(f'{d}/ok', 'w').close()
        r = subprocess.run(['xmllint', '--noout', '--nonet', '--schema', f'{d}/musicxml.xsd', path], capture_output=True, text=True)
    except OSError as e:
        print(f'СХЕМА НЕ ПРОВЕРЕНА: {e}')
        return False
    print('Схема MusicXML 4.0: ' + ('в порядке' if r.returncode == 0 else 'ОШИБКА\n' + r.stderr))
    return r.returncode == 0


def load(path):
    """Содержание файла по тактам: ноты (звучащая высота), метки, тексты, знаки, строки."""
    root, bars, octv, div = ET.parse(path).getroot(), [], 0, F(1)
    for m in root.find('part').findall('measure'):
        t, prev, b = F(0), F(0), {k: set() for k in ('ноты', 'аппликатура', 'знаки', 'текст', 'структура')}
        b['len'] = F(0)
        for x in m:
            d = F(x.findtext('duration') or 0) / div
            if x.tag == 'attributes':
                if x.find('divisions') is not None:
                    div = F(x.findtext('divisions'))
                if x.find('clef') is not None or x.find('transpose') is not None:
                    octv = int(x.findtext('transpose/octave-change') or 0)
                for k in ('key/fifths', 'time/beats', 'time/beat-type'):
                    if x.find(k) is not None:
                        b['структура'].add((k, x.findtext(k)))
            elif x.tag == 'backup':
                t -= d
            elif x.tag == 'forward':
                t += d
            elif x.tag == 'note':
                on = prev if x.find('chord') is not None else t
                if x.find('pitch') is not None:
                    p = x.find('pitch')
                    h = SEMI[p.findtext('step')] + int(p.findtext('alter') or 0) + 12 * (int(p.findtext('octave')) + octv + 1)
                    ties = ''.join(sorted(q.get('type') for q in x.findall('tie')))
                    b['ноты'].add((on, h, d, ties, 'форшлаг' if x.find('grace') is not None else ''))
                    if x.findtext('notehead') not in (None, 'normal'):
                        b['знаки'].add((on, 'головка', x.findtext('notehead')))
                    for q in x.iter():
                        if q.tag in ('fingering', 'pluck'):
                            b['аппликатура'].add((on, h, q.tag, (q.text or '').strip()))
                        elif q.tag == 'other-technical' and q.get('smufl'):
                            b['аппликатура'].add((on, h, 'string', q.get('smufl')[-1]))
                        elif q.tag in ('accent', 'staccato', 'tenuto', 'strong-accent', 'fermata', 'slur', 'arpeggiate'):
                            b['знаки'].add((on, q.tag, q.get('type') if q.tag == 'slur' else ''))
                elif x.get('print-object') != 'no':
                    b['ноты'].add((on, 'пауза', d))
                if x.find('chord') is None:
                    prev, t = t, t + d
            elif x.tag == 'direction':
                for q in x.iter():
                    if q.tag == 'words' and (q.text or '').strip(WJ + ' \n'):
                        b['текст'].add((t, q.text.strip(WJ + ' \n')))
                    elif q.tag == 'dynamics':
                        b['знаки'] |= {(t, 'нюанс', c.tag) for c in q}
                    elif q.tag == 'wedge':
                        b['знаки'].add((t, 'вилочка', q.get('type')))
                    elif q.tag in ('segno', 'coda'):
                        b['знаки'].add((t, q.tag, ''))
            elif x.tag == 'barline':
                b['структура'] |= {(q.tag, q.get('direction') or q.get('number') + ' ' + q.get('type')) for q in x if q.tag in ('repeat', 'ending')}
            elif x.tag == 'print' and x.get('new-system') == 'yes' or x.tag == 'print' and x.get('new-page') == 'yes':
                b['структура'].add(('новая строка', ''))
            b['len'] = max(b['len'], t)
        bars.append((m.get('number'), b))
    return bars


def note_name(h):
    return f"{'C C# D D# E F F# G G# A A# B'.split()[h % 12]}{h // 12}" if isinstance(h, int) else h  # записанная октава


def compare(a, b):
    A, B, n = load(a), load(b), 0
    if len(A) != len(B):
        print(f'ТАКТОВ: {len(A)} и {len(B)}')
        n += 1
    for (num, x), (_, y) in zip(A, B):
        for k in ('структура', 'ноты', 'аппликатура', 'знаки', 'текст'):
            for sign, diff in (('только в 1-м', x[k] - y[k]), ('только во 2-м', y[k] - x[k])):
                for q in sorted(diff, key=str):
                    n += 1
                    if k in ('ноты', 'аппликатура'):
                        q = (f'доля {float(q[0]) + 1:g}', note_name(q[1])) + tuple(float(z) if isinstance(z, F) else z for z in q[2:])
                    elif k != 'структура':
                        q = (f'доля {float(q[0]) + 1:g}',) + q[1:]
                    print(f'такт {num}, {k}, {sign}:', *q)
    print('СОВПАДАЕТ полностью' if not n else f'Отличий: {n}')
    return n


def preview(path, out):
    """Черновой просмотр через verovio: видно ошибки в нотах, но вид в Dorico другой."""
    try:
        import cairosvg, verovio
    except ImportError:
        sys.exit('Нужны библиотеки: python3 -m pip install verovio cairosvg')
    tk = verovio.toolkit()
    tk.setOptions(dict(pageWidth=2100, pageHeight=2970, scale=45, breaks='line', adjustPageHeight=True))
    tk.loadFile(path)
    stem, ext = os.path.splitext(out)
    for p in range(1, tk.getPageCount() + 1):
        name = f'{stem}-{p}{ext or ".png"}'
        cairosvg.svg2png(tk.renderToSVG(p).encode(), write_to=name, scale=1.6, background_color='white')
        print(name)


if __name__ == '__main__':
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('cmd', choices=('check', 'compare', 'preview'))
    ap.add_argument('files', nargs='+')
    ap.add_argument('-o', default='preview.png')
    a = ap.parse_args()
    if a.cmd == 'compare':
        if len(a.files) != 2:
            ap.error('compare: нужны два файла')
        sys.exit(bool(compare(*a.files)))
    if a.cmd == 'preview':
        preview(a.files[0], a.o)
    else:
        ok = validate(a.files[0])
        r = ET.parse(a.files[0]).getroot()
        bad, notes = language([q.text for tag in ('work-title', 'movement-title', 'creator', 'credit-words', 'words') for q in r.iter(tag)])
        print(*(['ОШИБКА: ' + x for x in bad] + ['ТЕКСТ: ' + x for x in notes]), sep='\n')
        sys.exit(not ok or bool(bad))
