#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
hspice2sch.py - 把 HSPICE netlist 轉成電路圖 (SVG / HTML)

只用 Python 標準函式庫，不需要安裝任何套件 (Python 3.7+)。

用法:
    python3 hspice2sch.py input.sp                  # 輸出 input.html (top + 所有 subckt)
    python3 hspice2sch.py input.sp -o out.html
    python3 hspice2sch.py input.sp -o inv.svg --cell inv   # 只輸出某個 subckt 成 SVG
    python3 hspice2sch.py input.sp --style label    # 不畫連線, 每個 pin 標 net 名稱 (大電路適用)
    python3 hspice2sch.py input.sp --edit           # 輸出可用滑鼠拖曳排版的編輯頁
    python3 hspice2sch.py input.sp --book razavi    # Razavi 課本風格 (預設 smith = Sedra/Smith)
    python3 hspice2sch.py --draw                    # 反向: 開畫圖頁, 放元件、拉線 -> 產生 HSPICE netlist
    python3 hspice2sch.py input.sp --draw           # 把現有電路搬進畫圖頁修改 (開 input_edit.html)
    python3 hspice2sch.py --wave                    # 波形產生器: 設定週期 / 非週期波形 -> HSPICE 電源語法

操作面板 (最簡單):
    python3 hspice2sch.py                           # 不加參數 -> 開面板, 用「瀏覽…」選 .sp
    在 Spyder 打開本檔按 F5 也會開面板; console 輸入 gui() 也可以

在 Spyder 不用面板:
    方法 1: 下面「Spyder 設定」USE_GUI = False 並填 NETLIST, 然後按 F5
    方法 2: 在 IPython console 輸入
            from hspice2sch import convert          # (或先按一次 F5)
            convert('C:/work/nand2.sp')             # 產生電路圖並用瀏覽器打開
            convert('C:/work/nand2.sp', edit=True)  # 產生拖曳編輯頁
            draw()                                  # 反向: 畫電路 -> netlist (面板上也有按鈕)
            draw('C:/work/nand2.sp')                # 把現有 netlist 搬進畫圖頁修改
            wave()                                  # 波形產生器: PULSE / SIN / PWL / PAT … -> HSPICE

支援元件: R C L D V I M Q J E G F H X (subckt instance)
支援語法: 第一行 title、* 註解、$ 行內註解、+ 續行、.subckt/.ends、.model、
          .include/.inc、.global、.end
"""
import argparse
import html
import math
import os
import random
import re
import sys
import webbrowser

# ===========================================================================
# Spyder 設定: 在 Spyder 直接按 F5 執行時使用 (有命令列參數時會忽略這裡)
# ===========================================================================
USE_GUI = True          # True: 按 F5 開操作面板 (可用檔案選擇器選 .sp)
NETLIST = r''           # 預設的 netlist (面板會先帶入); USE_GUI=False 時直接轉這個檔
EDIT = True             # True: 產生可拖曳的編輯頁; False: 產生一般電路圖 HTML
OUTPUT = r''            # 輸出檔名, 空白 = 自動 (nand2_edit.html / nand2.html)
OPEN_BROWSER = True     # 產生後自動用瀏覽器打開
LANG = 'zh'            # 介面語言: 'zh' 中文 或 'en' English (網頁右上角也可隨時切換「中 / EN」)
BOOK = 'smith'          # 圖面風格: 'smith' (Sedra/Smith: Q1, 箭頭 V_DD, 襯線斜體) 或 'razavi' (M1, 橫槓 V_DD, 粗斜黑體)

# ---------------------------------------------------------------------------
# 電源 / 地 判斷
# ---------------------------------------------------------------------------
GND_NAMES = {'0', 'gnd', 'gnd!', 'vss', 'vss!', 'agnd', 'dgnd', 'avss', 'dvss',
             'vssa', 'vssd', 'gnda', 'gndd', 'ground'}
VDD_RE = re.compile(r'^(vdd|vcc|vpp|avdd|dvdd|vdda|vddd|vddio|vccio)\w*!?$', re.I)


GND_RE = re.compile(r'^(gnd|vss|agnd|dgnd|avss|dvss|ground)[_\d]*!?$', re.I)
BULK_RE = re.compile(r'(bulk|sub|well|gnd|vss|vdd|vcc)', re.I)
# PDK 的 MOS 常用 subckt 呼叫: xm1 d g s b n25 / nch / pch_lvt / sky130_fd_pr__nfet_01v8 ...
MOS_CELL_RE = re.compile(r'^[np](ch|mos|fet|\d|_)|(^|_)[np](fet|mos|ch)', re.I)


def is_gnd(net):
    return net.lower() in GND_NAMES or bool(GND_RE.match(net))


def is_vdd(net):
    return bool(VDD_RE.match(net))


def is_power(net):
    return is_gnd(net) or is_vdd(net)


# ---------------------------------------------------------------------------
# 資料結構
# ---------------------------------------------------------------------------
class Device(object):
    def __init__(self, name, kind, nodes, pins, model='', value='', sub=''):
        self.name = name          # 元件名稱 (M1, R3, X5 ...)
        self.kind = kind          # 第一個字母 (大寫)
        self.nodes = nodes        # 連接的 net
        self.pins = pins          # 對應的 pin 名稱
        self.model = model
        self.value = value
        self.sub = sub            # X instance 的 subckt 名稱
        self.polarity = ''        # 'n' / 'p' (MOS/BJT/JFET)


class Circuit(object):
    def __init__(self, name, ports=None):
        self.name = name
        self.ports = ports or []
        self.devices = []
        self.extra = []           # 頂層的模擬指令 (.tran/.lib/.model …), 反向畫圖頁沿用


# ---------------------------------------------------------------------------
# Parser
# ---------------------------------------------------------------------------
def read_statements(path, is_top=True, no_title=False, seen=None):
    """讀檔 -> 合併續行、去註解後的敘述列表。處理 .include。"""
    seen = seen if seen is not None else set()
    apath = os.path.abspath(path)
    if apath in seen:
        return []
    seen.add(apath)
    try:
        with open(path, 'r', errors='replace') as f:
            raw = f.read().splitlines()
    except IOError as e:
        sys.stderr.write('警告: 無法讀取 %s (%s)\n' % (path, e))
        return []

    stmts = []
    first = True
    for ln in raw:
        s = ln.rstrip()
        if not s.strip():
            continue
        if is_top and first and not no_title:
            first = False
            st = s.strip()
            if not st.startswith('.') and not st.startswith('*'):
                sys.stderr.write('註: 第一行被視為 title 忽略: "%s" (用 --no-title 關閉)\n' % st)
                continue
        first = False
        st = s.strip()
        if st.startswith('*'):
            continue
        st = re.sub(r'(^|\s)\$.*$', '', st).strip()   # $ 行內註解
        if not st:
            continue
        if st.startswith('+'):
            if stmts:
                stmts[-1] += ' ' + st[1:].strip()
            continue
        low = st.lower()
        if low.startswith('.end') and not low.startswith('.ends') and not low.startswith('.endl'):
            break
        m = re.match(r'\.(include|inc)\s+[\'"]?([^\'"\s]+)[\'"]?', st, re.I)
        if m:
            inc = m.group(2)
            if not os.path.isabs(inc):
                inc = os.path.join(os.path.dirname(apath), inc)
            stmts.append(st)                    # 保留 .include 這行 (畫圖頁的頂層電路會沿用)
            stmts.append('.__inc_begin')
            stmts.extend(read_statements(inc, is_top=False, seen=seen))
            stmts.append('.__inc_end')
            continue
        stmts.append(st)
    return stmts


def tokenize(s):
    s = re.sub(r'\s*=\s*', '=', s)
    return s.split()


def positional(tokens):
    """去掉 key=value 與 params: 之後的 token。"""
    out = []
    for t in tokens:
        if '=' in t or t.lower() in ('params:', 'param:'):
            break
        out.append(t)
    return out


def get_param(tokens, *keys):
    for t in tokens:
        if '=' in t:
            k, v = t.split('=', 1)
            if k.lower() in keys:
                return v
    return ''


def is_number(t):
    return bool(re.match(r'^[-+]?(\d+\.?\d*|\.\d+)(e[-+]?\d+)?[a-z]*$', t, re.I))


def shorten(s, n=22):
    return s if len(s) <= n else s[:n - 1] + '…'


def parse_netlist(path, no_title=False):
    stmts = read_statements(path, no_title=no_title)
    top = Circuit('TOP')
    subckts = {}
    models = {}           # model 名稱 -> type (nmos/pmos/npn/pnp/...)
    globals_ = set()
    stack = [top]
    inc_depth = 0

    for st in stmts:
        toks = tokenize(st)
        if not toks:
            continue
        head = toks[0].lower()
        if head.startswith('.'):
            if head == '.__inc_begin':
                inc_depth += 1
            elif head == '.__inc_end':
                inc_depth -= 1
            elif len(stack) == 1 and inc_depth == 0 and head not in ('.subckt', '.subcircuit', '.macro', '.ends', '.eom'):
                top.extra.append(st)
            if head in ('.subckt', '.subcircuit', '.macro'):
                pos = positional(toks[1:])
                if not pos:
                    continue
                c = Circuit(pos[0].lower(), [p.lower() for p in pos[1:]])
                subckts[c.name] = c
                stack.append(c)
            elif head in ('.ends', '.eom'):
                if len(stack) > 1:
                    stack.pop()
            elif head == '.model' and len(toks) >= 3:
                mtype = re.split(r'[\s(]', toks[2])[0].lower()
                models[toks[1].lower()] = mtype
            elif head == '.global':
                globals_.update(t.lower() for t in toks[1:])
            continue
        dev = parse_element(toks)
        if dev is not None:
            dev.toks = toks                                   # 原始 token (反向畫圖頁保留參數用)
            dev.ntok = getattr(dev, 'ntok', len(dev.nodes))   # 前面幾個 token 是 node
            stack[-1].devices.append(dev)

    # 判斷極性 & X 的 pin 名稱
    for c in [top] + list(subckts.values()):
        for d in c.devices:
            if d.kind in 'MQJ':
                d.polarity = guess_polarity(d, models)
            if d.kind == 'X':
                sc = subckts.get(d.sub.lower())
                if sc and len(sc.ports) == len(d.nodes):
                    d.pins = list(sc.ports)
                elif not sc and len(d.nodes) == 4 and MOS_CELL_RE.search(d.sub):
                    # 沒定義的 subckt 但名稱像 MOS model (n25, pch...) -> 當成 MOSFET 畫
                    d.kind, d.model, d.pins = 'M', d.sub, ['d', 'g', 's', 'b']
                    d.polarity = guess_polarity(d, models)
                    if re.search(r'pfet|pmos|pch', d.sub, re.I):
                        d.polarity = 'p'
    return top, subckts, models, globals_


def guess_polarity(d, models):
    mt = models.get(d.model.lower(), '')
    if mt in ('pmos', 'pnp', 'pjf'):
        return 'p'
    if mt in ('nmos', 'npn', 'njf'):
        return 'n'
    m = d.model.lower()
    if re.match(r'^p', m) or 'pmos' in m or 'pch' in m or 'pfet' in m or 'pnp' in m:
        return 'p'
    return 'n'


def parse_element(toks):
    name = toks[0]
    kind = name[0].upper()
    args = toks[1:]
    pos = positional(args)
    rest_params = [t for t in args if '=' in t]
    low = lambda lst: [x.lower() for x in lst]

    if kind in 'RCL':
        if len(pos) < 2:
            return None
        val = pos[2] if len(pos) > 2 else get_param(args, kind.lower(), 'r', 'c', 'l', 'value')
        return Device(name, kind, low(pos[:2]), ['1', '2'], value=val)
    if kind == 'D':
        if len(pos) < 2:
            return None
        return Device(name, kind, low(pos[:2]), ['A', 'K'], model=pos[2] if len(pos) > 2 else '')
    if kind in 'VI':
        if len(args) < 2:
            return None
        nodes = [re.sub(r'[()]', '', x) for x in args[:2]]
        val = ' '.join(args[2:])
        return Device(name, kind, low(nodes), ['+', '-'], value=shorten(val, 16))
    if kind == 'M':
        if len(pos) < 4:
            return None
        nodes = pos[:4] if len(pos) >= 5 else pos[:3] + [pos[2]]
        model = pos[4] if len(pos) >= 5 else pos[3]
        w = get_param(rest_params, 'w')
        l = get_param(rest_params, 'l')
        m = get_param(rest_params, 'm', 'nf')
        val = ''
        if w or l:
            val = '%s/%s' % (w or '?', l or '?')
        if m:
            val += ' x%s' % m
        dev = Device(name, kind, low(nodes), ['D', 'G', 'S', 'B'], model=model, value=val)
        dev.ntok = 4 if len(pos) >= 5 else 3
        return dev
    if kind == 'Q':
        p = list(pos)
        while len(p) > 4 and is_number(p[-1]):    # 去掉 area 數值
            p.pop()
        if len(p) < 4:
            return None
        if len(p) >= 5:
            return Device(name, kind, low(p[:4]), ['C', 'B', 'E', 'S'], model=p[4])
        return Device(name, kind, low(p[:3]), ['C', 'B', 'E'], model=p[3])
    if kind == 'J':
        if len(pos) < 4:
            return None
        return Device(name, kind, low(pos[:3]), ['D', 'G', 'S'], model=pos[3])
    if kind in 'EG':
        if len(args) < 4:
            return None
        return Device(name, kind, low(args[:4]), ['+', '-', 'C+', 'C-'],
                      value=shorten(' '.join(args[4:]), 18))
    if kind in 'FH':
        if len(args) < 2:
            return None
        return Device(name, kind, low(args[:2]), ['+', '-'],
                      value=shorten(' '.join(args[2:]), 18))
    if kind == 'X':
        if len(pos) < 2:
            return None
        return Device(name, kind, low(pos[:-1]),
                      [str(i + 1) for i in range(len(pos) - 1)], sub=pos[-1].lower())
    if kind == 'K':
        return None   # 互感, 不畫
    sys.stderr.write('警告: 不支援的元件, 略過: %s\n' % ' '.join(toks))
    return None


# ---------------------------------------------------------------------------
# SVG 小工具
# ---------------------------------------------------------------------------
def L(x1, y1, x2, y2, cls='s'):
    return '<line class="%s" x1="%g" y1="%g" x2="%g" y2="%g"/>' % (cls, x1, y1, x2, y2)


def PL(pts, cls='s', closed=False):
    tag = 'polygon' if closed else 'polyline'
    return '<%s class="%s" points="%s"/>' % (tag, cls, ' '.join('%g,%g' % p for p in pts))


def CIR(cx, cy, r, cls='s'):
    return '<circle class="%s" cx="%g" cy="%g" r="%g"/>' % (cls, cx, cy, r)


def T(x, y, s, anchor='start', cls='t', extra=''):
    return '<text class="%s" x="%g" y="%g" text-anchor="%s"%s>%s</text>' % (
        cls, x, y, anchor, extra, html.escape(s))


def sub_name(name, kind=''):
    """課本 (Sedra/Smith) 式名稱: MPA -> Q 下標 PA, R1 -> R 下標 1, vdd -> V 下標 DD"""
    if not name:
        return ''
    head, rest = name[0].upper(), name[1:]
    if kind == 'M' or head == 'M':
        head = 'M' if BOOK == 'razavi' else 'Q'
        if name[:2].lower() == 'xm' and len(name) > 2:
            rest = name[2:]
    if kind == 'pwr':
        head, rest = 'V', name[1:].rstrip('!')
    if not rest:
        return html.escape(head)
    return '%s<tspan class="sub" dy="3.5">%s</tspan>' % (html.escape(head), html.escape(rest.upper()))


def NAME(x, y, name, anchor='start', cls='tn', kind=''):
    return '<text class="%s" x="%g" y="%g" text-anchor="%s">%s</text>' % (
        cls, x, y, anchor, sub_name(name, kind))


def arrow_head(x1, y1, x2, y2, size=7):
    """在 (x2,y2) 畫箭頭, 方向由 (x1,y1)->(x2,y2)"""
    a = math.atan2(y2 - y1, x2 - x1)
    p1 = (x2 - size * math.cos(a - 0.4), y2 - size * math.sin(a - 0.4))
    p2 = (x2 - size * math.cos(a + 0.4), y2 - size * math.sin(a + 0.4))
    return PL([(x2, y2), p1, p2], cls='f', closed=True)


DIRS = {'u': (0, -1), 'd': (0, 1), 'l': (-1, 0), 'r': (1, 0)}


# ---------------------------------------------------------------------------
# 元件符號: 回傳 (svg 字串, pins=[(x,y,dir)...] 與 nodes 同順序, bbox半寬, bbox半高)
# ---------------------------------------------------------------------------
SHOW_BULK = False   # False: MOS 用 3 端點符號 (不畫 bulk)
SHOW_WL = False     # False: 不在圖上標 W/L


def bulk_style(d, rails=()):
    """MOS bulk 畫法: 'tie' 接 source / 'line' 拉出 bulk pin / 'none' 不畫 (3 端點)"""
    b, src = d.nodes[3], d.nodes[2]
    if SHOW_BULK:
        return 'tie' if b == src else 'line'
    if b == src or is_power(b) or b in rails or BULK_RE.search(b):
        return 'none'
    return 'line'      # bulk 接到訊號 net: 仍畫出, 避免漏掉連線


LABEL_SINK = None   # 編輯模式: 元件名稱另外收集 (不跟著符號旋轉)
EDIT_REC = None     # 編輯模式: 記錄樣板裡每顆 MOS 的位置


def labels(d, x=14, y=-6, anchor='start'):
    if LABEL_SINK is not None:
        LABEL_SINK.append((x, y, anchor, _labels(d, 0, 0, anchor)))
        return ''
    return _labels(d, x, y, anchor)


def _labels(d, x=14, y=-6, anchor='start'):
    out = NAME(x, y, d.name, anchor, 'tn', d.kind)
    sub = d.value or d.model
    if d.kind in 'MQJD':                  # 課本慣例: 只標名稱
        if SHOW_WL:
            if d.model:
                out += T(x, y + 12, d.model, anchor, 'tv')
            if d.value:
                out += T(x, y + 23, d.value, anchor, 'tv')
        return out
    if sub:
        out += T(x, y + 12, sub, anchor, 'tv')
    return out


def sym_R(d):
    pts = [(0, -40), (0, -25)]
    for i in range(6):
        pts.append((7 if i % 2 == 0 else -7, -25 + (i + 0.5) * 50 / 6.0))
    pts += [(0, 25), (0, 40)]
    return PL(pts) + labels(d), [(0, -40, 'u'), (0, 40, 'd')], 20, 40


def sym_C(d):
    s = L(0, -40, 0, -5) + L(-15, -5, 15, -5, 'sb') + L(-15, 5, 15, 5, 'sb') + L(0, 5, 0, 40)
    return s + labels(d, 20), [(0, -40, 'u'), (0, 40, 'd')], 20, 40


def sym_R_small(d):
    """畫圖頁用的小電阻 (pin 間距 40, 放在擠的角落)"""
    pts = [(0, -20), (0, -13)]
    for i in range(6):
        pts.append((5 if i % 2 == 0 else -5, -13 + (i + 0.5) * 26 / 6.0))
    pts += [(0, 13), (0, 20)]
    return PL(pts) + labels(d, 14), [(0, -20, 'u'), (0, 20, 'd')], 14, 20


def sym_C_small(d):
    """畫圖頁用的小電容"""
    s = L(0, -20, 0, -3.5) + L(-10, -3.5, 10, -3.5, 'sb') + L(-10, 3.5, 10, 3.5, 'sb') + L(0, 3.5, 0, 20)
    return s + labels(d, 14), [(0, -20, 'u'), (0, 20, 'd')], 14, 20


def sym_L(d):
    p = 'M0,-24 ' + ' '.join('a6,6 0 0,1 0,12' for _ in range(4))
    s = L(0, -40, 0, -24) + '<path class="s" d="%s"/>' % p + L(0, 24, 0, 40)
    return s + labels(d), [(0, -40, 'u'), (0, 40, 'd')], 20, 40


def sym_D(d):
    s = (L(0, -40, 0, -10) + PL([(-12, -10), (12, -10), (0, 10)], closed=True) +
         L(-12, 10, 12, 10) + L(0, 10, 0, 40))
    return s + labels(d, 18), [(0, -40, 'u'), (0, 40, 'd')], 20, 40


def sym_V(d):
    s = L(0, -40, 0, -20) + CIR(0, 0, 20) + L(0, 20, 0, 40)
    v = d.value.lower()
    if re.search(r'\b(sin|pulse|pwl|exp|sffm|ac)\b', v) or 'sin(' in v or 'pulse(' in v:
        s += '<path class="s" d="M-9,0 q4.5,-9 9,0 t9,0"/>'
        s += T(0, -8, '+', 'middle', 'tp')
    else:
        s += T(0, -5, '+', 'middle', 'tp') + T(0, 14, '−', 'middle', 'tp')
    return s + labels(d, 25), [(0, -40, 'u'), (0, 40, 'd')], 22, 40


def sym_I(d):
    s = L(0, -40, 0, -20) + CIR(0, 0, 20) + L(0, 20, 0, 40)
    s += L(0, -12, 0, 10) + arrow_head(0, -12, 0, 12)
    return s + labels(d, 25), [(0, -40, 'u'), (0, 40, 'd')], 22, 40


SUFFIX = {'f': 1e-15, 'p': 1e-12, 'n': 1e-9, 'u': 1e-6, 'm': 1e-3, 'k': 1e3,
          'meg': 1e6, 'g': 1e9, 't': 1e12}


def spice_num(t):
    m = re.match(r'^([-+]?(?:\d+\.?\d*|\.\d+)(?:e[-+]?\d+)?)(meg|[fpnumkgt])?', t.strip(), re.I)
    if not m:
        return None
    return float(m.group(1)) * SUFFIX.get((m.group(2) or '').lower(), 1)


def is_opamp_e(d):
    """E 元件增益很大 (>=1000) 且輸出負端接地 -> 當作理想 op-amp 畫"""
    if d.kind != 'E' or not is_gnd(d.nodes[1]) or not d.value:
        return False
    g = spice_num(d.value.split()[0])
    return g is not None and abs(g) >= 1000


def sym_opamp(d):
    s = PL([(-30, -38), (-30, 38), (36, 0)], closed=True)
    s += L(-50, -15, -30, -15) + L(-50, 15, -30, 15) + L(36, 0, 50, 0)
    s += T(-24, -11, '−', 'start', 'tp') + T(-24, 19, '+', 'start', 'tp')
    if LABEL_SINK is not None:
        LABEL_SINK.append((0, -42, 'middle', NAME(0, 0, d.name, 'middle', 'tn', 'E') +
                           T(0, 94, 'A=' + d.value, 'middle', 'tv')))
    else:
        s += NAME(0, -42, d.name, 'middle', 'tn', 'E') + T(0, 52, 'A=' + d.value, 'middle', 'tv')
    # nodes: out+, out-(地), in+ (C+), in- (C-)
    return s, [(50, 0, 'r'), None, (-50, 15, 'l'), (-50, -15, 'l')], 50, 40


def sym_EG(d):
    if is_opamp_e(d):
        return sym_opamp(d)
    s = PL([(0, -20), (18, 0), (0, 20), (-18, 0)], closed=True)
    s += L(0, -40, 0, -20) + L(0, 20, 0, 40)
    s += L(-40, -15, -28, -15) + L(-40, 15, -28, 15)
    s += T(-30, -18, '+', 'middle', 'tv') + T(-30, 25, '−', 'middle', 'tv')
    if d.kind == 'E':
        s += T(0, -4, '+', 'middle', 'tp') + T(0, 12, '−', 'middle', 'tp')
    else:
        s += L(0, -10, 0, 8) + arrow_head(0, -10, 0, 11, 6)
    return s + labels(d, 22), [(0, -40, 'u'), (0, 40, 'd'), (-40, -15, 'l'), (-40, 15, 'l')], 40, 40


def sym_FH(d):
    s = PL([(0, -20), (18, 0), (0, 20), (-18, 0)], closed=True)
    s += L(0, -40, 0, -20) + L(0, 20, 0, 40)
    if d.kind == 'H':
        s += T(0, -4, '+', 'middle', 'tp') + T(0, 12, '−', 'middle', 'tp')
    else:
        s += L(0, -10, 0, 8) + arrow_head(0, -10, 0, 11, 6)
    return s + labels(d, 22), [(0, -40, 'u'), (0, 40, 'd')], 22, 40


def sym_M(d, rails=()):
    pmos = d.polarity == 'p'
    bub = pmos and BOOK != 'razavi'                      # Razavi: PMOS 不畫 gate 圓圈
    s = L(-40, 0, -8 if bub else -1, 0)                  # gate lead
    if bub:
        s += CIR(-4.5, 0, 3.5)
    s += L(-1, -20, -1, 20, 'sb')                        # gate plate
    s += L(5, -24, 5, 24, 'sb')                          # channel
    s += L(5, -20, 25, -20) + L(25, -20, 25, -40)         # top terminal
    s += L(5, 20, 25, 20) + L(25, 20, 25, 40)             # bottom terminal
    style = bulk_style(d, rails)
    if pmos:
        s += arrow_head(25, -20, 11, -20)                 # source(top) arrow in
        pins = [(25, 40, 'd'), (-40, 0, 'l'), (25, -40, 'u')]
    else:
        s += arrow_head(5, 20, 20, 20)                    # source(bottom) arrow out
        pins = [(25, -40, 'u'), (-40, 0, 'l'), (25, 40, 'd')]
    if style == 'tie':
        yy = -30 if pmos else 30
        s += L(5, 0, 33, 0) + L(33, 0, 33, yy) + L(33, yy, 25, yy)
        pins.append(None)                                 # bulk 不另外拉線
    elif style == 'line':
        s += L(5, 0, 40, 0)
        pins.append((40, 0, 'r'))
    else:
        pins.append(None)                                 # 3 端點: 不畫 bulk
    if style == 'none':
        s += labels(d, 32, 5, 'start')      # 名稱放在電晶體右側
    else:
        s += labels(d, -8, -36, 'end')
    return s, pins, 40, 40


def sym_Q(d):
    pnp = d.polarity == 'p'
    s = L(-40, 0, -10, 0) + L(-10, -18, -10, 18, 'sb')
    s += L(-10, -8, 20, -25) + L(20, -25, 20, -40)
    s += L(-10, 8, 20, 25) + L(20, 25, 20, 40)
    s += arrow_head(20, 25, -6, 10) if pnp else arrow_head(-10, 8, 18, 24)
    pins = [(20, -40, 'u'), (-40, 0, 'l'), (20, 40, 'd')]
    if len(d.nodes) == 4:
        s += L(-10, 0, 0, 0) + L(0, 0, 0, 0)
        s += L(20, 0, 40, 0, 's dash') + T(36, -4, 'S', 'middle', 'tv')
        pins.append((40, 0, 'r'))
    s += labels(d, -12, -30, 'end')
    return s, pins, 40, 40


def sym_J(d):
    p = d.polarity == 'p'
    s = L(-40, 0, -5, 0) + L(-5, -22, -5, 22, 'sb')
    s += arrow_head(-5, 0, -22, 0) if p else arrow_head(-40, 0, -7, 0)
    s += L(-5, -15, 20, -15) + L(20, -15, 20, -40)
    s += L(-5, 15, 20, 15) + L(20, 15, 20, 40)
    s += labels(d, -10, -30, 'end')
    return s, [(20, -40, 'u'), (-40, 0, 'l'), (20, 40, 'd')], 40, 40


PIN_PITCH = 20


def x_sides(n):
    nl = (n + 1) // 2
    return nl, n - nl


OUT_PIN_RE = re.compile(r'^(v?out\w*|o\d*|y\d*|z\d*|q|qb|qn|q_b|qbar|so|co|cout|sum|s)$', re.I)


def sym_X(d):
    """subckt 方塊: 輸入在左、輸出在右、VDD 在上、VSS 在下"""
    n = len(d.nodes)
    side = []
    for pin, net in zip(d.pins, d.nodes):
        if is_vdd(pin) or is_vdd(net):
            side.append('u')
        elif is_gnd(pin) or is_gnd(net):
            side.append('d')
        elif OUT_PIN_RE.match(pin):
            side.append('r')
        else:
            side.append('l')
    if 'r' not in side:                 # 認不出輸出: 訊號 pin 對半分
        sig = [k for k in range(n) if side[k] == 'l']
        for k in sig[(len(sig) + 1) // 2:]:
            side[k] = 'r'
    cnt = {k: side.count(k) for k in 'lrud'}
    rows = max(cnt['l'], cnt['r'], 1)
    hh = rows * PIN_PITCH / 2.0 + 10
    ud = [len(shorten(d.pins[k], 9)) for k in range(n) if side[k] in 'ud']
    upitch = max(24, 6.2 * max(ud) + 10) if ud else 24
    hw = max(40, 15 + upitch / 2.0 * max(cnt['u'], cnt['d']))
    s = '<rect class="s box" x="%g" y="%g" width="%g" height="%g"/>' % (-hw, -hh, 2 * hw, 2 * hh)
    s += T(hw + 4, -hh - 4, d.name, 'start', 'tn')
    s += T(hw + 4, hh + 12, shorten(d.sub, 12), 'start', 'tv')
    pins = []
    idx = {k: 0 for k in 'lrud'}
    for k in range(n):
        sd = side[k]
        m = idx[sd]
        idx[sd] += 1
        name = shorten(d.pins[k], 9)
        if sd in 'lr':
            y = -hh + 10 + PIN_PITCH * (m + 0.5) + (rows - cnt[sd]) * PIN_PITCH / 2.0
            x = -hw if sd == 'l' else hw
            pins.append((x, y, sd))
            s += T(x + (4 if sd == 'l' else -4), y + 3.5, name, 'start' if sd == 'l' else 'end', 'tpin')
        else:
            tot = cnt[sd]
            x = (m - (tot - 1) / 2.0) * upitch
            y = -hh if sd == 'u' else hh
            pins.append((x, y, sd))
            s += T(x, y + (11 if sd == 'u' else -4), name, 'middle', 'tpin')
    return s, pins, hw, hh


SYMBOL_FUNCS = {'R': sym_R, 'C': sym_C, 'L': sym_L, 'D': sym_D, 'V': sym_V, 'I': sym_I,
                'E': sym_EG, 'G': sym_EG, 'F': sym_FH, 'H': sym_FH,
                'M': sym_M, 'Q': sym_Q, 'J': sym_J, 'X': sym_X}


# ---------------------------------------------------------------------------
# 擺放 (simulated annealing on grid)
# ---------------------------------------------------------------------------
STUB = 15


def place(circ, syms, cw, ch, seed=1):
    devs = circ.devices
    n = len(devs)
    if n == 0:
        return {}, 1, 1
    cols = max(1, int(math.ceil(math.sqrt(n * 1.5))))
    rows = max(1, int(math.ceil(n / float(cols))) + 1)
    rnd = random.Random(seed)

    # 每個 net 的成員: (device index, stub dx, stub dy)
    nets = {}
    net_dirs = {}
    pwr_pref = [0.0] * n
    for i, d in enumerate(devs):
        _, pins, _, _ = syms[i]
        if d.kind == 'M':               # CMOS 課本排法: PMOS 在上, NMOS 在下
            pwr_pref[i] += -1.5 if d.polarity == 'p' else 1.5
        for net, p in zip(d.nodes, pins):
            if p is None:
                continue
            if is_power(net):
                if is_vdd(net):
                    pwr_pref[i] -= 1
                else:
                    pwr_pref[i] += 1
                continue
            dx, dy = DIRS[p[2]]
            nets.setdefault(net, []).append((i, p[0] + dx * STUB, p[1] + dy * STUB))
            net_dirs.setdefault(net, []).append((i, p[2]))
    nets = {k: v for k, v in nets.items() if len(v) >= 2}
    # 串接 (stack): 某元件的下方 pin 接另一元件的上方 pin -> 希望上下對齊
    # 2-pin net (如 NAND 的 NMOS 串聯) 權重大, 3-pin net 權重小
    stack_pairs = {}
    for k, v in net_dirs.items():
        if k not in nets or len(v) > 3:
            continue
        w = 1.5 if len(v) == 2 else 0.5
        ups = [i for (i, dr) in v if dr == 'd']      # 用下方 pin 接 -> 在上面
        lows = [i for (i, dr) in v if dr == 'u']     # 用上方 pin 接 -> 在下面
        stack_pairs[k] = [(u, l, w) for u in ups for l in lows if u != l]
    dev_nets = [[] for _ in range(n)]
    for k, v in nets.items():
        for (i, _, _) in v:
            if k not in dev_nets[i]:
                dev_nets[i].append(k)

    cells = [(c, r) for r in range(rows) for c in range(cols)]
    rnd.shuffle(cells)
    pos = cells[:n]
    occ = {p: i for i, p in enumerate(pos)}

    def net_cost(k):
        xs, ys = [], []
        for (i, dx, dy) in nets[k]:
            c, r = pos[i]
            xs.append(c * cw + dx)
            ys.append(r * ch + dy)
        c = (max(xs) - min(xs)) + (max(ys) - min(ys))
        for (u, l, w) in stack_pairs.get(k, ()):
            (cu, ru), (cl, rl) = pos[u], pos[l]
            c += w * (abs(cu - cl) * cw + abs(rl - ru - 1) * ch)
        return c

    def dev_cost(i):
        # VDD 往上, GND 往下
        r = pos[i][1]
        return pwr_pref[i] * (r - (rows - 1) / 2.0) * -ch * 0.6

    ncost = {k: net_cost(k) for k in nets}
    total = sum(ncost.values()) + sum(dev_cost(i) for i in range(n))

    iters = min(150000, 1500 * n + 2000)
    temp = cw * 2.0
    alpha = (0.01 / 2.0) ** (1.0 / iters)
    for _ in range(iters):
        i = rnd.randrange(n)
        target = (rnd.randrange(cols), rnd.randrange(rows))
        if target == pos[i]:
            continue
        j = occ.get(target)
        old_i = pos[i]
        aff = set(dev_nets[i])
        if j is not None:
            aff.update(dev_nets[j])
        before = sum(ncost[k] for k in aff) + dev_cost(i) + (dev_cost(j) if j is not None else 0)
        # apply
        pos[i] = target
        if j is not None:
            pos[j] = old_i
        newc = {k: net_cost(k) for k in aff}
        after = sum(newc.values()) + dev_cost(i) + (dev_cost(j) if j is not None else 0)
        delta = after - before
        if delta <= 0 or rnd.random() < math.exp(-delta / max(temp, 1e-9)):
            ncost.update(newc)
            del occ[old_i]
            occ[target] = i
            if j is not None:
                occ[old_i] = j
            total += delta
        else:
            pos[i] = old_i
            if j is not None:
                pos[j] = target
        temp *= alpha

    # 壓縮空的行列
    used_c = sorted(set(p[0] for p in pos))
    used_r = sorted(set(p[1] for p in pos))
    mc = {c: k for k, c in enumerate(used_c)}
    mr = {r: k for k, r in enumerate(used_r)}
    pos = [(mc[c], mr[r]) for (c, r) in pos]
    return {i: pos[i] for i in range(n)}, len(used_c), len(used_r)


# ---------------------------------------------------------------------------
# 繞線 & 繪圖
# ---------------------------------------------------------------------------
COLOR_PALETTE = ['#1f6feb', '#d1242f', '#1a7f37', '#8250df', '#bf8700', '#0a7e8c',
           '#cf222e', '#6e40c9', '#953800', '#116329', '#0550ae', '#a40e26']
PALETTE = ['#111'] * len(COLOR_PALETTE)   # 課本風格: 黑白; --color 改成彩色


def seg_hits_box(x1, y1, x2, y2, box):
    bx1, by1, bx2, by2 = box
    if x1 == x2:
        lo, hi = min(y1, y2), max(y1, y2)
        return bx1 < x1 < bx2 and lo < by2 and hi > by1
    lo, hi = min(x1, x2), max(x1, x2)
    return by1 < y1 < by2 and lo < bx2 and hi > bx1


def seg_overlap(s1, s2):
    """兩條水平/垂直線段是否共線重疊 (長度 > 0)"""
    ax1, ay1, ax2, ay2 = s1
    bx1, by1, bx2, by2 = s2
    if ay1 == ay2 == by1 == by2:
        return min(max(ax1, ax2), max(bx1, bx2)) - max(min(ax1, ax2), min(bx1, bx2)) > 0.5
    if ax1 == ax2 == bx1 == bx2:
        return min(max(ay1, ay2), max(by1, by2)) - max(min(ay1, ay2), min(by1, by2)) > 0.5
    return False


def seg_through_point(s, p):
    x1, y1, x2, y2 = s
    px, py = p
    if x1 == x2 == px:
        return min(y1, y2) < py < max(y1, y2)
    if y1 == y2 == py:
        return min(x1, x2) < px < max(x1, x2)
    return False


def best_route(p1, p2, boxes, used, net, chan_x, chan_y, pin_pts=()):
    """候選: 兩種 L 形 + 經過格子間通道的 Z 形; 選穿過元件最少、與他 net 重疊最少、最短的"""
    (x1, y1), (x2, y2) = p1, p2
    cands = [[(x1, y1), (x2, y1), (x2, y2)], [(x1, y1), (x1, y2), (x2, y2)]]
    for off in (0, -14, 14, -28, 28):          # 通道內多條平行走線
        for xc in chan_x:
            cands.append([(x1, y1), (xc + off, y1), (xc + off, y2), (x2, y2)])
        for yc in chan_y:
            cands.append([(x1, y1), (x1, yc + off), (x2, yc + off), (x2, y2)])
    others = [u[1:] for u in used if u[0] != net]
    best = None
    for c in cands:
        # 去掉零長度段
        path = [c[0]]
        for q in c[1:]:
            if q != path[-1]:
                path.append(q)
        segs = [(path[k][0], path[k][1], path[k + 1][0], path[k + 1][1])
                for k in range(len(path) - 1)]
        hits = sum(seg_hits_box(*sg, box=bx) for sg in segs for bx in boxes)
        ovl = sum(seg_overlap(sg, o) for sg in segs for o in others)
        ovl += sum(seg_through_point(sg, q[1:]) for sg in segs for q in pin_pts if q[0] != net)
        length = sum(abs(s[2] - s[0]) + abs(s[3] - s[1]) for s in segs)
        cost = hits * 10000 + ovl * 8000 + length + 15 * len(segs)
        if best is None or cost < best[0]:
            best = (cost, path)
    return best[1]


def pwr_name(net):
    return net if net == '0' else net.upper()


def pwr_label(net):
    """V_DD 這類標籤的內容"""
    if is_vdd(net):
        return sub_name(net, 'pwr')
    return html.escape(pwr_name(net))


def power_symbol(x, y, dirc, net):
    """課本畫法: 電源 = 箭頭 + V_DD; 地 = 三橫線接地符號 (vss/gnd 不標字)"""
    dx, dy = DIRS[dirc]
    px, py = -dy, dx
    s = ''
    if is_gnd(net):
        ex, ey = x + dx * 8, y + dy * 8
        s += L(x, y, ex, ey, 'w pw')
        for k, half in enumerate((10, 6.5, 3)):
            cx, cy = ex + dx * k * 4, ey + dy * k * 4
            s += L(cx - px * half, cy - py * half, cx + px * half, cy + py * half, 'w pw')
        if net.lower() not in ('0', 'gnd', 'gnd!', 'vss', 'vss!', 'ground') and not GND_RE.match(net):
            s += T(ex + 14 if dx == 0 else ex + dx * 4, ey + dy * 8 + 4 if dx == 0 else ey + 22,
                   pwr_name(net), 'start' if dx == 0 else 'middle', 'tpw')
        return s
    lab = pwr_label(net)
    if BOOK == 'razavi':            # Razavi: 短線 + 粗橫槓, V_DD 標在槓的右上
        bx, by = x + dx * 10, y + dy * 10
        s += L(x, y, bx, by, 'w pw') + L(bx - px * 11, by - py * 11, bx + px * 11, by + py * 11, 'w pwb')
        if dx == 0:
            lx, ly, anc = bx + 13, by - 3 if dy < 0 else by + 15, 'start'
        else:
            lx, ly, anc = bx + dx * 5, by + 18, 'start' if dx > 0 else 'end'
        return s + '<text class="tpw" x="%g" y="%g" text-anchor="%s">%s</text>' % (lx, ly, anc, lab)
    tx_, ty_ = x + dx * 18, y + dy * 18
    s += L(x, y, tx_, ty_, 'w pw') + arrow_head(x, y, tx_, ty_, 8)
    if dx == 0:
        lx, ly, anc = tx_, ty_ - 8 if dy < 0 else ty_ + 16, 'middle'
    else:
        lx, ly, anc = tx_ + dx * 5, ty_ + 4, 'start' if dx > 0 else 'end'
    return s + '<text class="tpw" x="%g" y="%g" text-anchor="%s">%s</text>' % (lx, ly, anc, lab)


# ---------------------------------------------------------------------------
# 樣板: 辨識常見電路拓撲, 用教科書標準畫法
# ---------------------------------------------------------------------------
USE_TEMPLATES = True


def _ch(d):
    """MOS 的 channel 端點 (drain, source)"""
    return {d.nodes[0], d.nodes[2]}


def match_sram6t(circ):
    """辨識 6T SRAM cell: 2 PMOS pull-up + 2 NMOS pull-down (交叉耦合) + 2 NMOS access"""
    ms = [d for d in circ.devices if d.kind == 'M']
    if len(ms) != 6 or len(circ.devices) != 6:
        return None
    P = [d for d in ms if d.polarity == 'p']
    N = [d for d in ms if d.polarity == 'n']
    if len(P) != 2 or len(N) != 4:
        return None
    common = _ch(P[0]) & _ch(P[1])
    if len(common) != 1:
        return None
    vdd = common.pop()
    outs = []
    for p in P:
        o = _ch(p) - {vdd}
        if len(o) != 1:
            return None
        outs.append(o.pop())
    o1, o2 = outs
    if o1 == o2 or P[0].nodes[1] != o2 or P[1].nodes[1] != o1:
        return None
    sides, vss_set, wl_set = [], set(), set()
    for o, other, p in ((o1, o2, P[0]), (o2, o1, P[1])):
        pd = [n for n in N if o in _ch(n) and n.nodes[1] == other]
        ac = [n for n in N if o in _ch(n) and n.nodes[1] not in (o1, o2)]
        if len(pd) != 1 or len(ac) != 1:
            return None
        pd, ac = pd[0], ac[0]
        vs = _ch(pd) - {o}
        bl = _ch(ac) - {o}
        if len(vs) != 1 or len(bl) != 1:
            return None
        vss_set |= vs
        wl_set.add(ac.nodes[1])
        sides.append({'p': p, 'n': pd, 'a': ac, 'out': o, 'bl': bl.pop()})
    if len(vss_set) != 1 or len(wl_set) != 1 or sides[0]['bl'] == sides[1]['bl']:
        return None
    # 依 port 順序決定左右 (先出現的 bitline 放左邊)
    def port_idx(net):
        return circ.ports.index(net) if net in circ.ports else 999
    sides.sort(key=lambda s: port_idx(s['bl']))
    return {'vdd': vdd, 'vss': vss_set.pop(), 'wl': wl_set.pop(), 'sides': sides}


def tmos(pmos, tie, bulk=True):
    """不含文字的 MOS 幾何 (local 座標, 與 sym_M 相同 pin 位置); bulk=False 不畫 bulk"""
    bub = pmos and BOOK != 'razavi'
    s = L(-40, 0, -8 if bub else -1, 0)
    if bub:
        s += CIR(-4.5, 0, 3.5)
    s += L(-1, -20, -1, 20, 'sb') + L(5, -24, 5, 24, 'sb')
    s += L(5, -20, 25, -20) + L(25, -20, 25, -40) + L(5, 20, 25, 20) + L(25, 20, 25, 40)
    s += arrow_head(25, -20, 11, -20) if pmos else arrow_head(5, 20, 20, 20)
    if tie:
        yy = -30 if pmos else 30
        s += L(5, 0, 33, 0) + L(33, 0, 33, yy) + L(33, yy, 25, yy)
    elif bulk:
        s += L(5, 0, 40, 0)
    return s


def xf(pt, cx, cy, sx=1, rot=0):
    """local -> global: 先 rotate(rot), 再水平鏡像 sx, 再平移"""
    x, y = pt
    if rot == 90:
        x, y = -y, x
    elif rot == 270:
        x, y = y, -x
    return cx + sx * x, cy + y


def place_mos(d, cx, cy, sx=1, rot=0, rails=()):
    """回傳 (svg, pins{D,G,S,B}, bulk_style)"""
    if EDIT_REC is not None:
        EDIT_REC[d.name] = (cx, cy, sx, rot, tuple(rails))
    pmos = d.polarity == 'p'
    tie = bulk_style(d, rails)
    g = '<g transform="translate(%g,%g) scale(%g,1) rotate(%g)">%s</g>' % (
        cx, cy, sx, rot, tmos(pmos, tie == 'tie', bulk=tie == 'line'))
    top, bot = (25, -40), (25, 40)
    pins = {'G': xf((-40, 0), cx, cy, sx, rot), 'B': xf((40, 0), cx, cy, sx, rot)}
    if pmos:
        pins['S'], pins['D'] = xf(top, cx, cy, sx, rot), xf(bot, cx, cy, sx, rot)
    else:
        pins['D'], pins['S'] = xf(top, cx, cy, sx, rot), xf(bot, cx, cy, sx, rot)
    return g, pins, tie


def dev_text(d, x, y, anchor):
    out = NAME(x, y, d.name, anchor, 'tn', d.kind)
    if d.model and (SHOW_WL or d.kind not in 'MQJD'):
        out += T(x, y + 12, d.model, anchor, 'tv')
    if d.value and (SHOW_WL or d.kind != 'M'):
        out += T(x, y + 23, d.value, anchor, 'tv')
    return out


def render_sram6t(circ, m):
    W, H = 760, 590
    VDD_Y, GND_Y, WL_Y, OUT_Y = 120, 470, 60, 290
    PY, NY = 190, 390
    BLX = {0: 70, 1: 690}
    INV_CX = {0: 300, 1: 460}          # 反相器中心
    ACC_CX = {0: 165, 1: 595}          # access 電晶體中心
    body, wires, marks = [], [], []
    ncol = {}

    def wire(pts, net, cls='w'):
        col = ncol.setdefault(net, PALETTE[len(ncol) % len(PALETTE)])
        wires.append('<polyline class="%s" style="stroke:%s" points="%s"/>' %
                     (cls, col, ' '.join('%g,%g' % p for p in pts)))

    def dot(x, y, net):
        marks.append('<circle cx="%g" cy="%g" r="3.2" fill="%s"/>' % (x, y, ncol.get(net, '#222')))

    def netlbl(x, y, net, anchor='middle'):
        col = ncol.get(net, '#222')
        isport = net in circ.ports
        marks.append(T(x, y, net, anchor, 'tport' if isport else 'tnode'))

    sides = m['sides']
    for k in (0, 1):
        ncol[sides[k]['out']] = PALETTE[k + 1]
    ncol[sides[0]['bl']] = PALETTE[0]
    ncol[sides[1]['bl']] = PALETTE[3]
    ncol[m['wl']] = PALETTE[4]

    # 電源 / 地 rail
    wires.append(L(240, VDD_Y, 520, VDD_Y, 'w pw2'))
    marks.append('<text class="tpw" x="528" y="%g">%s</text>' % (VDD_Y + 5, pwr_label(m['vdd'])))
    wires.append(L(240, GND_Y, 520, GND_Y, 'w pw'))
    wires.append(power_symbol(380, GND_Y, 'd', m['vss']))
    if m['vss'].lower() in ('0', 'gnd', 'gnd!'):
        marks.append(T(528, GND_Y + 4, pwr_name(m['vss']), 'start', 'tpw'))

    # WL
    wire([(40, WL_Y), (720, WL_Y)], m['wl'])
    netlbl(44, WL_Y - 8, m['wl'], 'start')

    gate_x = {}
    out_x = {}
    for k, s in enumerate(sides):
        sx = -1 if k == 0 else 1       # 左邊反相器鏡像: gate 朝中間
        cx = INV_CX[k]
        rails = (m['vdd'], m['vss'])
        gp, pp, stp = place_mos(s['p'], cx, PY, sx, rails=rails)
        gn, pn, stn = place_mos(s['n'], cx, NY, sx, rails=rails)
        body += [gp, gn]
        ox, gx = pp['D'][0], pp['G'][0]
        out_x[k], gate_x[k] = ox, gx
        wires.append(L(pp['S'][0], VDD_Y, pp['S'][0], pp['S'][1], 'w pw'))
        wires.append(L(pn['S'][0], pn['S'][1], pn['S'][0], GND_Y, 'w pw'))
        # 汲極相連 = 輸出節點
        wire([pp['D'], pn['D']], s['out'])
        # 兩個 gate 相連
        wire([pp['G'], pn['G']], sides[1 - k]['out'])
        # 元件文字 (外側)
        tx = ox - 14 if k == 0 else ox + 14
        anc = 'end' if k == 0 else 'start'
        body.append(dev_text(s['p'], tx, PY - 26, anc))
        body.append(dev_text(s['n'], tx, NY - 26, anc))
        for dv, pins, st in ((s['p'], pp, stp), (s['n'], pn, stn)):
            if st == 'line':                     # bulk 接訊號 net: 標 bulk net
                bx, by = pins['B']
                marks.append(T(bx + (4 if sx > 0 else -4), by - 4, dv.nodes[3],
                               'start' if sx > 0 else 'end', 'tpw'))

        # access 電晶體: 水平放, gate 朝上接 WL, bitline 在外側
        a = s['a']
        acx, acy = ACC_CX[k], OUT_Y - 25
        bl_is_drain = a.nodes[0] == s['bl']
        # rotate 後 source 在左, drain 在右; 依需要鏡像讓 bitline 在外側
        if k == 0:
            asx = -1 if bl_is_drain else 1
        else:
            asx = 1 if bl_is_drain else -1
        ga, pa, ast = place_mos(a, acx, acy, asx, 90, rails=rails)
        atie = ast != 'line'
        body.append(ga)
        bl_pin = pa['D'] if bl_is_drain else pa['S']
        in_pin = pa['S'] if bl_is_drain else pa['D']
        wire([pa['G'], (acx, WL_Y)], m['wl'])
        dot(acx, WL_Y, m['wl'])
        if not atie:
            bx, by = pa['B']
            if is_power(a.nodes[3]) or a.nodes[3] == m['vss']:
                wires.append(power_symbol(bx, by, 'd', a.nodes[3] if is_power(a.nodes[3]) else 'gnd'))
                if not is_power(a.nodes[3]):
                    marks.append(T(bx + 13, by + 9, a.nodes[3], 'start', 'tpw'))
            else:
                marks.append(T(bx, by + 12, a.nodes[3], 'middle', 'tpw'))
        tx = acx - 14 if k == 0 else acx + 14
        body.append(dev_text(a, tx, acy - 48, 'end' if k == 0 else 'start'))
        # access <-> 儲存節點
        wire([in_pin, (ox, OUT_Y)], s['out'])
        dot(ox, OUT_Y, s['out'])
        # access <-> bitline
        bx = BLX[k]
        wire([bl_pin, (bx, OUT_Y)], s['bl'])
        dot(bx, OUT_Y, s['bl'])
        wire([(bx, 30), (bx, 530)], s['bl'], 'w wb')
        netlbl(bx, 548, s['bl'])
        netlbl((ox + in_pin[0]) / 2.0, OUT_Y - 8, s['out'])

    # 交叉耦合: 左輸出 -> 右 gate (y=250), 右輸出 -> 左 gate (y=330)
    o0, o1 = sides[0]['out'], sides[1]['out']
    wire([(out_x[0], 250), (gate_x[1], 250)], o0)
    dot(out_x[0], 250, o0)
    dot(gate_x[1], 250, o0)
    wire([(out_x[1], 330), (gate_x[0], 330)], o1)
    dot(out_x[1], 330, o1)
    dot(gate_x[0], 330, o1)

    title = '.subckt %s %s   [6T SRAM cell]' % (circ.name, ' '.join(circ.ports)) \
        if circ.name != 'TOP' else 'TOP   [6T SRAM cell]'
    svg = ['<svg xmlns="http://www.w3.org/2000/svg" width="%d" height="%d" viewBox="0 0 %d %d" '
           'font-family="Helvetica, Arial, sans-serif">' % (W, H + 30, W, H + 30),
           '<style>%s .wb{stroke-width:2.4}</style>' % svg_css(),
           '<rect width="100%" height="100%" fill="white"/>',
           T(12, 22, title, 'start', 'ttl'),
           '<g transform="translate(0,30)">']
    svg += wires + body + marks
    svg.append('</g></svg>')
    return '\n'.join(svg)


def match_tgate(circ):
    """傳輸閘: 一顆 NMOS + 一顆 PMOS, channel 接同樣兩個 net, gate 不同"""
    ms = circ.devices
    if len(ms) != 2 or any(d.kind != 'M' for d in ms):
        return None
    n = [d for d in ms if d.polarity == 'n']
    p = [d for d in ms if d.polarity == 'p']
    if len(n) != 1 or len(p) != 1 or _ch(n[0]) != _ch(p[0]) or len(_ch(n[0])) != 2:
        return None
    if n[0].nodes[1] == p[0].nodes[1]:
        return None
    a, b = sorted(_ch(n[0]), key=lambda x: circ.ports.index(x) if x in circ.ports else 999)
    return {'n': n[0], 'p': p[0], 'a': a, 'b': b}


def render_tgate(circ, m):
    W, H = 520, 340
    CX, PCY, NCY = 260, 130, 250
    body, wires, marks = [], [], []
    cols = {m['a']: PALETTE[0], m['b']: PALETTE[1]}

    def w(pts, net):
        wires.append('<polyline class="w" style="stroke:%s" points="%s"/>' %
                     (cols.get(net, '#222'), ' '.join('%g,%g' % q for q in pts)))

    def put(d, cy, rot):
        # 選鏡像讓 a 在左邊
        for sx in (1, -1):
            g, pins, tie = place_mos(d, CX, cy, sx, rot)
            left = pins['D'] if pins['D'][0] < CX else pins['S']
            lnet = d.nodes[0] if left is pins['D'] else d.nodes[2]
            if lnet == m['a']:
                return g, pins, tie
        return place_mos(d, CX, cy, 1, rot)

    for d, cy, rot, gdy in ((m['p'], PCY, 90, -1), (m['n'], NCY, 270, 1)):
        g, pins, tie = put(d, cy, rot)
        body.append(g)
        L_, R_ = sorted((pins['D'], pins['S']), key=lambda q: q[0])
        w([L_, (CX - 90, L_[1])], m['a'])
        w([R_, (CX + 90, R_[1])], m['b'])
        gx, gy = pins['G']
        gnet = d.nodes[1]
        wires.append(L(gx, gy, gx, gy + gdy * 20, 'w pw'))
        marks.append(T(gx, gy + gdy * 28 + (8 if gdy > 0 else 0), gnet, 'middle', 'tnet',
                       ' style="fill:#333;font-weight:bold;font-size:12px"'))
        if tie == 'line':
            bx, by = pins['B']
            marks.append(T(bx + 6, by + (4 if gdy < 0 else 0), d.nodes[3], 'start', 'tpw'))
        tx = CX + 50
        body.append(dev_text(d, tx, cy - 8 if gdy < 0 else cy + 6, 'start'))
    for x, net, anc, lx in ((CX - 90, m['a'], 'end', 60), (CX + 90, m['b'], 'start', W - 60)):
        w([(x, PCY + 25), (x, NCY - 25)], net)
        w([(x, (PCY + NCY) / 2.0), (lx, (PCY + NCY) / 2.0)], net)
        marks.append('<circle cx="%g" cy="%g" r="3.2" fill="%s"/>' % (x, (PCY + NCY) / 2.0, cols[net]))
        marks.append('<circle cx="%g" cy="%g" r="4.5" fill="white" stroke="#111" stroke-width="1.6"/>'
                     % (lx, (PCY + NCY) / 2.0))
        marks.append(T(lx + (-10 if anc == 'end' else 10), (PCY + NCY) / 2.0 + 4.5, net, anc, 'tport'))
    title = '.subckt %s %s   [transmission gate]' % (circ.name, ' '.join(circ.ports)) \
        if circ.name != 'TOP' else 'TOP   [transmission gate]'
    svg = ['<svg xmlns="http://www.w3.org/2000/svg" width="%d" height="%d" viewBox="0 0 %d %d" '
           'font-family="Helvetica, Arial, sans-serif">' % (W, H + 30, W, H + 30),
           '<style>%s</style>' % svg_css(), '<rect width="100%" height="100%" fill="white"/>',
           T(12, 22, title, 'start', 'ttl'), '<g transform="translate(0,30)">']
    svg += wires + body + marks
    svg.append('</g></svg>')
    return '\n'.join(svg)


# ---- 靜態 CMOS 邏輯閘 (INV / NAND / NOR / AOI / OAI ...) -------------------
def _components(devs, blocked):
    """以 channel 節點相連 (blocked 節點不算) 分群"""
    comps, left = [], list(devs)
    while left:
        grp = [left.pop(0)]
        nodes = set(_ch(grp[0])) - blocked
        changed = True
        while changed:
            changed = False
            for d in list(left):
                if _ch(d) & nodes:
                    grp.append(d)
                    left.remove(d)
                    nodes |= _ch(d) - blocked
                    changed = True
        comps.append(grp)
    return comps


def sp_decompose(devs, top, bot):
    """把 top..bot 之間的電晶體網路拆成 series/parallel 樹; 失敗 (bridge 等) 回傳 None"""
    if not devs:
        return None
    if len(devs) == 1:
        return ('leaf', devs[0]) if _ch(devs[0]) == {top, bot} else None
    comps = _components(devs, {top, bot})
    if len(comps) > 1:
        kids = [sp_decompose(c, top, bot) for c in comps]
        if any(k is None for k in kids):
            return None
        kids.sort(key=lambda k: sp_expr(k))
        return ('par', kids)
    internal = sorted(set(n for d in devs for n in _ch(d)) - {top, bot})
    for n in internal:
        # 從 top 出發, 不經過 n / bot 能到的元件
        A, front = [], {top}
        changed = True
        while changed:
            changed = False
            for d in devs:
                if d not in A and _ch(d) & front:
                    A.append(d)
                    front |= _ch(d) - {n, bot}
                    changed = True
        B = [d for d in devs if d not in A]
        if not A or not B or any(bot in _ch(d) for d in A) or any(top in _ch(d) for d in B):
            continue
        a, b = sp_decompose(A, top, n), sp_decompose(B, n, bot)
        if a and b:
            kids = []
            for k in (a, b):
                kids += k[1] if k[0] == 'ser' else [k]
            return ('ser', kids)
    return None


def sp_expr(node, ctx=None, compact=False):
    """series=AND(·), parallel=OR(+); compact: 單字母變數直接相連 (AB)"""
    k = node[0]
    if k == 'leaf':
        return node[1].nodes[1]
    if k == 'ser':
        parts = [sp_expr(c, 'ser', compact) for c in node[1]]
        joiner = '' if compact and all(len(x) == 1 or x.startswith('(') for x in parts) else '·'
        return joiner.join(parts)
    e = ' + '.join(sp_expr(c, 'par', compact) for c in node[1])
    return '(%s)' % e if ctx == 'ser' else e


def sp_size(node):
    if node[0] == 'leaf':
        return 1, 1
    sz = [sp_size(c) for c in node[1]]
    if node[0] == 'ser':
        return max(w for w, h in sz), sum(h for w, h in sz)
    return sum(w for w, h in sz), max(h for w, h in sz)


def match_cmos_gate(circ):
    ds = circ.devices
    if not ds or any(d.kind != 'M' for d in ds):
        return None
    P = [d for d in ds if d.polarity == 'p']
    N = [d for d in ds if d.polarity == 'n']
    if not P or not N:
        return None
    pn = set(n for d in P for n in _ch(d))
    nn = set(n for d in N for n in _ch(d))
    vdds = [n for n in pn if is_vdd(n)]
    vsss = [n for n in nn if is_gnd(n)]
    outs = [n for n in pn & nn if not is_power(n)]
    if len(vdds) != 1 or len(vsss) != 1 or len(outs) != 1:
        return None
    vdd, vss, out = vdds[0], vsss[0], outs[0]
    pun, pdn = sp_decompose(P, vdd, out), sp_decompose(N, out, vss)
    if not pun or not pdn:
        return None
    return {'vdd': vdd, 'vss': vss, 'out': out, 'pun': pun, 'pdn': pdn}


UW, UH = 150, 110


def render_cmos_gate(circ, m):
    wires, body, marks = [], [], []
    gate_col = {}

    def gcol(net):
        return gate_col.setdefault(net, PALETTE[len(gate_col) % len(PALETTE)])

    leaf_out = {}
    gates = []          # 每個 gate 的輸入: 最後再決定各自標示或 PMOS/NMOS 上下相連

    def lay(node, x0, y0, rail, out):
        """畫 node 在 (x0,y0) 起的格子; 回傳 (top_x, bot_x, tops, bots)"""
        k = node[0]
        if k == 'leaf':
            d = node[1]
            pmos = d.polarity == 'p'
            cx, cy = x0 + 70, y0 + UH / 2.0
            st = bulk_style(d, (rail,))
            out.append('<g transform="translate(%g,%g)">%s</g>' %
                       (cx, cy, tmos(pmos, st == 'tie', bulk=st == 'line')))
            if st == 'line':
                out.append(T(cx + 44, cy + 4, d.nodes[3], 'start', 'tpw'))
            x = cx + 25
            out.append(L(x, y0, x, cy - 40))
            out.append(L(x, cy + 40, x, y0 + UH))
            g = d.nodes[1]
            # 課本畫法: 每個 gate 各自一個輸入端點  A o—|
            out.append(L(cx - 40, cy, cx - 52, cy))
            gates.append({'net': g, 'x': cx - 52, 'y': cy, 'p': pmos, 'out': out})
            out.append(NAME(x + 8, cy + 5, d.name, 'start', 'tn', 'M'))
            if EDIT_REC is not None:
                EDIT_REC[d.name] = [cx, cy, 1, 0, (rail,)]
                leaf_out[d.name] = out
            if d.value and SHOW_WL:
                out.append(T(x + 8, cy + 9, d.value, 'start', 'tv'))
            return x, x, [x], [x]
        if k == 'ser':
            y, prev, first, ftops, lbots = y0, None, None, None, None
            for c in node[1]:
                t, b, tops_c, bots_c = lay(c, x0, y, rail, out)
                if prev is not None and prev != t:
                    out.append(L(prev, y, t, y))
                if first is None:
                    first, ftops = t, tops_c
                prev, lbots = b, bots_c
                y += sp_size(c)[1] * UH
            return first, prev, ftops, lbots
        # parallel
        H = sp_size(node)[1] * UH
        x, tops, bots = x0, [], []
        for c in node[1]:
            t, b, _, _ = lay(c, x, y0, rail, out)
            hc = sp_size(c)[1] * UH
            if hc < H:
                out.append(L(b, y0 + hc, b, y0 + H))
            tops.append(t)
            bots.append(b)
            x += sp_size(c)[0] * UW
        out.append(('BAR', min(tops), max(tops), y0))
        out.append(('BAR', min(bots), max(bots), y0 + H))
        return (min(tops) + max(tops)) / 2.0, (min(bots) + max(bots)) / 2.0, tops, bots

    def flush(items, skip_y):
        res = []
        for it in items:
            if isinstance(it, tuple):
                _, xa, xb, y = it
                if y in skip_y or xa == xb:
                    continue
                res.append(L(xa, y, xb, y))
            else:
                res.append(it)
        return res

    top_y = 60
    wp, hp = sp_size(m['pun'])
    wn, hn = sp_size(m['pdn'])
    out_y = top_y + hp * UH
    bot_y = out_y + hn * UH
    pu, pd = [], []
    pt, pb, ptops, pbots = lay(m['pun'], 0, top_y, m['vdd'], pu)
    nt, nb, ntops, nbots = lay(m['pdn'], 0, out_y, m['vss'], pd)
    dx = pb - nt                               # PDN 對齊到 PUN 的輸出點
    if EDIT_REC is not None:                   # 編輯模式: PDN 的元件也要加上平移量
        for nm, o in leaf_out.items():
            if o is pd:
                EDIT_REC[nm][0] += dx
    for gi in gates:                           # (要在 flush 之前判斷: flush 會產生新 list)
        if gi['out'] is pd:
            gi['x'] += dx
    pu = flush(pu, {top_y})                    # 最上層並聯: 每支各自接 Vdd, 不畫橫桿
    pd = flush(pd, {bot_y})
    body += pu
    body.append('<g transform="translate(%g,0)">%s</g>' % (dx, ''.join(pd)))
    # 輸入端點: PMOS 與 NMOS 的 gate 上下對齊 (同一個輸入) -> 用一條線相連 (反相器畫法);
    # 其他 gate 各自一個端點 (A o—|)
    used_g = set()
    lefts = []                                 # 輸入端點文字的最左邊, 用來決定圖的左界
    for i, a in enumerate(gates):
        if i in used_g or not a['p']:
            continue
        for j, b in enumerate(gates):
            if j in used_g or b['p'] or b['net'] != a['net'] or abs(b['x'] - a['x']) > 0.5:
                continue
            used_g.update((i, j))
            xj, ym = a['x'] - 16, (a['y'] + b['y']) / 2.0
            wires.append(L(a['x'], a['y'], xj, a['y']) + L(b['x'], b['y'], xj, b['y']) +
                         L(xj, a['y'], xj, b['y']) + L(xj - 26.8, ym, xj, ym))
            marks.append('<circle cx="%g" cy="%g" r="3" fill="#111"/>' % (xj, ym))
            marks.append(term_circle(xj - 30, ym))
            marks.append('<text class="tport" x="%g" y="%g" text-anchor="end">%s</text>'
                         % (xj - 37, ym + 5, html.escape(a['net'])))
            lefts.append(xj - 37 - 9 * len(a['net']))
            break
    for i, gi in enumerate(gates):
        if i not in used_g:
            marks.append(term_circle(gi['x'] - 3.2, gi['y']))
            marks.append('<text class="tport" x="%g" y="%g" text-anchor="end">%s</text>'
                         % (gi['x'] - 10, gi['y'] + 5, html.escape(gi['net'])))
            lefts.append(gi['x'] - 10 - 9 * len(gi['net']))
    for x in ptops:
        marks.append(power_symbol(x, top_y, 'u', m['vdd']))
    for x in nbots:
        marks.append(power_symbol(x + dx, bot_y, 'd', m['vss']))
    # 輸出
    xs = ptops + pbots + [x + dx for x in ntops + nbots]
    xmin = min([min(xs) - 110, dx - 10, -10] + [v - 12 for v in lefts])
    xr = max(xs) + 60
    ox0 = min(pbots + [nt + dx])
    wires.append(L(ox0, out_y, xr - 3.2, out_y))
    marks.append(term_circle(xr, out_y))
    marks.append('<text class="tport" x="%g" y="%g">%s</text>' % (xr + 7, out_y + 5, html.escape(m['out'])))
    marks.append('<circle cx="%g" cy="%g" r="3" fill="#111"/>' % (nt + dx, out_y))
    # 布林式, 寫在電路右邊 (Y = 上橫線(AB))
    expr = sp_expr(m['pdn'], compact=True)
    marks.append('<text class="texpr" x="%g" y="%g">%s = <tspan text-decoration="overline">%s</tspan></text>'
                 % (xr + 50, out_y + 6, html.escape(m['out']), html.escape(expr)))

    W = int(xr + 90 + 22 * len(expr) - xmin)
    H = int(bot_y + 60)
    title = ('.subckt %s %s' % (circ.name, ' '.join(circ.ports))) if circ.name != 'TOP' else 'TOP'
    svg = ['<svg xmlns="http://www.w3.org/2000/svg" width="%d" height="%d" viewBox="0 0 %d %d" '
           'font-family="Helvetica, Arial, sans-serif">' % (W, H + 50, W, H + 50),
           '<style>%s</style>' % svg_css(),
           '<rect width="100%" height="100%" fill="white"/>',
           T(12, 22, title, 'start', 'ttl'),
           '<g transform="translate(%g,50)" class="gate">' % (-xmin)]
    svg += wires + body + marks
    svg.append('</g></svg>')
    return '\n'.join(svg)


TEMPLATES = [(match_sram6t, render_sram6t), (match_tgate, render_tgate),
             (match_cmos_gate, render_cmos_gate)]


def pn_gate_ok(pts, gp, a, b):
    """pin a, b 是一顆 PMOS 和一顆 NMOS 的 gate, 而且在同一側或上下對齊"""
    return (bool(gp[a]) and bool(gp[b]) and gp[a] != gp[b]
            and (pts[a][2] == pts[b][2] or pts[a][0] == pts[b][0]))


def pn_gate_pair(pts, gp):
    return any(pn_gate_ok(pts, gp, a, b) for a in range(len(pts)) for b in range(a + 1, len(pts)))


def render_circuit(circ, style='wire', seed=1, subckts=None):
    if USE_TEMPLATES:
        for matcher, renderer in TEMPLATES:
            m = matcher(circ)
            if m:
                return renderer(circ, m)
    devs = circ.devices
    syms = [SYMBOL_FUNCS[d.kind](d) for d in devs]
    max_hh = max([s[3] for s in syms] + [40])
    cw = 170
    ch = max(170, int(2 * max_hh + 2 * STUB + 70))
    placement, ncol, nrow = place(circ, syms, cw, ch, seed)
    margin = 60
    W = ncol * cw + 2 * margin
    H = nrow * ch + 2 * margin

    def center(i):
        c, r = placement[i]
        return margin + c * cw + cw / 2.0, margin + r * ch + ch / 2.0

    body = []
    boxes = []
    net_pts = {}       # net -> [(x,y,dir)]
    gate_pol = {}      # net -> 每個 pin 若是 MOS gate 則為 'p'/'n'
    for i, d in enumerate(devs):
        svg, pins, hw, hh = syms[i]
        cx, cy = center(i)
        body.append('<g transform="translate(%g,%g)">%s</g>' % (cx, cy, svg))
        boxes.append((cx - hw, cy - hh, cx + hw, cy + hh))
        for k, (net, p) in enumerate(zip(d.nodes, pins)):
            if p is None:
                continue
            dx, dy = DIRS[p[2]]
            px, py = cx + p[0], cy + p[1]
            ex, ey = px + dx * STUB, py + dy * STUB
            net_pts.setdefault(net, []).append((ex, ey, p[2], px, py))
            gate_pol.setdefault(net, []).append(d.polarity if (d.kind == 'M' and k == 1) else '')

    ports = set(circ.ports)
    sig_nets = sorted(k for k in net_pts if not is_power(k))
    color = {k: PALETTE[n % len(PALETTE)] for n, k in enumerate(sig_nets)}
    wires = []
    marks = []
    used = []          # 已畫線段 (net, x1, y1, x2, y2), 用來避免不同 net 重疊
    chan_x = [margin + c * cw for c in range(ncol + 1)]
    chan_y = [margin + r * ch for r in range(nrow + 1)]
    pin_pts = [(k, q[0], q[1]) for k, v in net_pts.items() for q in v]
    # 先繞 pin 少的 net, 大 net 後繞
    for net, pts in sorted(net_pts.items(), key=lambda kv: len(kv[1])):
        if is_power(net):
            for (ex, ey, dr, px, py) in pts:
                wires.append(L(px, py, ex, ey, 'w pw'))
                wires.append(power_symbol(ex, ey, dr, net))
            continue
        col = color[net]
        st = 'stroke:%s' % col
        for (ex, ey, dr, px, py) in pts:
            wires.append('<line class="w" style="%s" x1="%g" y1="%g" x2="%g" y2="%g"/>' %
                         (st, px, py, ex, ey))
        if (net in ports and len(pts) > 1 and all(q[2] == 'l' for q in pts)
                and not pn_gate_pair(pts, gate_pol[net])):
            for (ex, ey, dr, px, py) in pts:      # 課本畫法: 每個 gate 各自接一個輸入端點
                marks.append(net_label(ex, ey, dr, net, col, True))
            continue
        if style == 'label' or len(pts) == 1:
            for (ex, ey, dr, px, py) in (pts if style == 'label' else pts[:1]):
                marks.append(net_label(ex, ey, dr, net, col, net in ports))
            continue
        # Prim MST (Manhattan)
        P = [(p[0], p[1]) for p in pts]
        in_tree = [0]
        rest = list(range(1, len(P)))
        edges = []
        while rest:
            best = None
            for a in in_tree:
                for b in rest:
                    dd = abs(P[a][0] - P[b][0]) + abs(P[a][1] - P[b][1])
                    if pn_gate_ok(pts, gate_pol[net], a, b):
                        dd *= 0.15       # PMOS 與 NMOS 的 gate 同側或上下對齊: 優先直接相連
                    if best is None or dd < best[0]:
                        best = (dd, a, b)
            _, a, b = best
            edges.append((a, b))
            in_tree.append(b)
            rest.remove(b)
        for a, b in edges:
            path = best_route(P[a], P[b], boxes, used, net, chan_x, chan_y, pin_pts)
            for k in range(len(path) - 1):
                used.append((net, path[k][0], path[k][1], path[k + 1][0], path[k + 1][1]))
            wires.append('<polyline class="w" style="%s" points="%s"/>' %
                         (st, ' '.join('%g,%g' % q for q in path)))
        deg = {}
        for a, b in edges:
            deg[a] = deg.get(a, 0) + 1
            deg[b] = deg.get(b, 0) + 1
        for k, (x, y) in enumerate(P):
            if deg.get(k, 0) >= 2:
                marks.append('<circle cx="%g" cy="%g" r="3" fill="%s"/>' % (x, y, col))
        if net in ports:
            # 多 pin 的 port (如 out): 從最右邊的連接點往右拉出端點
            nonl = [q for q in pts if q[2] != 'l']
            if nonl:     # 有汲極/輸出端: 從最右邊往右拉
                q = max(nonl, key=lambda q: (q[0], -q[1]))
                tdir = 'r'
            else:        # 只接 gate (輸入/偏壓): 從最左邊往左拉
                q = min(pts, key=lambda q: (q[0], q[1]))
                tdir = 'l'
            ex, ey = q[0], q[1]
            marks.append('<circle cx="%g" cy="%g" r="3" fill="%s"/>' % (ex, ey, col))
            marks.append(net_label(ex, ey, tdir, net, col, True))
        else:
            ex, ey, dr = pts[0][0], pts[0][1], pts[0][2]
            marks.append(net_label(ex, ey, dr, net, col, False))

    title = 'TOP' if circ.name == 'TOP' else '.subckt %s %s' % (circ.name, ' '.join(circ.ports))
    css = svg_css()
    svg = ['<svg xmlns="http://www.w3.org/2000/svg" width="%d" height="%d" viewBox="0 0 %d %d" '
           'font-family="Helvetica, Arial, sans-serif">' % (W, H + 30, W, H + 30),
           '<style>%s</style>' % css,
           '<rect width="100%" height="100%" fill="white"/>',
           T(12, 22, title, 'start', 'ttl')]
    svg.append('<g transform="translate(0,30)">')
    svg.extend(wires)
    svg.extend(body)
    svg.extend(marks)
    svg.append('</g></svg>')
    return '\n'.join(svg)


def term_circle(x, y):
    return '<circle cx="%g" cy="%g" r="3.2" fill="white" stroke="#111" stroke-width="1.3"/>' % (x, y)


def net_label(x, y, dirc, net, col, is_port):
    dx, dy = DIRS[dirc]
    if dx == 0:
        tx, ty, anc = x + 4, y + (dy * 4 if dy > 0 else -4) + (8 if dy > 0 else 0), 'start'
    else:
        tx, ty, anc = x + dx * 4, y - 4, 'start' if dx > 0 else 'end'
    if is_port:
        # 課本風格端點: 短線 + 空心圓 + 文字
        ln = 14
        cx, cy = x + dx * ln, y + dy * ln
        s = '<line class="w" style="stroke:%s" x1="%g" y1="%g" x2="%g" y2="%g"/>' % (col, x, y, cx, cy)
        s += term_circle(cx, cy)
        if dx != 0:
            tx, ty, anc = cx + dx * 7, cy + 5, 'start' if dx > 0 else 'end'
        else:
            tx, ty, anc = cx, cy + (18 if dy > 0 else -8), 'middle'
        return s + T(tx, ty, net, anc, 'tport')
    return T(tx, ty, net, anc, 'tnode')


SVG_CSS = """
.s{stroke:#222;stroke-width:1.6;fill:none;stroke-linecap:round;stroke-linejoin:round}
.sb{stroke:#222;stroke-width:2.6;fill:none;stroke-linecap:round}
.box{fill:white;stroke:#111}
.dash{stroke-dasharray:3 2}
.f{fill:#222;stroke:#222;stroke-width:1}
.w{stroke-width:1.4;fill:none;stroke-linejoin:round}
.pw{stroke:#111;stroke-width:1.5}
.pw2{stroke:#111;stroke-width:2.2}
.t{font-size:10px;fill:#222}
.tn{font-size:14px;fill:#111;font-family:'Times New Roman',Times,serif;font-style:italic}
.sub{font-size:72%}
.tv{font-size:9.5px;fill:#555}
.tp{font-size:12px;fill:#222}
.tpin{font-size:10px;fill:#111}
.tnet{font-size:11px;fill:#111}
.tport{font-size:15px;fill:#111;font-family:'Times New Roman',Times,serif;font-style:italic}
.tnode{font-size:13px;font-style:italic;fill:#444;font-family:'Times New Roman',Times,serif}
.tpw{font-size:14px;fill:#111;font-family:'Times New Roman',Times,serif;font-style:italic}
.texpr{font-size:18px;fill:#111;font-family:'Times New Roman',Times,serif;font-style:italic}
.ttl{font-size:14px;font-weight:bold;fill:#333}
.pwb{stroke:#111;stroke-width:2.8;stroke-linecap:butt}
"""
RAZAVI_CSS = """
.tn,.tport,.tpw,.tnode,.texpr{font-family:Helvetica,Arial,sans-serif;font-weight:bold;font-style:italic}
.tn{font-size:13px}.tport{font-size:14px}.tpw{font-size:13px}.tnode{font-size:12px}.texpr{font-size:16px}
.sub{font-style:normal}
"""


def svg_css():
    """目前風格 (BOOK) 的 SVG CSS"""
    return SVG_CSS + (RAZAVI_CSS if BOOK == 'razavi' else '')


# ---------------------------------------------------------------------------
# 互動編輯器 (--edit): 輸出可拖曳元件的 HTML, 連線在瀏覽器裡即時重新繞
# ---------------------------------------------------------------------------
def editor_model(circ, seed=1):
    """把電路轉成編輯器用的資料: 每個元件的符號 (local 座標)、pin、初始位置"""
    g = globals()       # (不用 global 敘述, 避免 Spyder 跳出警告)
    rec = None
    if USE_TEMPLATES:
        for matcher, renderer in TEMPLATES:
            m = matcher(circ)
            if m:
                g['EDIT_REC'] = {}
                try:
                    renderer(circ, m)
                    rec = EDIT_REC
                finally:
                    g['EDIT_REC'] = None
                if not all(d.name in rec for d in circ.devices):
                    rec = None
                break
    syms, labs = [], []
    for d in circ.devices:
        g['LABEL_SINK'] = []
        try:
            if d.kind == 'M':
                syms.append(sym_M(d, rec[d.name][4] if rec else ()))
            else:
                syms.append(SYMBOL_FUNCS[d.kind](d))
            labs.append(LABEL_SINK)
        finally:
            g['LABEL_SINK'] = None
    if rec:
        pos = [rec[d.name][:4] for d in circ.devices]
    else:
        max_hh = max([sy[3] for sy in syms] + [40])
        cw, ch = 170, max(170, int(2 * max_hh + 2 * STUB + 70))
        placement, _, _ = place(circ, syms, cw, ch, seed)
        pos = [(60 + placement[i][0] * cw + cw / 2.0, 60 + placement[i][1] * ch + ch / 2.0, 1, 0)
               for i in range(len(circ.devices))]
    devs = []
    nets = {}
    lib = {l['key']: l for l in draw_library()}
    for i, d in enumerate(circ.devices):
        svg, pins, hw, hh = syms[i]
        pl = []
        for k, (net, pn) in enumerate(zip(d.nodes, pins)):
            if pn is None:
                pl.append(None)
                continue
            pl.append({'x': pn[0], 'y': pn[1], 'dir': pn[2], 'net': net,
                       'gp': d.polarity if (d.kind == 'M' and k == 1) else ''})
            if net not in nets:
                p = 'g' if is_gnd(net) else ('v' if is_vdd(net) else '')
                nets[net] = {'p': p, 'port': net in circ.ports, 'disp': pwr_name(net) if p else net,
                             'lab': pwr_label(net) if p == 'v' else '',
                             'lbl': not (p == 'g' and (net.lower() in ('0', 'gnd', 'gnd!', 'vss', 'vss!', 'ground') or GND_RE.match(net)))}
        cx, cy, sx, rot = pos[i]
        devs.append({'draw': draw_desc(d, syms[i], labs[i], lib),
                     'name': d.name, 'svg': svg, 'pins': pl, 'hw': hw, 'hh': hh,
                     'labs': [{'x': a, 'y': b, 'a': c, 'h': h} for (a, b, c, h) in labs[i]],
                     'x': round(cx * 2) / 2.0, 'y': round(cy * 2) / 2.0, 'sx': sx, 'rot': rot % 360})
    title = 'TOP' if circ.name == 'TOP' else '.subckt %s %s' % (circ.name, ' '.join(circ.ports))
    return {'name': circ.name, 'title': title, 'devs': devs, 'nets': nets, 'ports': circ.ports,
            'extra': circ.extra}


def write_editor(circuits, out, src_name, seed=1, auto_cell=None):
    import json
    import time
    data = {'file': src_name, 'circuits': [editor_model(c, seed) for c in circuits]}
    # 同一個資料夾放一份畫圖頁, 編輯頁的「→ 畫圖頁」會開它
    data['draw'] = 'hspice_draw.html'
    write_draw(os.path.join(os.path.dirname(os.path.abspath(out)), data['draw']))
    if auto_cell is not None:
        data['auto'] = {'token': '%.6f' % time.time(), 'cell': auto_cell}
    js = json.dumps(data, ensure_ascii=False).replace('</', '<\\/')
    page = (ui_assets(EDITOR_TMPL).replace('__TITLE__', html.escape(src_name))
            .replace('__CSS__', svg_css()).replace('__BOOK__', BOOK).replace('__DATA__', js))
    with open(out, 'w', encoding='utf-8') as f:
        f.write(page)



# ---------------------------------------------------------------------------
# 反向: 在瀏覽器裡放元件、拉線 -> 產生 HSPICE netlist (--draw)
# ---------------------------------------------------------------------------
# key, 面板上的名字, 種類, 極性, 給符號函式用的 nodes, pin 名稱, 預設屬性
DRAW_PARTS = [
    ('nmos', 'NMOS', 'M', 'n', ['d', 'g', 's', 'vss'], ['d', 'g', 's'],
     {'model': 'nch', 'w': '1u', 'l': '0.18u', 'bulk': '', 'extra': ''}),
    ('pmos', 'PMOS', 'M', 'p', ['d', 'g', 's', 'vdd'], ['d', 'g', 's'],
     {'model': 'pch', 'w': '2u', 'l': '0.18u', 'bulk': '', 'extra': ''}),
    ('res', '電阻 R', 'R', '', ['1', '2'], ['1', '2'], {'value': '1k'}),
    ('cap', '電容 C', 'C', '', ['1', '2'], ['1', '2'], {'value': '1p'}),
    ('res_s', '小電阻 R', 'R', '', ['1', '2'], ['1', '2'], {'value': '1k'}),
    ('cap_s', '小電容 C', 'C', '', ['1', '2'], ['1', '2'], {'value': '1p'}),
    ('ind', '電感 L', 'L', '', ['1', '2'], ['1', '2'], {'value': '1n'}),
    ('vdc', '直流電壓源', 'V', '', ['p', 'n'], ['p', 'n'], {'value': 'DC 1.8'}),
    ('vsig', '訊號源', 'V', '', ['p', 'n'], ['p', 'n'],
     {'value': 'PULSE(0 1.8 0 50p 50p 1n 2n)'}),
    ('idc', '電流源 I', 'I', '', ['p', 'n'], ['p', 'n'], {'value': 'DC 10u'}),
    ('dio', '二極體 D', 'D', '', ['a', 'k'], ['a', 'k'], {'model': 'dmod'}),
    ('npn', 'NPN', 'Q', 'n', ['c', 'b', 'e'], ['c', 'b', 'e'], {'model': 'npn'}),
    ('pnp', 'PNP', 'Q', 'p', ['c', 'b', 'e'], ['c', 'b', 'e'], {'model': 'pnp'}),
    ('vcvs', '相依電壓源 E', 'E', '', ['p', 'n', 'cp', 'cn'], ['+', '-', 'c+', 'c-'], {'value': '2'}),
    ('vccs', '相依電流源 G', 'G', '', ['p', 'n', 'cp', 'cn'], ['+', '-', 'c+', 'c-'], {'value': '1m'}),
    ('cccs', '電流控制電流源 F', 'F', '', ['p', 'n'], ['+', '-'], {'vc': 'Vsense', 'value': '2'}),
    ('ccvs', '電流控制電壓源 H', 'H', '', ['p', 'n'], ['+', '-'], {'vc': 'Vsense', 'value': '1k'}),
    ('opamp', '運算放大器', 'E', '', ['o', '0', 'p', 'n'], ['o', 'p', 'n'], {'value': '1e5'}),
]


def draw_library():
    """畫圖頁用的元件庫: 符號 SVG (與正向轉換同一套課本畫法)、pin 位置、預設屬性"""
    g = globals()
    saved = (SHOW_BULK, SHOW_WL)
    g['SHOW_BULK'], g['SHOW_WL'] = False, False
    lib = []
    try:
        for key, lab, kind, pol, nodes, pn, props in DRAW_PARTS:
            d = Device(kind + '1', kind, list(nodes), list(pn), props.get('model', ''), props.get('value', ''))
            d.polarity = pol
            g['LABEL_SINK'] = []
            try:
                fn = {'res_s': sym_R_small, 'cap_s': sym_C_small}.get(key) or (
                    sym_M if kind == 'M' else (sym_opamp if key == 'opamp' else SYMBOL_FUNCS[kind]))
                svg, pins, hw, hh = fn(d)
                lb = list(LABEL_SINK[0][:3]) if LABEL_SINK else [hw + 4, -hh + 12, 'start']
            finally:
                g['LABEL_SINK'] = None
            pl = [[p[0], p[1], n, p[2]] for p, n in zip([q for q in pins if q], pn)]
            # 相依電流源 G 在畫圖頁內部用 'Gm' (畫圖頁的 'G' 是地), netlist 名稱字首仍是 G
            lib.append({'key': key, 'label': lab, 'kind': 'Gm' if kind == 'G' else kind, 'pol': pol, 'prefix': kind,
                        'svg': svg, 'pins': pl, 'box': [-hw, -hh, hw, hh], 'lab': lb, 'props': props})
    finally:
        g['SHOW_BULK'], g['SHOW_WL'] = saved
    vs = power_symbol(0, 0, 'u', 'vdd')
    m = re.search(r'<text class="tpw" x="([-\d.]+)" y="([-\d.]+)"', vs)
    lib.append({'key': 'vdd', 'label': '電源 VDD', 'kind': 'P', 'prefix': '', 'pins': [[0, 0, 'n', 'd']],
                'svg': re.sub(r'<text.*?</text>', '', vs), 'box': [-12, -30, 12, 2],
                'lab': [float(m.group(1)), float(m.group(2)), 'middle'], 'props': {'name': 'vdd', 'volt': '1.8'}})
    lib.append({'key': 'gnd', 'label': '地 GND', 'kind': 'G', 'prefix': '', 'pins': [[0, 0, 'n', 'u']],
                'svg': power_symbol(0, 0, 'd', '0'), 'box': [-12, -2, 12, 22], 'lab': [14, 20, 'start'],
                'props': {'name': '0'}})
    lib.append({'key': 'port', 'label': '輸入/輸出 port', 'kind': 'T', 'prefix': '', 'pins': [[0, 0, 'n', 'r']],
                'svg': term_circle(0, 0), 'box': [-7, -7, 7, 7], 'lab': [-8, 0, 'end'],
                'props': {'name': 'a', 'dir': 'in'}})
    lib.append({'key': 'label', 'label': 'net 名稱', 'kind': 'N', 'prefix': '', 'pins': [[0, 0, 'n', 'u']],
                'svg': '<circle cx="0" cy="0" r="1.6" fill="#111"/>', 'box': [-3, -16, 36, 3],
                'lab': [3, -5, 'start'], 'props': {'name': 'net1'}})
    return lib


DRAW_KEYS = {'R': ['res'], 'C': ['cap'], 'L': ['ind'], 'D': ['dio'], 'I': ['idc'], 'V': ['vdc', 'vsig'],
             'E': ['opamp', 'vcvs'], 'G': ['vccs'], 'F': ['cccs'], 'H': ['ccvs'], 'Mn': ['nmos'], 'Mp': ['pmos'], 'Qn': ['npn'], 'Qp': ['pnp']}


def draw_desc(d, sym, labs, lib):
    """編輯頁 -> 畫圖頁: 這個元件對應畫圖頁的哪個元件 (或自帶符號), 以及屬性 (保留原本的參數)"""
    svg, pins, hw, hh = sym
    toks = getattr(d, 'toks', None) or [d.name] + d.nodes
    tail = toks[1 + getattr(d, 'ntok', len(d.nodes)):]
    vis = [p for p in pins if p]
    for key in DRAW_KEYS.get(d.kind + (d.polarity if d.kind in 'MQ' else ''), []):
        L = lib[key]
        if L['svg'] != svg or [list(p[:2]) for p in L['pins']] != [list(p[:2]) for p in vis]:
            continue
        if d.kind == 'M':
            pr = {'name': d.name, 'model': tail[0] if tail else d.model, 'w': '', 'l': '', 'bulk': d.nodes[3]}
            extra = []
            for t in tail[1:]:
                k, _, v = t.partition('=')
                if k.lower() in ('w', 'l') and v:
                    pr[k.lower()] = v
                else:
                    extra.append(t)
            pr['extra'] = ' '.join(extra)
        elif d.kind in 'QD':
            pr = {'name': d.name, 'model': ' '.join(tail)}
        elif d.kind in 'FH' and len(tail) >= 2 and not tail[0].lower().startswith('poly'):
            pr = {'name': d.name, 'vc': tail[0], 'value': ' '.join(tail[1:])}
        else:
            pr = {'name': d.name, 'value': ' '.join(tail)}
        return {'key': key, 'props': pr}
    # 畫圖頁沒有的元件 (X subckt、受控源、4 端點 MOS…): 帶著自己的符號過去, 參數原封保留
    order, j = [], 0
    for p, n in zip(pins, d.nodes):
        if p:
            order.append(j)
            j += 1
        else:
            order.append(n)
    lb = list(labs[0][:3]) if labs else [hw + 4, -hh + 12, 'start']
    desc = d.sub or d.model or ''
    return {'key': 'raw', 'props': {'name': d.name, 'tail': ' '.join(tail)},
            'sym': {'kind': 'X', 'prefix': d.name[0].upper(), 'label': d.kind + ' 元件' + (' (%s)' % desc if desc else ''),
                    'svg': svg, 'pins': [[p[0], p[1], d.pins[k] if k < len(d.pins) else str(k), p[2]]
                                         for k, p in enumerate(pins) if p],
                    'box': [-hw, -hh, hw, hh], 'lab': lb, 'order': order, 'props': {}}}


def write_draw(out):
    """輸出「畫電路 -> HSPICE netlist」的 HTML 頁面, 回傳絕對路徑"""
    import json
    js = json.dumps(draw_library(), ensure_ascii=False).replace('</', '<\\/')
    page = (DRAW_TMPL.replace('__CSS__', svg_css()).replace('__BOOK__', BOOK)
            .replace('__LIB__', js).replace('__WAVE_CSS__', WAVE_CSS).replace('__WAVE_JS__', WAVE_JS))
    page = ui_assets(page)
    with open(out, 'w', encoding='utf-8') as f:
        f.write(page)
    return os.path.abspath(out)


def draw_files(netlist='', cell=None, output=''):
    """產生畫圖頁; 有 netlist 時另外產生會自動把電路搬進畫圖頁的編輯頁。回傳要打開的檔案"""
    if not netlist:
        out = write_draw(output or os.path.join(os.getcwd(), 'hspice_draw.html'))
        print('已輸出畫圖頁: %s' % out)
        return out
    top, subckts, _, _ = parse_netlist(netlist)
    circuits = [c for c in list(subckts.values()) + [top] if c.devices]
    if not circuits:
        raise SystemExit('netlist 中沒有可畫的元件')
    idx = 0
    if cell and cell != '(全部)':
        names = [c.name.lower() for c in circuits]
        if cell.lower() not in names:
            raise SystemExit('找不到 subckt: %s (有: %s)' % (cell, ', '.join(names)))
        idx = names.index(cell.lower())
    out = os.path.abspath(output or os.path.splitext(netlist)[0] + '_edit.html')
    write_editor(circuits, out, os.path.basename(netlist), auto_cell=idx)
    print('已輸出: %s (打開後會自動把 %s 搬到畫圖頁 %s)'
          % (out, circuits[idx].name, os.path.join(os.path.dirname(out), 'hspice_draw.html')))
    return out


def draw(netlist='', cell=None, output='', open_browser=True, book=None):
    """反向: 開畫圖頁, 放元件、拉線後產生 HSPICE netlist。

    draw()                      空白畫圖頁
    draw('nand2.sp')            把現有 netlist 的電路 (排版、連線) 搬進畫圖頁再修改
    draw('a.sp', cell='inv')    指定 subckt;  book='razavi' 換 Razavi 風格
    """
    if book:
        globals()['BOOK'] = book
    out = draw_files(os.path.expanduser(netlist) if netlist else '', cell, output)
    if open_browser:
        webbrowser.open('file://' + out.replace(os.sep, '/') if os.sep == '/'
                        else 'file:///' + out.replace(os.sep, '/'))
    return out

def write_wave(out):
    """輸出波形產生器頁 (設定週期 / 非週期波形 -> HSPICE 電源語法), 回傳絕對路徑"""
    page = ui_assets(WAVE_TMPL.replace('__WAVE_CSS__', WAVE_CSS).replace('__WAVE_JS__', WAVE_JS))
    with open(out, 'w', encoding='utf-8') as f:
        f.write(page)
    return os.path.abspath(out)


def wave(output='', open_browser=True):
    """波形產生器: 在瀏覽器設定 PULSE / SIN / PWL / PAT / EXP … 波形, 即時預覽, 轉成 HSPICE 電源語法。

    wave()                      在目前資料夾產生 hspice_wave.html 並打開
    wave('C:/work/wave.html')   指定輸出檔
    """
    out = write_wave(output or os.path.join(os.getcwd(), 'hspice_wave.html'))
    print('已輸出波形產生器: %s' % out)
    if open_browser:
        webbrowser.open('file://' + out.replace(os.sep, '/') if os.sep == '/'
                        else 'file:///' + out.replace(os.sep, '/'))
    return out

# ---------------------------------------------------------------------------
# main
# ---------------------------------------------------------------------------
def main(argv=None):
    ap = argparse.ArgumentParser(description='HSPICE netlist -> 電路圖 (SVG/HTML)')
    ap.add_argument('netlist', nargs='?')
    ap.add_argument('-o', '--output', help='輸出檔 (.html 或 .svg), 預設 <netlist>.html')
    ap.add_argument('--cell', help='只畫指定的 subckt (TOP 代表最上層)')
    ap.add_argument('--style', choices=['wire', 'label'], default='wire',
                    help='wire: 畫連線 (預設); label: 只在 pin 上標 net 名稱')
    ap.add_argument('--book', choices=['smith', 'razavi'], default=None,
                    help='圖面風格: smith (Sedra/Smith, 預設) 或 razavi (Razavi 課本)')
    ap.add_argument('--seed', type=int, default=1, help='擺放用亂數種子, 換一個值可得不同排列')
    ap.add_argument('--no-title', action='store_true', help='第一行不當作 title')
    ap.add_argument('--no-template', action='store_true',
                    help='不使用樣板 (如 6T SRAM 標準畫法), 一律自動排版')
    ap.add_argument('--bulk', action='store_true', help='MOS 用 4 端點符號 (畫出 bulk)')
    ap.add_argument('--color', action='store_true', help='每條 net 用不同顏色 (預設黑白課本風格)')
    ap.add_argument('--show-wl', action='store_true', help='在圖上標出 MOS 的 W/L')
    ap.add_argument('--draw', action='store_true',
                    help='反向: 畫圖頁, 自己放元件、拉線, 產生 HSPICE netlist; 給 netlist 時先把電路搬進去')
    ap.add_argument('--lang', choices=['zh', 'en'], default=None,
                    help='網頁介面預設語言: zh 中文 / en English (網頁上也可切換)')
    ap.add_argument('--wave', action='store_true',
                    help='波形產生器: 設定週期 / 非週期波形, 預覽後轉成 HSPICE 電源語法 (PULSE/SIN/PWL/PAT…)')
    ap.add_argument('--edit', action='store_true',
                    help='輸出互動編輯頁 (可用滑鼠拖曳元件調整排版, 匯出 SVG)')
    a = ap.parse_args(argv)
    globals().update(USE_TEMPLATES=not a.no_template, SHOW_BULK=a.bulk, SHOW_WL=a.show_wl,
                     BOOK=a.book or BOOK, LANG=a.lang or LANG)
    PALETTE[:] = COLOR_PALETTE if a.color else ['#111'] * len(COLOR_PALETTE)
    if a.wave:
        out = write_wave(a.output or os.path.join(os.getcwd(), 'hspice_wave.html'))
        print('已輸出波形產生器: %s' % out)
        return out
    if a.draw:
        return draw_files(a.netlist or '', a.cell, a.output or '')
    if not a.netlist:
        ap.error('請給 netlist 檔名 (或用 --draw 開畫圖頁)')

    top, subckts, models, _ = parse_netlist(a.netlist, a.no_title)
    circuits = []
    if a.cell:
        key = a.cell.lower()
        if key == 'top':
            circuits = [top]
        elif key in subckts:
            circuits = [subckts[key]]
        else:
            sys.exit('找不到 subckt: %s (有: %s)' % (a.cell, ', '.join(subckts) or '無'))
    else:                       # subckt (真正的電路) 放前面, TOP (通常是 testbench) 放最後
        circuits.extend(subckts.values())
        if top.devices:
            circuits.append(top)
    circuits = [c for c in circuits if c.devices]
    if not circuits:
        sys.exit('netlist 中沒有可畫的元件')

    if a.edit:
        out = a.output or os.path.splitext(a.netlist)[0] + '_edit.html'
        write_editor(circuits, out, os.path.basename(a.netlist), a.seed)
        print('已輸出編輯頁: %s (%s)' % (out, ', '.join('%s:%d' % (c.name, len(c.devices))
                                                    for c in circuits)))
        return os.path.abspath(out)
    out = a.output or os.path.splitext(a.netlist)[0] + '.html'
    if out.lower().endswith('.svg'):
        if len(circuits) > 1:
            sys.stderr.write('註: SVG 只輸出第一個電路 (%s), 其他請用 --cell 或輸出 .html\n'
                             % circuits[0].name)
        svg = render_circuit(circuits[0], a.style, a.seed, subckts)
        with open(out, 'w', encoding='utf-8') as f:
            f.write(svg)
    else:
        parts = []
        for c in circuits:
            parts.append('<section><h2>%s</h2><p class="cnt">%d 個元件</p><div class="sch">%s</div></section>'
                         % (html.escape(c.name), len(c.devices),
                            render_circuit(c, a.style, a.seed, subckts)))
        with open(out, 'w', encoding='utf-8') as f:
            f.write(ui_assets(HTML_TMPL.replace('__TITLE__', html.escape(os.path.basename(a.netlist)))
                              .replace('__BODY__', '\n'.join(parts))))
    print('已輸出: %s (%s)' % (out, ', '.join('%s:%d' % (c.name, len(c.devices)) for c in circuits)))
    return os.path.abspath(out)


def convert(netlist, edit=False, output='', open_browser=True, **opts):
    """給 Spyder / IPython console 用: convert('nand2.sp', edit=True)

    其他選項用關鍵字傳入, 例如 book='razavi', cell='inv', style='label', seed=3, bulk=True,
    color=True, show_wl=True, no_template=True, no_title=True
    """
    argv = [os.path.expanduser(netlist)]
    if edit:
        argv.append('--edit')
    if output:
        argv += ['-o', output]
    for k, v in opts.items():
        flag = '--' + k.replace('_', '-')
        if v is True:
            argv.append(flag)
        elif v not in (False, None, ''):
            argv += [flag, str(v)]
    out = main(argv)
    if out and open_browser:
        webbrowser.open('file://' + out.replace(os.sep, '/') if os.sep == '/'
                        else 'file:///' + out.replace(os.sep, '/'))
    return out


HTML_TMPL = r'''<!DOCTYPE html><html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>__TITLE__ — 電路圖</title><style>__UI_CSS__
*{box-sizing:border-box}
body{margin:0;background:#eef0f4;color:#1d2433;font:13px/1.5 -apple-system,"Segoe UI","PingFang TC","Microsoft JhengHei",sans-serif}
main{max-width:1240px;margin:0 auto;padding:18px}
section{background:#fff;border:1px solid #dde1e8;border-radius:10px;padding:14px 18px;margin-bottom:18px;box-shadow:0 1px 3px rgba(16,24,40,.05)}
h2{font-size:15px;margin:0}.cnt{color:#8a93a3;font-size:12px;margin:2px 0 10px}
.sch{overflow:auto}.sch svg{display:block;max-width:100%;height:auto}
@media print{.hs-top{display:none}body{background:#fff}section{border:none;box-shadow:none}}
</style></head><body>
<div class="hs-top"><span class="logo"><b>hspice2sch</b> <i>· 電路圖</i></span><span class="sub">__TITLE__</span><span class="sp"></span>__LANG_TG__</div>
<main>__BODY__</main><script>__I18N_JS__</script></body></html>'''


# ---------------------------------------------------------------------------
# 圖形面板 (tkinter, Python 內建): 用檔案選擇器選 .sp, 勾選選項後產生
# ---------------------------------------------------------------------------
def gui(_test=None):
    """開啟操作面板。在 Spyder 按 F5 (NETLIST 留空) 或 console 輸入 gui() 都會開啟"""
    try:
        import tkinter as tk
        from tkinter import ttk, filedialog, messagebox
    except ImportError:
        print('這個 Python 沒有 tkinter, 請改用 convert(...) 或命令列')
        return
    import contextlib
    import io

    root = tk.Tk()
    root.title('HSPICE netlist → 電路圖')
    root.resizable(True, True)
    sp = tk.StringVar()
    out = tk.StringVar()
    mode = tk.StringVar(value='edit')
    cell = tk.StringVar(value='(全部)')
    style = tk.StringVar(value='wire')
    book = tk.StringVar(value=BOOK if BOOK in ('smith', 'razavi') else 'smith')
    seed = tk.StringVar(value='1')
    flags = {k: tk.BooleanVar(value=False) for k in
             ('bulk', 'color', 'show_wl', 'no_template', 'no_title')}
    open_b = tk.BooleanVar(value=True)
    state = {'auto_out': True}

    # ---- 外觀: clam 主題 + 深色頁首 + 卡片 (各平台一致)
    BG, CARD, INK, SUB, ACC, DARK = '#eef0f4', '#ffffff', '#1d2433', '#5b6475', '#2563eb', '#1f2633'
    st = ttk.Style(root)
    try:
        st.theme_use('clam')
    except tk.TclError:
        pass
    try:
        import tkinter.font as tkfont
        for fn in ('TkDefaultFont', 'TkTextFont', 'TkMenuFont'):
            tkfont.nametofont(fn).configure(size=10)
    except Exception:     # noqa: BLE001
        pass
    root.configure(background=BG)
    st.configure('.', background=BG, foreground=INK)
    st.configure('TFrame', background=BG)
    st.configure('Card.TFrame', background=CARD)
    st.configure('TLabelframe', background=CARD, bordercolor='#dde1e8', relief='solid', borderwidth=1)
    st.configure('TLabelframe.Label', background=CARD, foreground=SUB, font=('TkDefaultFont', 10, 'bold'))
    for w in ('TLabel', 'TRadiobutton', 'TCheckbutton'):
        st.configure(w, background=CARD, foreground=INK)
        st.map(w, background=[('active', CARD)])
    st.configure('TButton', padding=(10, 4), background='#ffffff', bordercolor='#cfd5df', focuscolor=CARD)
    st.map('TButton', background=[('active', '#f1f4f9'), ('pressed', '#e6ebf3')])
    st.configure('Accent.TButton', background=ACC, foreground='#ffffff', bordercolor=ACC, font=('TkDefaultFont', 10, 'bold'))
    st.map('Accent.TButton', background=[('active', '#1d4fd8'), ('pressed', '#1a45bf')], foreground=[('active', '#ffffff')])
    st.configure('TEntry', fieldbackground='#ffffff', bordercolor='#cfd5df', padding=3)
    st.configure('TCombobox', fieldbackground='#ffffff', bordercolor='#cfd5df')

    head = tk.Frame(root, background=DARK)
    head.grid(row=0, column=0, sticky='ew')
    tk.Label(head, text='hspice2sch', background=DARK, foreground='#8fb4ff', font=('TkDefaultFont', 13, 'bold')).pack(side='left', padx=(16, 6), pady=10)
    head_sub = tk.Label(head, text='HSPICE netlist ⇄ 課本風格電路圖', background=DARK, foreground='#dfe5ef')
    head_sub.pack(side='left', pady=10)
    langv = tk.StringVar(value='en' if LANG == 'en' else 'zh')
    lf = tk.Frame(head, background='#46536b')
    lf.pack(side='right', padx=16, pady=10)
    for val, lab in (('zh', '中文'), ('en', 'English')):
        tk.Radiobutton(lf, text=lab, value=val, variable=langv, indicatoron=0, command=lambda: apply_lang(),
                       background=DARK, foreground='#c9d2e0', selectcolor=ACC, activebackground='#2f3a4d',
                       activeforeground='#ffffff', relief='flat', borderwidth=0, padx=10, pady=3,
                       highlightthickness=0).pack(side='left', padx=1, pady=1)

    frm = ttk.Frame(root, padding=14)
    frm.grid(row=1, column=0, sticky='nsew')
    root.columnconfigure(0, weight=1)
    root.rowconfigure(1, weight=1)
    frm.columnconfigure(0, weight=1)
    TW = []           # (元件, 中文字) 切換語言時改字

    def tw(w, zh):
        TW.append((w, zh))
        return w

    def L(zh, en):
        return en if langv.get() == 'en' else zh

    def tr_log(t):    # convert() 等印出來的中文訊息 -> 英文
        if langv.get() != 'en':
            return t
        for a, b in (('已輸出編輯頁', 'Wrote editor page'), ('已輸出波形產生器', 'Wrote waveform generator'),
                     ('已輸出畫圖頁', 'Wrote drawing page'), ('打開後會自動把', 'opening it moves'), ('搬到畫圖頁', 'to the drawing page'),
                     ('已輸出', 'Wrote'), ('註: SVG 只輸出第一個電路', 'Note: SVG holds only the first circuit'),
                     ('其他請用 --cell 或輸出 .html', 'use --cell or .html for the others'), ('警告: 不支援的元件, 略過', 'Warning: unsupported device skipped')):
            t = t.replace(a, b)
        return t

    def log(msg):
        msg = tr_log(msg)
        if not msg.strip():
            return
        txt.configure(state='normal')
        txt.insert('end', msg.rstrip() + '\n')
        txt.see('end')
        txt.configure(state='disabled')

    def auto_name():
        p = sp.get().strip()
        if not p:
            return ''
        base = os.path.splitext(p)[0]
        c = cell.get()
        suf = '' if c == '(全部)' else '_' + c
        return base + suf + {'edit': '_edit.html', 'html': '.html', 'svg': '.svg'}[mode.get()]

    def refresh_out(*_):
        if state['auto_out']:
            out.set(auto_name())

    def load_cells(path):
        buf = io.StringIO()
        try:
            with contextlib.redirect_stderr(buf), contextlib.redirect_stdout(buf):
                top, subckts, _, _ = parse_netlist(path, flags['no_title'].get())
        except Exception as e:     # noqa: BLE001
            log(L('讀取失敗: %s', 'Could not read: %s') % e)
            return
        names = []
        info = []
        if top.devices:
            names.append('TOP')
            info.append(L('TOP: %d 個元件', 'TOP: %d parts') % len(top.devices))
        for k, c in subckts.items():
            if c.devices:
                names.append(k)
                info.append(L('%s: %d 個元件', '%s: %d parts') % (k, len(c.devices)))
        cell_box['values'] = ['(全部)'] + names
        cell.set('(全部)')
        if buf.getvalue().strip():
            log(buf.getvalue())
        log(L('已載入 %s → %s', 'Loaded %s → %s') % (os.path.basename(path), ', '.join(info) or L('沒有可畫的元件', 'nothing to draw')))

    def browse_sp():
        cur = sp.get().strip()
        p = filedialog.askopenfilename(
            parent=root, title=L('選擇 HSPICE netlist', 'Choose an HSPICE netlist'),
            initialdir=os.path.dirname(cur) if cur else os.getcwd(),
            filetypes=[('SPICE netlist', '*.sp *.spi *.spice *.cir *.net *.ckt *.inc *.lib'),
                       (L('所有檔案', 'All files'), '*')])
        if p:
            sp.set(os.path.normpath(p))
            state['auto_out'] = True
            load_cells(sp.get())
            refresh_out()

    def browse_out():
        ext = '.svg' if mode.get() == 'svg' else '.html'
        cur = out.get().strip() or auto_name()
        p = filedialog.asksaveasfilename(
            parent=root, title=L('輸出檔案', 'Output file'), defaultextension=ext,
            initialdir=os.path.dirname(cur) if cur else os.getcwd(),
            initialfile=os.path.basename(cur) if cur else '',
            filetypes=[('SVG', '*.svg')] if ext == '.svg' else [('HTML', '*.html')])
        if p:
            out.set(os.path.normpath(p))
            state['auto_out'] = False

    def generate():
        path = sp.get().strip()
        if not path or not os.path.isfile(path):
            messagebox.showwarning(L('找不到檔案', 'File not found'), L('請先用「瀏覽…」選擇 .sp 檔', 'Choose a .sp file with “Browse…” first'), parent=root)
            return None
        try:
            sd = int(seed.get())
        except ValueError:
            messagebox.showwarning('Seed', L('Seed 要是整數', 'Seed must be an integer'), parent=root)
            return None
        opts = {k: v.get() for k, v in flags.items()}
        opts['style'] = style.get()
        opts['book'] = book.get()
        opts['seed'] = sd
        if cell.get() != '(全部)':
            opts['cell'] = cell.get()
        o = out.get().strip() or auto_name()
        buf = io.StringIO()
        try:
            with contextlib.redirect_stderr(buf), contextlib.redirect_stdout(buf):
                res = convert(path, edit=mode.get() == 'edit', output=o,
                              open_browser=open_b.get(), **opts)
        except SystemExit as e:
            log(buf.getvalue())
            log(L('失敗: %s', 'Failed: %s') % e)
            messagebox.showerror(L('無法產生', 'Could not generate'), str(e), parent=root)
            return None
        except Exception as e:     # noqa: BLE001
            log(buf.getvalue())
            log(L('錯誤: %r', 'Error: %r') % e)
            messagebox.showerror(L('錯誤', 'Error'), repr(e), parent=root)
            return None
        log(buf.getvalue())
        return res

    def open_wave():
        """波形產生器: 設定電源波形 -> HSPICE 語法"""
        base = out.get().strip() or sp.get().strip()
        d = os.path.dirname(os.path.abspath(base)) if base else os.getcwd()
        if not os.path.isdir(d):
            d = os.getcwd()
        res = write_wave(os.path.join(d, 'hspice_wave.html'))
        webbrowser.open('file://' + res.replace(os.sep, '/') if os.sep == '/' else 'file:///' + res.replace(os.sep, '/'))
        log(L('已輸出波形產生器: %s', 'Wrote waveform generator: %s') % res)
        log(L('  選波形種類、填參數, 下方會產生 HSPICE 電源語法 (可複製或下載 .sp)。',
              '  Pick a waveform and fill in the values; the HSPICE source line appears below (copy or download .sp).'))
        return res

    def open_draw(from_sp=False):
        """反向: 開畫圖頁 (空白, 或把目前選的 .sp 電路搬進去)"""
        path = sp.get().strip()
        if from_sp and (not path or not os.path.isfile(path)):
            messagebox.showwarning(L('找不到檔案', 'File not found'), L('請先用「瀏覽…」選擇 .sp 檔', 'Choose a .sp file with “Browse…” first'), parent=root)
            return None
        base = out.get().strip() or path
        d = os.path.dirname(os.path.abspath(base)) if base else os.getcwd()
        if not os.path.isdir(d):
            d = os.getcwd()
        buf = io.StringIO()
        try:
            globals()['BOOK'] = book.get()
            with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
                if from_sp:
                    o = os.path.join(d, os.path.splitext(os.path.basename(path))[0] + '_edit.html')
                    res = draw(path, cell=cell.get(), output=o, open_browser=open_b.get() or True)
                else:
                    res = draw(output=os.path.join(d, 'hspice_draw.html'), open_browser=True)
            log(buf.getvalue())
            log(L('  在瀏覽器放元件、拉線, 右邊會即時產生 netlist, 按「下載 .sp」存檔。',
                  '  Place parts and draw wires in the browser; the netlist on the right updates live — “Download .sp” saves it.'))
            return res
        except SystemExit as e:
            log(buf.getvalue())
            log(L('失敗: %s', 'Failed: %s') % e)
            messagebox.showerror(L('無法產生', 'Could not generate'), str(e), parent=root)
        except Exception as e:     # noqa: BLE001
            log(buf.getvalue())
            log(L('錯誤: %r', 'Error: %r') % e)
        return None

    def open_folder():
        p = out.get().strip() or auto_name()
        d = os.path.dirname(p) if p else ''
        if d and os.path.isdir(d):
            webbrowser.open('file://' + os.path.abspath(d).replace(os.sep, '/')
                            if os.sep == '/' else 'file:///' + os.path.abspath(d).replace(os.sep, '/'))

    # 卡片 1: 檔案
    c1 = tw(ttk.LabelFrame(frm, text=' 檔案 ', padding=(12, 6)), ' 檔案 ')
    c1.grid(row=0, column=0, sticky='ew')
    c1.columnconfigure(1, weight=1)
    ttk.Label(c1, text='Netlist (.sp)').grid(row=0, column=0, sticky='w', pady=4)
    ttk.Entry(c1, textvariable=sp, width=56).grid(row=0, column=1, sticky='ew', padx=8)
    tw(ttk.Button(c1, text='瀏覽…', command=browse_sp), '瀏覽…').grid(row=0, column=2, sticky='ew')
    tw(ttk.Label(c1, text='輸出檔'), '輸出檔').grid(row=1, column=0, sticky='w', pady=4)
    out_entry = ttk.Entry(c1, textvariable=out, width=56)
    out_entry.grid(row=1, column=1, sticky='ew', padx=8)
    out_entry.bind('<Key>', lambda e: state.update(auto_out=False))
    tw(ttk.Button(c1, text='另存為…', command=browse_out), '另存為…').grid(row=1, column=2, sticky='ew')
    tw(ttk.Label(c1, text='輸出種類'), '輸出種類').grid(row=2, column=0, sticky='w', pady=4)
    mf = ttk.Frame(c1, style='Card.TFrame')
    mf.grid(row=2, column=1, columnspan=2, sticky='w', padx=8)
    for val, lab in (('edit', '拖曳編輯頁 (HTML)'), ('html', '電路圖 (HTML)'), ('svg', '電路圖 (SVG)')):
        tw(ttk.Radiobutton(mf, text=lab, value=val, variable=mode, command=refresh_out), lab).pack(side='left', padx=(0, 14))

    # 卡片 2: 畫法
    c2 = tw(ttk.LabelFrame(frm, text=' 畫法 ', padding=(12, 6)), ' 畫法 ')
    c2.grid(row=1, column=0, sticky='ew', pady=(10, 0))
    tw(ttk.Label(c2, text='課本風格'), '課本風格').grid(row=0, column=0, sticky='w', pady=4)
    bkf = ttk.Frame(c2, style='Card.TFrame')
    bkf.grid(row=0, column=1, sticky='w', padx=8)
    for val, lab in (('smith', 'Sedra/Smith (Q1, 箭頭 VDD)'), ('razavi', 'Razavi (M1, 橫槓 VDD)')):
        tw(ttk.Radiobutton(bkf, text=lab, value=val, variable=book), lab).pack(side='left', padx=(0, 14))
    tw(ttk.Label(c2, text='電路 (cell)'), '電路 (cell)').grid(row=1, column=0, sticky='w', pady=4)
    cf = ttk.Frame(c2, style='Card.TFrame')
    cf.grid(row=1, column=1, sticky='w', padx=8)
    cell_box = ttk.Combobox(cf, textvariable=cell, values=['(全部)'], state='readonly', width=18)
    cell_box.pack(side='left')
    cell_box.bind('<<ComboboxSelected>>', refresh_out)
    tw(ttk.Label(cf, text='   畫法'), '   畫法').pack(side='left')
    tw(ttk.Radiobutton(cf, text='連線', value='wire', variable=style), '連線').pack(side='left', padx=4)
    tw(ttk.Radiobutton(cf, text='只標 net 名稱', value='label', variable=style), '只標 net 名稱').pack(side='left', padx=4)
    ttk.Label(cf, text='   Seed').pack(side='left')
    ttk.Spinbox(cf, from_=1, to=999, textvariable=seed, width=5).pack(side='left', padx=4)

    # 卡片 3: 選項
    c3 = tw(ttk.LabelFrame(frm, text=' 選項 ', padding=(12, 6)), ' 選項 ')
    c3.grid(row=2, column=0, sticky='ew', pady=(10, 0))
    for i, (k, lab) in enumerate((('bulk', 'MOS 畫 bulk (4 端點)'), ('show_wl', '標出 W/L'),
                                  ('color', '每條 net 不同顏色'), ('no_template', '不用課本樣板 (一律自動排)'),
                                  ('no_title', '第一行不當 title'))):
        tw(ttk.Checkbutton(c3, text=lab, variable=flags[k]), lab).grid(row=i // 3, column=i % 3, sticky='w', padx=(0, 18), pady=2)
    tw(ttk.Checkbutton(c3, text='產生後用瀏覽器打開', variable=open_b), '產生後用瀏覽器打開').grid(row=2, column=0, sticky='w', pady=2)

    # 按鈕列: 左邊工具, 右邊主要動作
    bf = ttk.Frame(frm)
    bf.grid(row=3, column=0, sticky='ew', pady=(12, 8))
    tw(ttk.Button(bf, text='✎ 空白畫圖頁', command=open_draw), '✎ 空白畫圖頁').pack(side='left', padx=(0, 6))
    tw(ttk.Button(bf, text='✎ 這個 .sp 開到畫圖頁 (改電路)', command=lambda: open_draw(True)), '✎ 這個 .sp 開到畫圖頁 (改電路)').pack(side='left', padx=(0, 6))
    tw(ttk.Button(bf, text='⏱ 波形產生器', command=open_wave), '⏱ 波形產生器').pack(side='left', padx=(0, 6))
    tw(ttk.Button(bf, text='開啟輸出資料夾', command=open_folder), '開啟輸出資料夾').pack(side='left', padx=(0, 6))
    tw(ttk.Button(bf, text='產生', command=generate, style='Accent.TButton'), '產生').pack(side='right')
    tw(ttk.Button(bf, text='關閉', command=root.destroy), '關閉').pack(side='right', padx=(0, 6))

    txt = tk.Text(frm, height=9, width=92, state='disabled', wrap='word', relief='flat', borderwidth=0,
                  background=DARK, foreground='#e6e9ef', insertbackground='#e6e9ef', padx=10, pady=8,
                  font=('Menlo', 11) if sys.platform == 'darwin' else ('Consolas', 10))
    txt.grid(row=4, column=0, sticky='nsew')
    frm.rowconfigure(4, weight=1)

    EN = {' 檔案 ': ' Files ', '瀏覽…': 'Browse…', '輸出檔': 'Output', '另存為…': 'Save as…', '輸出種類': 'Output type',
          '拖曳編輯頁 (HTML)': 'Drag editor (HTML)', '電路圖 (HTML)': 'Schematic (HTML)', '電路圖 (SVG)': 'Schematic (SVG)',
          ' 畫法 ': ' Drawing ', '課本風格': 'Textbook style', 'Sedra/Smith (Q1, 箭頭 VDD)': 'Sedra/Smith (Q1, arrow VDD)',
          'Razavi (M1, 橫槓 VDD)': 'Razavi (M1, bar VDD)', '電路 (cell)': 'Circuit (cell)', '   畫法': '   Wiring',
          '連線': 'Wires', '只標 net 名稱': 'Net labels only', ' 選項 ': ' Options ', 'MOS 畫 bulk (4 端點)': 'MOS with bulk (4-terminal)',
          '標出 W/L': 'Show W/L', '每條 net 不同顏色': 'Colour each net', '不用課本樣板 (一律自動排)': 'No textbook templates (always auto)',
          '第一行不當 title': 'First line is not a title', '產生後用瀏覽器打開': 'Open in browser after generating',
          '✎ 空白畫圖頁': '✎ Blank drawing page', '✎ 這個 .sp 開到畫圖頁 (改電路)': '✎ Open this .sp in the drawing page',
          '⏱ 波形產生器': '⏱ Waveform generator', '開啟輸出資料夾': 'Open output folder', '產生': 'Generate', '關閉': 'Close'}

    def apply_lang():
        en = langv.get() == 'en'
        globals()['LANG'] = 'en' if en else 'zh'          # 產生的網頁預設語言也跟著換
        for w, zh in TW:
            try:
                w.configure(text=EN.get(zh, zh) if en else zh)
            except tk.TclError:
                pass
        root.title('HSPICE netlist → Schematic' if en else 'HSPICE netlist → 電路圖')
        head_sub.configure(text='HSPICE netlist ⇄ textbook-style schematics' if en else 'HSPICE netlist ⇄ 課本風格電路圖')

    apply_lang()
    log(L('按「瀏覽…」選擇 .sp 檔，再按「產生」。網頁右上角可切換「中 / EN」。',
          'Choose a .sp file with “Browse…”, then press “Generate”. Pages have a 中 / EN switch at the top right.'))

    if NETLIST and os.path.isfile(NETLIST):
        sp.set(NETLIST)
        load_cells(NETLIST)
        refresh_out()
    if _test:     # 自動測試用
        env = dict(locals())
        root.after(300, lambda: _test(env))
    # 面板跳到最上層 (Spyder 執行時視窗常被擋在後面), 幾秒後恢復一般視窗
    root.lift()
    root.attributes('-topmost', True)
    root.after(200, root.focus_force)
    root.after(3000, lambda: root.attributes('-topmost', False))
    print('>>> 操作面板已開啟 (若沒看到, 請點 Dock 上的 Python 圖示)。'
          '關閉面板後才能再按 Run。')
    sys.stdout.flush()
    try:
        root.mainloop()
    finally:
        print('>>> 面板已關閉')


# 互動編輯頁樣板 (--edit); __TITLE__/__CSS__/__DATA__ 由 write_editor 代入
EDITOR_TMPL = r'''<!DOCTYPE html><html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>排版編輯: __TITLE__</title>
<style>
__UI_CSS__
:root{--ink:#1d2433;--sub:#5b6475;--mute:#8a93a3;--line:#dde1e8;--acc:#2563eb}
*{box-sizing:border-box}
body{font:13px/1.4 -apple-system,"Segoe UI","PingFang TC","Microsoft JhengHei",sans-serif;margin:0;background:#eef0f4;color:var(--ink)}
.hs-top select{background:#2f3a4d;color:#e6ebf3;border:1px solid #46536b;border-radius:6px;padding:4px 8px;font:12.5px inherit;max-width:260px}
#bar{position:sticky;top:0;z-index:5;background:#fff;border-bottom:1px solid var(--line);padding:7px 14px;display:flex;flex-wrap:wrap;gap:8px;align-items:center;box-shadow:0 1px 2px rgba(16,24,40,.05)}
#bar button,#bar select{font:12.5px -apple-system,"Segoe UI","PingFang TC","Microsoft JhengHei",sans-serif;padding:5px 10px;border:1px solid #d5dae3;border-radius:7px;background:#fff;color:#34405a;cursor:pointer;white-space:nowrap}
#bar button:hover{background:#f3f6fb}
#bar button:disabled{opacity:.4;cursor:default}
.grp{display:inline-flex;border:1px solid #d5dae3;border-radius:7px;overflow:hidden;background:#fff}
#bar .grp button{border:none;border-radius:0;border-right:1px solid #e6e9ef}
#bar .grp button:last-child{border-right:none}
#bar label{font-size:12px;color:var(--sub);display:inline-flex;align-items:center;gap:4px}
#bar #b-todraw{background:var(--acc);border-color:var(--acc);color:#fff;font-weight:600}
#bar #b-todraw:hover{filter:brightness(1.08)}
#help{display:none;position:fixed;top:52px;right:16px;width:min(580px,94vw);background:#fff;border:1px solid var(--line);border-radius:10px;box-shadow:0 12px 40px rgba(0,0,0,.18);padding:12px 16px;z-index:40;font-size:12.5px;line-height:1.75;color:#34405a}
#help.on{display:block}
#help b{color:var(--ink)}
#help kbd{background:#fff;border:1px solid #c9ced8;border-bottom-width:2px;border-radius:4px;padding:0 5px;font:11px ui-monospace,Menlo,Consolas,monospace}
#wrap{overflow:auto;padding:14px 16px 30px}
#cv{background:#fff;border:1px solid var(--line);border-radius:8px;display:block;user-select:none;touch-action:none;box-shadow:0 1px 3px rgba(16,24,40,.06)}
#info{color:var(--acc);font-size:12px;min-width:120px}
.flexsp{flex:1}
#ed{position:fixed;z-index:20;font-size:13px;padding:2px 4px;border:1px solid var(--acc);border-radius:3px;outline:none;display:none;width:120px}
</style></head><body>
<div class="hs-top"><span class="logo"><b>hspice2sch</b> <i>· 排版編輯</i></span><span class="sub">__TITLE__</span><select id="circ" title="電路"></select><span class="sp"></span>
<button class="hb" id="b-help">? 說明</button>__LANG_TG__</div>
<div id="bar">
<div class="grp"><button id="b-rot" title="R">旋轉 ⟳</button><button id="b-flip" title="F">鏡像 ⇋</button><button id="b-undo" title="⌘/Ctrl+Z">復原 ↶</button><button id="b-redo" title="⌘/Ctrl+Shift+Z">重做 ↷</button></div>
<div class="grp"><button id="b-text" title="Enter / 雙擊">改文字</button><button id="b-shape" title="S">端點樣式</button><button id="b-io" title="I">輸入/輸出</button><button id="b-add" title="L">加 Label</button><button id="b-split" title="G">輸入: 各自標示 / 連線</button><button id="b-del" title="Delete">刪除 / 線改回自動</button></div>
<select id="allshape" title="所有 I/O 端點樣式">
 <option value="">全部 I/O 樣式…</option><option value="o">○ 圓圈</option><option value="flag">▷ 箭頭標籤</option><option value="text">文字</option>
</select>
<div class="grp"><button id="b-autow">全部線自動繞</button><button id="b-reset">重設排版</button></div>
<div class="grp"><button id="b-zo" title="縮小">−</button><button id="b-zi" title="放大">+</button></div>
<label><input type="checkbox" id="o-grid" checked>格點</label>
<label><input type="checkbox" id="o-nodes" checked>內部節點名</label>
<span id="info"></span><span class="flexsp"></span>
<div class="grp"><button id="b-svg">匯出 SVG</button><button id="b-json">匯出排版 JSON</button><button id="b-load">匯入排版 JSON</button></div>
<button id="b-todraw" title="把目前的電路 (含排版與連線) 搬到畫圖頁: 可以加元件、改連線, 再產生 HSPICE netlist">→ 畫圖頁 (改電路)</button>
<input type="file" id="f-load" accept=".json,application/json" style="display:none">
</div>
<div id="help">
<b>元件</b>：拖曳移動，<kbd>R</kbd> 旋轉 (<kbd>Shift</kbd>+<kbd>R</kbd> 反轉)、<kbd>F</kbd> 鏡像，雙擊名稱可改字。<br>
<b>連線</b>：拖曳線段可平移 (拖靠近元件的那段會自動加轉折)，<kbd>Delete</kbd> 讓該線改回自動繞。<br>
<b>VDD/VSS</b>：可拖曳 (自動拉線)，<kbd>F</kbd> 換方向、<kbd>Delete</kbd> 回原位。<br>
<b>I/O label</b>：拖曳 ○ 或文字移動，雙擊或 <kbd>Enter</kbd> 改文字、<kbd>S</kbd> 換樣式 (○ / ▷ 標籤 / 文字)、<kbd>I</kbd> 切換輸入/輸出、<kbd>F</kbd> 換方向；
選取線或端點後按 <kbd>L</kbd> 新增 label (可 <kbd>Delete</kbd>)、<kbd>G</kbd> 切換輸入「每個 gate 各自標示 / 用線連起來」。<br>
方向鍵微調、<kbd>⌘/Ctrl</kbd>+<kbd>Z</kbd> 復原。排版自動存在這台電腦的瀏覽器。<br>
<b>→ 畫圖頁</b>：把電路搬到畫圖頁, 可以加元件、改連線, 再產生 HSPICE netlist。</div>
<div id="wrap"><svg id="cv" xmlns="http://www.w3.org/2000/svg" font-family="Helvetica, Arial, sans-serif"></svg></div>
<script>__I18N_JS__</script>
<script>I18N.block('#help', `<b>Parts</b>: drag to move, <kbd>R</kbd> rotate (<kbd>Shift</kbd>+<kbd>R</kbd> reverse), <kbd>F</kbd> mirror; double-click a name to edit it.<br>
<b>Wires</b>: drag a segment to shift it (dragging the piece next to a part adds a bend); <kbd>Delete</kbd> resets that wire to auto-routing.<br>
<b>VDD/VSS</b>: drag them (wires follow), <kbd>F</kbd> flips direction, <kbd>Delete</kbd> puts them back.<br>
<b>I/O labels</b>: drag the ○ or the text; double-click or <kbd>Enter</kbd> to edit, <kbd>S</kbd> style (○ / ▷ flag / text), <kbd>I</kbd> input/output, <kbd>F</kbd> direction.
Select a wire or terminal and press <kbd>L</kbd> to add a label (<kbd>Delete</kbd> removes it), <kbd>G</kbd> toggles inputs between “a label at every gate” and “wired together”.<br>
Arrow keys nudge, <kbd>⌘/Ctrl</kbd>+<kbd>Z</kbd> undoes. The layout is saved in this computer's browser.<br>
<b>→ Drawing page</b>: moves the circuit to the drawing page to add parts, rewire and generate an HSPICE netlist.`);
(() => { const h = document.getElementById('help'); document.getElementById('b-help').onclick = e => { e.stopPropagation(); h.classList.toggle('on'); };
  document.addEventListener('click', e => { if (!e.target.closest('#help')) h.classList.remove('on'); }); })();</script>
<input id="ed" type="text">
<script>
const DATA = __DATA__;
const BOOK = '__BOOK__';
const CSS = `__CSS__
.w{stroke:#111}
.hit{fill:transparent;stroke:none}
.whit{stroke:transparent;stroke-width:9;fill:none}
.term text{pointer-events:all}
.sel{fill:none;stroke:#1f6feb;stroke-width:1.2;stroke-dasharray:4 3}
.wsel{stroke:#1f6feb;stroke-width:3;fill:none;opacity:.6}
.flag{fill:white;stroke:#111;stroke-width:1.4;stroke-linejoin:round}
.dev,.lab,.term,.nl,.pws{cursor:move}
.pws:hover text{fill:#1f6feb}
.lab:hover text,.nl:hover text,.term:hover text{fill:#1f6feb}`;
const STUB = 15, GRID = 5;
const DV = {u: [0, -1], d: [0, 1], l: [-1, 0], r: [1, 0]};
const VD = (dx, dy) => Math.abs(dx) >= Math.abs(dy) ? (dx > 0 ? 'r' : 'l') : (dy < 0 ? 'u' : 'd');
const svg = document.getElementById('cv');
const esc = s => String(s).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;');
const snap = v => Math.round(v / GRID) * GRID;
const h2 = v => Math.round(v * 2) / 2;
const termDir = {};
let fitAll = true, C, S, sel = null, undo = [], redo = [], drag = null, zoom = 1, lastView = null, paths = {};
const opts = {grid: true, nodes: true};
let GEO = null;     // 「→ 畫圖頁」時收集畫出來的線段 / 電源符號

function rot(x, y, r) { const k = ((r / 90) % 4 + 4) % 4; for (let i = 0; i < k; i++) { const t = x; x = -y; y = t; } return [x, y]; }
function tf(d, x, y) { const [a, b] = rot(x, y, d.rot); return [h2(d.x + d.sx * a), h2(d.y + b)]; }
function tdir(d, dir) { const [a, b] = rot(DV[dir][0], DV[dir][1], d.rot); return VD(d.sx * a, b); }
function box(d) {
  const p = tf(d, -d.hw, -d.hh), q = tf(d, d.hw, d.hh);
  return [Math.min(p[0], q[0]), Math.min(p[1], q[1]), Math.max(p[0], q[0]), Math.max(p[1], q[1])];
}
function devs() { return C.devs.map((c, i) => Object.assign({}, c, S.devs[i])); }
const findTerm = id => S.terms.find(t => t.id === id);

// ---------------------------------------------------------------- state
function key() { return 'hspice2sch:' + DATA.file + ':' + C.name; }
function guessIO(n) {
  // 只接到 gate / 方塊左側輸入 pin -> 輸入, 其他 -> 輸出
  let gateOnly = true;
  C.devs.forEach(d => d.pins.forEach(p => { if (p && p.net === n && p.dir !== 'l') gateOnly = false; }));
  return gateOnly ? 'in' : 'out';
}
function freshState() {
  const st = {devs: C.devs.map(d => ({x: d.x, y: d.y, rot: d.rot, sx: d.sx, lx: 0, ly: 0})),
              terms: [], nl: {}, wo: {}, pw: {}, rc: {}, uid: 1};
  st.split = {};
  S = st;
  const np = pinPoints(devs());
  for (const n in C.nets) {
    const info = C.nets[n];
    if (!info.port || info.p || !np[n]) continue;
    // 只接 gate 的輸入: 有 PMOS/NMOS gate 成對 (同側或上下) 就用線相連, 否則每個 gate 各自標示
    if (np[n].length > 1 && guessIO(n) === 'in' && !hasPNPair(np[n])) { st.split[n] = true; st.terms.push(...pinTerms(n, np)); }
    else st.terms.push(portTerm(n, np));
  }
  return st;
}
function portTerm(n, np) {      // 一個 net 一個端點 (輸出在右邊, 只接 gate 的在左邊)
  const pts = np[n];
  let q, dir;
  if (pts.length === 1) { q = pts[0]; dir = q.dir; }
  else {
    const nonl = pts.filter(p => p.dir !== 'l');
    if (nonl.length) { q = nonl.reduce((a, b) => (b.x > a.x || (b.x === a.x && b.y < a.y)) ? b : a); dir = 'r'; }
    else { q = pts.reduce((a, b) => (b.x < a.x || (b.x === a.x && b.y < a.y)) ? b : a); dir = 'l'; }
  }
  return {id: 'p:' + n, net: n, x: q.x + DV[dir][0] * 16, y: q.y + DV[dir][1] * 16, dir, text: n, shape: 'o', io: guessIO(n)};
}
function pinTerms(n, np) {      // 課本畫法: 每個 gate 各自一個輸入端點 (A o—|), 不拉長線
  return np[n].map(q => ({id: 'g:' + q.id, net: n, pin: q.id, x: q.x, y: q.y, dir: q.dir, text: n, shape: 'o', io: 'in'}));
}
function toggleSplit() {
  const n = selNet(); if (!n || C.nets[n].p) return;
  snapshot();
  const np = pinPoints(devs());
  if (S.split[n]) {
    delete S.split[n];
    S.terms = S.terms.filter(t => !(t.net === n && t.pin));
    if (C.nets[n].port && !findTerm('p:' + n)) S.terms.push(portTerm(n, np));
  } else {
    S.split[n] = true;
    S.terms = S.terms.filter(t => t.id !== 'p:' + n);
    S.terms.push(...pinTerms(n, np));
  }
  sel = null; commit();
}
function exportState() {
  const o = {devs: {}, terms: S.terms, nl: S.nl, wo: S.wo, pw: S.pw, uid: S.uid, split: S.split, rc: S.rc};
  C.devs.forEach((d, i) => o.devs[d.name] = S.devs[i]);
  return o;
}
function importState(o) {
  const st = freshState();
  if (o && o.devs) C.devs.forEach((d, i) => { if (o.devs[d.name]) Object.assign(st.devs[i], o.devs[d.name]); });
  if (o && o.terms) {
    if (Array.isArray(o.terms)) {
      st.terms = o.terms.filter(t => C.nets[t.net]);
      for (const t of freshState().terms) if (!findTermIn(st.terms, t.id)) st.terms.push(t);
    } else {   // 舊格式 {net: {x,y,dir}}
      for (const t of st.terms) if (o.terms[t.net]) Object.assign(t, o.terms[t.net]);
    }
  }
  if (o && o.nl) st.nl = o.nl;
  if (o && o.wo) st.wo = o.wo;
  if (o && o.uid) st.uid = o.uid;
  if (o && o.pw) st.pw = o.pw;
  if (o && o.split) st.split = o.split;
  if (o && o.rc) st.rc = o.rc;
  // 端點要跟「各自標示 / 連線」設定一致
  st.terms = st.terms.filter(t => !((t.pin && !st.split[t.net]) || (t.id === 'p:' + t.net && st.split[t.net])));
  S = st;
}
function findTermIn(list, id) { return list.find(t => t.id === id); }
function save() { try { localStorage.setItem(key(), JSON.stringify(exportState())); } catch (e) {} }
function snapshot() { undo.push(JSON.stringify(S)); if (undo.length > 200) undo.shift(); redo = []; }
function doUndo() { if (!undo.length) return; redo.push(JSON.stringify(S)); S = JSON.parse(undo.pop()); commit(); }
function doRedo() { if (!redo.length) return; undo.push(JSON.stringify(S)); S = JSON.parse(redo.pop()); commit(); }

// ---------------------------------------------------------------- routing
function pinPoints(M) {
  const np = {};
  M.forEach(d => d.pins.forEach((p, k) => {
    if (!p) return;
    const [px, py] = tf(d, p.x, p.y), dir = tdir(d, p.dir), [dx, dy] = DV[dir];
    (np[p.net] = np[p.net] || []).push({id: d.name + ':' + k, x: px + dx * STUB, y: py + dy * STUB, dir, px, py, gp: p.gp || ''});
  }));
  return np;
}
function hitsBox(s, b) {
  const [x1, y1, x2, y2] = s;
  if (x1 === x2) { const lo = Math.min(y1, y2), hi = Math.max(y1, y2); return b[0] < x1 && x1 < b[2] && lo < b[3] && hi > b[1]; }
  const lo = Math.min(x1, x2), hi = Math.max(x1, x2); return b[1] < y1 && y1 < b[3] && lo < b[2] && hi > b[0];
}
function overlap(a, b) {
  if (a[1] === a[3] && b[1] === b[3] && a[1] === b[1])
    return Math.min(Math.max(a[0], a[2]), Math.max(b[0], b[2])) - Math.max(Math.min(a[0], a[2]), Math.min(b[0], b[2])) > 0.5;
  if (a[0] === a[2] && b[0] === b[2] && a[0] === b[0])
    return Math.min(Math.max(a[1], a[3]), Math.max(b[1], b[3])) - Math.max(Math.min(a[1], a[3]), Math.min(b[1], b[3])) > 0.5;
  return false;
}
function crosses(a, b) {
  let h = null, v = null;
  if (a[1] === a[3] && b[0] === b[2]) { h = a; v = b; } else if (a[0] === a[2] && b[1] === b[3]) { h = b; v = a; } else return false;
  return Math.min(h[0], h[2]) < v[0] && v[0] < Math.max(h[0], h[2]) && Math.min(v[1], v[3]) < h[1] && h[1] < Math.max(v[1], v[3]);
}
function thru(s, p) {
  const [x1, y1, x2, y2] = s;
  if (x1 === x2 && x1 === p[0]) return Math.min(y1, y2) < p[1] && p[1] < Math.max(y1, y2);
  if (y1 === y2 && y1 === p[1]) return Math.min(x1, x2) < p[0] && p[0] < Math.max(x1, x2);
  return false;
}
function clean(c) {
  const p = [c[0]];
  for (const q of c.slice(1)) { const l = p[p.length - 1]; if (q[0] !== l[0] || q[1] !== l[1]) p.push(q); }
  for (let k = p.length - 2; k >= 1; k--) {      // 去掉共線的中間點
    const a = p[k - 1], b = p[k], c2 = p[k + 1];
    if ((a[0] === b[0] && b[0] === c2[0]) || (a[1] === b[1] && b[1] === c2[1])) p.splice(k, 1);
  }
  return p;
}
// 手動線: {h: 第一段是否水平, cs: 各轉折座標}; 與元件位置無關, 端點跟著 pin 走
function pathToOv(path) {
  const p = clean(path);
  if (p.length < 2) return {h: true, cs: []};
  const h = p[0][1] === p[1][1], cs = [];
  for (let k = 0; k + 3 <= p.length - 1; k++) {
    const hz = (k % 2 === 0) === h;
    cs.push(hz ? p[k + 1][0] : p[k + 1][1]);
  }
  return {h, cs};
}
function ovToPath(p1, p2, ov) {
  const pts = [p1]; let cur = p1, hz = ov.h;
  for (const c of ov.cs) { cur = hz ? [c, cur[1]] : [cur[0], c]; pts.push(cur); hz = !hz; }
  pts.push(hz ? [p2[0], cur[1]] : [cur[0], p2[1]]);
  pts.push(p2);
  return clean(pts);
}
function bestRoute(p1, p2, boxes, used, net, pinPts) {
  const [x1, y1] = p1, [x2, y2] = p2;
  const cands = [[[x1, y1], [x2, y1], [x2, y2]], [[x1, y1], [x1, y2], [x2, y2]]];
  const xs = new Set(), ys = new Set();
  const mx = snap((x1 + x2) / 2), my = snap((y1 + y2) / 2);
  for (const o of [0, -10, 10, -20, 20]) { xs.add(mx + o); ys.add(my + o); }
  for (const b of boxes) { xs.add(b[0] - 12); xs.add(b[2] + 12); ys.add(b[1] - 12); ys.add(b[3] + 12); }
  const lox = Math.min(x1, x2) - 120, hix = Math.max(x1, x2) + 120, loy = Math.min(y1, y2) - 120, hiy = Math.max(y1, y2) + 120;
  for (const xc of xs) if (xc > lox && xc < hix) cands.push([[x1, y1], [xc, y1], [xc, y2], [x2, y2]]);
  for (const yc of ys) if (yc > loy && yc < hiy) cands.push([[x1, y1], [x1, yc], [x2, yc], [x2, y2]]);
  const others = used.filter(u => u[0] !== net).map(u => u.slice(1));
  const pins = pinPts.filter(q => q[0] !== net).map(q => [q[1], q[2]]);
  let best = null;
  for (const c of cands) {
    const path = clean(c), cost = pathCost(path, boxes, others, pins);
    if (!best || cost < best[0]) best = [cost, path];
  }
  return best[1];
}
function pathHits(path, boxes) {
  for (let k = 0; k + 1 < path.length; k++)
    for (const b of boxes) if (hitsBox([path[k][0], path[k][1], path[k + 1][0], path[k + 1][1]], b)) return true;
  return false;
}
function pathCost(path, boxes, others, pins) {
  let hits = 0, ovl = 0, crs = 0, len = 0, ns = 0;
  for (let k = 0; k + 1 < path.length; k++) {
    const s = [path[k][0], path[k][1], path[k + 1][0], path[k + 1][1]]; ns++;
    len += Math.abs(s[2] - s[0]) + Math.abs(s[3] - s[1]);
    for (const b of boxes) if (hitsBox(s, b)) hits++;
    for (const o of others) { if (overlap(s, o)) ovl++; else if (crosses(s, o)) crs++; }
    for (const p of pins) if (thru(s, p)) ovl++;
  }
  return hits * 10000 + ovl * 8000 + crs * 40 + len + 15 * ns;
}
function pnGate(a, b) {
  return !!a.gp && !!b.gp && a.gp !== b.gp && (a.dir === b.dir || a.x === b.x);
}
function hasPNPair(pts) {
  for (let i = 0; i < pts.length; i++) for (let j = i + 1; j < pts.length; j++) if (pnGate(pts[i], pts[j])) return true;
  return false;
}
function spanTree(pts, net) {
  // Kruskal: 先放手動調過的線, 再依距離補齊
  const par = pts.map((_, i) => i), f = i => par[i] === i ? i : (par[i] = f(par[i]));
  const idx = {}; pts.forEach((p, i) => idx[p.id] = i);
  const edges = [];
  for (const k in S.wo) {
    const [n, a, b] = k.split('|');
    if (n !== net || idx[a] === undefined || idx[b] === undefined) continue;
    const ra = f(idx[a]), rb = f(idx[b]);
    if (ra !== rb) { par[ra] = rb; edges.push([idx[a], idx[b]]); }
  }
  const all = [];
  for (let i = 0; i < pts.length; i++) for (let j = i + 1; j < pts.length; j++) {
    let w = Math.abs(pts[i].x - pts[j].x) + Math.abs(pts[i].y - pts[j].y);
    if (pnGate(pts[i], pts[j])) w *= 0.15;   // PMOS 與 NMOS 的 gate 同側或上下對齊: 優先直接相連
    all.push([w, i, j]);
  }
  all.sort((a, b) => a[0] - b[0] || a[1] - b[1] || a[2] - b[2]);
  for (const [, i, j] of all) { const ri = f(i), rj = f(j); if (ri !== rj) { par[ri] = rj; edges.push([i, j]); } }
  return edges.map(([i, j]) => pts[i].id < pts[j].id ? [i, j] : [j, i]);
}
function netGeometry(segs, req) {
  // 把同一個 net 的線段在所有轉折/端點切開、去重, 再反覆剪掉不是 pin/端點的線頭;
  // 黑點: 3 條以上線交會, 或 pin 上除了引線外還分出 2 條線
  const key = (x, y) => x + ',' + y;
  const need = new Map(); req.forEach(([x, y, isPin]) => need.set(key(x, y), isPin));
  const P = new Map();
  for (const s of segs) { P.set(key(s[0], s[1]), [s[0], s[1]]); P.set(key(s[2], s[3]), [s[2], s[3]]); }
  req.forEach(([x, y]) => P.set(key(x, y), [x, y]));
  const pts = [...P.values()];
  const pieces = new Map(), adj = new Map();
  const add = (a, b) => {
    const ka = key(...a), kb = key(...b), k = ka < kb ? ka + '|' + kb : kb + '|' + ka;
    if (ka === kb || pieces.has(k)) return;
    pieces.set(k, [a[0], a[1], b[0], b[1]]);
    (adj.get(ka) || adj.set(ka, new Set()).get(ka)).add(k);
    (adj.get(kb) || adj.set(kb, new Set()).get(kb)).add(k);
  };
  for (const s of segs) {
    if (s[0] === s[2] && s[1] === s[3]) continue;
    const hz = s[1] === s[3], lo = hz ? Math.min(s[0], s[2]) : Math.min(s[1], s[3]), hi = hz ? Math.max(s[0], s[2]) : Math.max(s[1], s[3]);
    const on = pts.filter(p => hz ? (p[1] === s[1] && p[0] >= lo && p[0] <= hi) : (p[0] === s[0] && p[1] >= lo && p[1] <= hi))
                  .sort((a, b) => hz ? a[0] - b[0] : a[1] - b[1]);
    for (let i = 0; i + 1 < on.length; i++) add(on[i], on[i + 1]);
  }
  let again = true;
  while (again) {
    again = false;
    for (const [k, set] of adj) {
      if (set.size === 1 && !need.has(k)) {
        const pk = [...set][0], [x1, y1, x2, y2] = pieces.get(pk);
        pieces.delete(pk); set.clear();
        const other = key(x1, y1) === k ? key(x2, y2) : key(x1, y1);
        adj.get(other).delete(pk); again = true;
      }
    }
  }
  const dots = [];
  for (const [k, set] of adj) {
    const isPin = need.get(k) === 1;
    if (set.size >= 3 || (isPin && set.size >= 2)) dots.push(k.split(',').map(Number));
  }
  return {pieces: [...pieces.values()], dots};
}
const ln = (x1, y1, x2, y2, c) => `<line class="${c}" x1="${x1}" y1="${y1}" x2="${x2}" y2="${y2}"/>`;
const tx = (x, y, s, a, c) => `<text class="${c}" x="${x}" y="${y}" text-anchor="${a}">${esc(s)}</text>`;
function powerSym(x, y, dir, info) {
  const [dx, dy] = DV[dir], px = -dy, py = dx;
  let s = '';
  if (info.p === 'g') {         // 接地符號 (vss/gnd 不標字)
    const ex = x + dx * 8, ey = y + dy * 8;
    s += ln(x, y, ex, ey, 'w pw');
    [10, 6.5, 3].forEach((h, k) => { const cx = ex + dx * k * 4, cy = ey + dy * k * 4; s += ln(cx - px * h, cy - py * h, cx + px * h, cy + py * h, 'w pw'); });
    if (info.lbl) s += dx === 0 ? tx(ex + 14, ey + dy * 8 + 4, info.disp, 'start', 'tpw') : tx(ex + dx * 4, ey + 22, info.disp, 'middle', 'tpw');
  } else if (BOOK === 'razavi') {   // Razavi: 短線 + 粗橫槓
    const bx = x + dx * 10, by = y + dy * 10;
    s += ln(x, y, bx, by, 'w pw') + ln(bx - px * 11, by - py * 11, bx + px * 11, by + py * 11, 'w pwb');
    const lx = dx === 0 ? bx + 13 : bx + dx * 5, ly = dx === 0 ? (dy < 0 ? by - 3 : by + 15) : by + 18;
    s += `<text class="tpw" x="${lx}" y="${ly}" text-anchor="${dx === 0 || dx > 0 ? 'start' : 'end'}">${info.lab || esc(info.disp)}</text>`;
  } else {                      // 電源: 箭頭 + V_DD
    const tx_ = x + dx * 18, ty_ = y + dy * 18, a = Math.atan2(dy, dx);
    s += ln(x, y, tx_, ty_, 'w pw');
    s += `<polygon class="f" points="${tx_},${ty_} ${tx_ - 8 * Math.cos(a - 0.4)},${ty_ - 8 * Math.sin(a - 0.4)} ${tx_ - 8 * Math.cos(a + 0.4)},${ty_ - 8 * Math.sin(a + 0.4)}"/>`;
    const lx = dx === 0 ? tx_ : tx_ + dx * 5, ly = dx === 0 ? (dy < 0 ? ty_ - 8 : ty_ + 16) : ty_ + 4;
    s += `<text class="tpw" x="${lx}" y="${ly}" text-anchor="${dx === 0 ? 'middle' : (dx > 0 ? 'start' : 'end')}">${info.lab || esc(info.disp)}</text>`;
  }
  return s;
}
const textW = s => [...String(s)].reduce((w, ch) => w + (ch.charCodeAt(0) > 255 ? 13 : /[A-Z]/.test(ch) ? 8.7 : 7), 0);
function termSvg(t) {
  const [dx, dy] = DV[t.dir], x = t.x, y = t.y;
  if (t.shape === 'flag') {
    const w = textW(t.text) + 18;
    if (dx !== 0) {   // 水平箭頭標籤: 輸入箭頭指向電路, 輸出箭頭指離電路
      const P = t.io === 'in' ? [[0, 0], [8, -8], [w, -8], [w, 8], [8, 8]] : [[0, -8], [w - 8, -8], [w, 0], [w - 8, 8], [0, 8]];
      const pts = P.map(([u, v]) => `${x + dx * u},${y + v}`).join(' ');
      const cx = x + dx * (w / 2 + (t.io === 'in' ? 4 : -4));
      return `<polygon class="flag" points="${pts}"/>` + tx(cx, y + 4.5, t.text, 'middle', 'tport');
    }
    const top = dy > 0 ? y + 6 : y - 24;
    return ln(x, y, x, dy > 0 ? y + 6 : y - 6, 'w') + `<rect class="flag" x="${x - w / 2}" y="${top}" width="${w}" height="18" rx="2"/>` +
      tx(x, top + 13.5, t.text, 'middle', 'tport');
  }
  if (t.shape === 'text') {
    return dx !== 0 ? tx(x + dx * 3, y + 4.5, t.text, dx > 0 ? 'start' : 'end', 'tport')
                    : tx(x, y + (dy > 0 ? 14 : -5), t.text, 'middle', 'tport');
  }
  let s = `<circle cx="${x}" cy="${y}" r="3.2" fill="white" stroke="#111" stroke-width="1.3"/>`;
  return s + (dx !== 0 ? tx(x + dx * 7, y + 5, t.text, dx > 0 ? 'start' : 'end', 'tport')
                       : tx(x, y + (dy > 0 ? 18 : -8), t.text, 'middle', 'tport'));
}

// ---------------------------------------------------------------- render
function render(exp) {
  const M = devs(), boxes = M.map(box), np = pinPoints(M);
  for (const t of S.terms) if (np[t.net]) np[t.net].push({id: 'T' + t.id, x: t.x, y: t.y, term: true, pin: t.pin});
  const pinPts = [], used = [];
  for (const n in np) for (const q of np[n]) if (!q.term) { pinPts.push([n, q.x, q.y]); used.push([n, q.px, q.py, q.x, q.y]); }
  const wires = [], whits = [], marks = [], rcNew = {};
  paths = {};
  const order = Object.keys(np).sort((a, b) => np[a].length - np[b].length || (a < b ? -1 : 1));
  for (const n of order) {
    const pts = np[n], info = C.nets[n];
    const nsegs = [];   // 訊號 net: 先收集所有線段, 最後合併、去掉多餘的線頭
    const stubOf = {};
    for (const q of pts) if (!q.term) { if (info.p) { wires.push(ln(q.px, q.py, q.x, q.y, 'w pw')); if (GEO) GEO.w.push([n, q.px, q.py, q.x, q.y]); } else { stubOf[q.id] = [q.px, q.py, q.x, q.y]; nsegs.push(stubOf[q.id]); } }
    if (info.p) for (const q of pts) if (!q.term) {
      // 電源符號: 預設在 pin 線頭, 可拖到別處 (自動拉線過去)
      const w = S.pw[q.id], x = w ? w.x : q.x, y = w ? w.y : q.y, dir = w ? w.dir : q.dir;
      if (x !== q.x || y !== q.y) {
        const path = bestRoute([q.x, q.y], [x, y], boxes, used, n, pinPts);
        for (let k = 0; k + 1 < path.length; k++) used.push([n, path[k][0], path[k][1], path[k + 1][0], path[k + 1][1]]);
        wires.push(`<polyline class="w pw" points="${path.map(z => z.join(',')).join(' ')}"/>`);
        if (GEO) for (let k = 0; k + 1 < path.length; k++) GEO.w.push([n, path[k][0], path[k][1], path[k + 1][0], path[k + 1][1]]);
      }
      if (GEO) GEO.pw.push({x, y, dir, net: n, p: info.p});
      let sy = powerSym(x, y, dir, info);
      const [ddx, ddy] = DV[dir];
      if (!exp) sy = `<circle class="hit" cx="${x + ddx * 8}" cy="${y + ddy * 8}" r="14"/>` + sy;
      marks.push(`<g class="pws" data-t="pw" data-n="${esc(q.id)}">${sy}</g>`);
      if (!exp && sel && sel.t === 'pw' && sel.n === q.id)
        marks.push(`<rect class="sel" x="${x + ddx * 8 - 14}" y="${y + ddy * 8 - 14}" width="28" height="28"/>`);
    }
    const P = info.p ? pts : pts.filter(q => !q.term);
    if (P.length > 1 && !(info.p && !pts.some(q => q.term))) {
      const pts = P;
      const deg = {};
      const list = (info.p || S.split[n]) ? [] : spanTree(pts, n);
      if (info.p) {   // 電源 net 上的 label: 接到最近的 pin
        pts.forEach((q, i) => { if (!q.term) return;
          let b = -1, bd = 1e9; pts.forEach((r, j) => { if (!r.term) { const dd = Math.abs(r.x - q.x) + Math.abs(r.y - q.y); if (dd < bd) { bd = dd; b = j; } } });
          if (b >= 0) list.push(pts[i].id < pts[b].id ? [i, b] : [b, i]); });
      }
      for (const [a, b] of list) {
        const ek = n + '|' + pts[a].id + '|' + pts[b].id;
        const p1 = [pts[a].x, pts[a].y], p2 = [pts[b].x, pts[b].y];
        // 穩定繞線: 兩端都沒動的線沿用上次的路徑, 只有動到的線重新繞
        const c = S.rc && S.rc[ek];
        let path;
        if (S.wo[ek]) path = ovToPath(p1, p2, S.wo[ek]);
        else if (c && c.a[0] === p1[0] && c.a[1] === p1[1] && c.b[0] === p2[0] && c.b[1] === p2[1] && !pathHits(c.p, boxes)) path = c.p;
        else path = bestRoute(p1, p2, boxes, used, n, pinPts);
        if (!S.wo[ek] && !info.p) rcNew[ek] = {a: p1, b: p2, p: path};
        paths[ek] = path;
        for (let k = 0; k + 1 < path.length; k++) {
          used.push([n, path[k][0], path[k][1], path[k + 1][0], path[k + 1][1]]);
          if (!exp) {
            const hz = path[k][1] === path[k + 1][1];
            whits.push(`<line class="whit" data-t="seg" data-e="${esc(ek)}" data-k="${k}" style="cursor:${hz ? 'ns-resize' : 'ew-resize'}" x1="${path[k][0]}" y1="${path[k][1]}" x2="${path[k + 1][0]}" y2="${path[k + 1][1]}"/>`);
          }
        }
        if (info.p) { wires.push(`<polyline class="w" points="${path.map(q => q.join(',')).join(' ')}"/>`); if (GEO) for (let k = 0; k + 1 < path.length; k++) GEO.w.push([n, path[k][0], path[k][1], path[k + 1][0], path[k + 1][1]]); }
        else for (let k = 0; k + 1 < path.length; k++) nsegs.push([path[k][0], path[k][1], path[k + 1][0], path[k + 1][1]]);
        if (!exp && sel && sel.t === 'seg' && sel.e === ek)
          marks.push(`<polyline class="wsel" points="${path.map(q => q.join(',')).join(' ')}"/>`);
        deg[a] = (deg[a] || 0) + 1; deg[b] = (deg[b] || 0) + 1;
      }
    }
    if (!info.p) {
      // I/O label: 接到這個 net 現有線上「最順」的一點 (優先一條直線拉過去)
      const others = used.filter(u => u[0] !== n).map(u => u.slice(1));
      const opins = pinPts.filter(q => q[0] !== n).map(q => [q[1], q[2]]);
      for (const q of pts) {
        if (!q.term || !nsegs.length) continue;
        if (q.pin && !stubOf[q.pin]) continue;
        let best = null;
        for (const s of (q.pin ? [stubOf[q.pin]] : nsegs)) {
          const hz = s[1] === s[3];
          const A = hz ? [Math.min(Math.max(q.x, Math.min(s[0], s[2])), Math.max(s[0], s[2])), s[1]]
                       : [s[0], Math.min(Math.max(q.y, Math.min(s[1], s[3])), Math.max(s[1], s[3]))];
          const T0 = [q.x, q.y];
          const cands = (A[0] === q.x || A[1] === q.y) ? [[T0, A]] : [[T0, [A[0], q.y], A], [T0, [q.x, A[1]], A]];
          for (const c of cands) {
            const path = clean(c), cost = pathCost(path, boxes, others, opins) + (path.length > 2 ? 150 : 0);   // 課本畫法: 盡量一條直線接上
            if (!best || cost < best[0]) best = [cost, path];
          }
        }
        const path = best[1], ek = n + '|*|' + q.id;
        paths[ek] = path;
        if (path.length > 1) termDir[q.id.slice(1)] = VD(q.x - path[1][0], q.y - path[1][1]);
        for (let k = 0; k + 1 < path.length; k++) {
          used.push([n, path[k][0], path[k][1], path[k + 1][0], path[k + 1][1]]);
          nsegs.push([path[k][0], path[k][1], path[k + 1][0], path[k + 1][1]]);
          if (!exp) {
            const hz = path[k][1] === path[k + 1][1];
            whits.push(`<line class="whit" data-t="seg" data-e="${esc(ek)}" data-k="${k}" style="cursor:${hz ? 'ns-resize' : 'ew-resize'}" x1="${path[k][0]}" y1="${path[k][1]}" x2="${path[k + 1][0]}" y2="${path[k + 1][1]}"/>`);
          }
        }
        if (!exp && sel && sel.t === 'seg' && sel.e === ek)
          marks.push(`<polyline class="wsel" points="${path.map(z => z.join(',')).join(' ')}"/>`);
      }
      const req = pts.map(q => q.term ? [q.x, q.y, 0] : [q.px, q.py, 1]);
      const g = netGeometry(nsegs, req);
      for (const [x1, y1, x2, y2] of g.pieces) { wires.push(ln(x1, y1, x2, y2, 'w')); if (GEO) GEO.w.push([n, x1, y1, x2, y2]); }
      for (const [x, y] of g.dots) marks.push(`<circle cx="${x}" cy="${y}" r="3" fill="#111"/>`);
    }
    if (!info.p && !info.port && opts.nodes && !S.terms.some(t => t.net === n)) {
      const q = pts[0], [dx, dy] = DV[q.dir], o = S.nl[n] || [0, 0];
      let x, y, a;
      if (dx === 0) { x = q.x + 4; y = q.y + (dy > 0 ? 12 : -4); a = 'start'; }
      else { x = q.x + dx * 4; y = q.y - 4; a = dx > 0 ? 'start' : 'end'; }
      marks.push(`<g class="nl" data-t="nl" data-n="${esc(n)}" transform="translate(${o[0]},${o[1]})">${tx(x, y, n, a, 'tnode')}</g>`);
    }
  }
  for (const t of S.terms) {
    if (!np[t.net]) continue;
    let s = termSvg(t);
    if (!exp) s = `<circle class="hit" cx="${t.x}" cy="${t.y}" r="13"/>` + s;
    marks.push(`<g class="term" data-t="term" data-n="${esc(t.id)}">${s}</g>`);
    if (!exp && sel && sel.t === 'term' && sel.n === t.id) marks.push(`<rect class="sel" x="${t.x - 9}" y="${t.y - 9}" width="18" height="18"/>`);
  }
  const body = [], labs = [];
  M.forEach((d, i) => {
    const [ga] = rot(1, 0, d.rot), flipX = d.sx * ga < 0;
    const inner = d.svg.replace(/<text class="([^"]*)" x="([^"]*)" y="([^"]*)" text-anchor="([^"]*)"/g, (m, c, x, y, a) => {
      if (flipX && a !== 'middle') a = a === 'start' ? 'end' : 'start';
      return `<text class="${c}" x="${x}" y="${y}" text-anchor="${a}" transform="translate(${x},${y}) rotate(${-d.rot}) scale(${d.sx},1) translate(${-x},${-y})"`;
    });
    const hit = exp ? '' : `<rect class="hit" x="${-d.hw}" y="${-d.hh}" width="${2 * d.hw}" height="${2 * d.hh}"/>`;
    body.push(`<g class="dev" data-t="dev" data-i="${i}" transform="translate(${d.x},${d.y}) scale(${d.sx},1) rotate(${d.rot})">${hit}${inner}</g>`);
    d.labs.forEach((l, li) => {
      const [ax, ay] = tf(d, l.x, l.y);
      let a = l.a;
      if (a !== 'middle') a = (ax - d.x) < 0 || ((ax - d.x) === 0 && flipX) ? 'end' : 'start';
      let h = l.h.replace(/text-anchor="(start|end)"/g, `text-anchor="${a}"`);
      if (li === 0 && d.txt !== undefined) h = h.replace(/(<text class="tn"[^>]*>)[\s\S]*?(<\/text>)/, (m, g, e) => g + esc(d.txt) + e);
      labs.push(`<g class="lab" data-t="lab" data-i="${i}" transform="translate(${ax + d.lx},${ay + d.ly})">${h}</g>`);
    });
    if (!exp && sel && sel.t === 'dev' && sel.i === i) {
      const b = boxes[i];
      body.push(`<rect class="sel" x="${b[0] - 5}" y="${b[1] - 5}" width="${b[2] - b[0] + 10}" height="${b[3] - b[1] + 10}"/>`);
    }
  });
  if (!exp) S.rc = rcNew;
  return `<g id="content">${wires.join('')}${whits.join('')}${body.join('')}${marks.join('')}${labs.join('')}</g>`;
}
function draw() {
  const grid = opts.grid ? `<defs><pattern id="gp" width="10" height="10" patternUnits="userSpaceOnUse"><circle cx="0" cy="0" r="0.7" fill="#c9ced8"/></pattern></defs><rect x="-4000" y="-4000" width="10000" height="10000" fill="url(#gp)"/>` : '';
  svg.innerHTML = `<style>${CSS}</style>${grid}<text class="ttl" x="12" y="22" text-anchor="start">${esc(C.title)}</text>` + render(false);
  if (!lastView) fit();
  setView();
}
function shiftAll(dx, dy) {
  S.devs.forEach(d => { d.x += dx; d.y += dy; });
  for (const t of S.terms) { t.x += dx; t.y += dy; }
  for (const k in S.pw) { S.pw[k].x += dx; S.pw[k].y += dy; }
  for (const k in S.wo) {
    const o = S.wo[k]; let hz = o.h;
    o.cs = o.cs.map(c => { const v = c + (hz ? dx : dy); hz = !hz; return v; });
  }
}
function fit() {
  const bb = document.getElementById('content').getBBox();
  // 剛載入時把電路移到左上角; 之後拖出邊界只把畫布往外擴, 不移動電路
  if (fitAll) {
    const dx = snap(40 - bb.x), dy = snap(60 - bb.y);
    if (dx || dy) { shiftAll(dx, dy); document.getElementById('content').outerHTML = render(false); }
  }
  fitAll = false;
  const b2 = document.getElementById('content').getBBox();
  const x0 = Math.min(0, snap(b2.x - 40)), y0 = Math.min(0, snap(b2.y - 45));
  lastView = [x0, y0, Math.max(600, b2.x + b2.width + 220) - x0, Math.max(420, b2.y + b2.height + 160) - y0];
}
function setView() {
  svg.setAttribute('viewBox', lastView.join(' '));
  const tt = svg.querySelector('text.ttl');
  if (tt) { tt.setAttribute('x', lastView[0] + 12); tt.setAttribute('y', lastView[1] + 22); }
  svg.setAttribute('width', lastView[2] * zoom);
  svg.setAttribute('height', lastView[3] * zoom);
}
function commit() { save(); lastView = null; draw(); updBtns(); }
function selNet() {
  if (!sel) return null;
  if (sel.t === 'seg') return sel.e.split('|')[0];
  if (sel.t === 'term') { const t = findTerm(sel.n); return t && t.net; }
  if (sel.t === 'nl') return sel.n;
  return null;
}
function updBtns() {
  const $ = id => document.getElementById(id);
  // 復原後選取的東西可能已不存在
  if (sel && ((sel.t === 'term' && !findTerm(sel.n)) || (sel.t === 'seg' && !paths[sel.e]))) { sel = null; draw(); }
  $('b-undo').disabled = !undo.length;
  $('b-redo').disabled = !redo.length;
  $('b-rot').disabled = !(sel && sel.t === 'dev');
  $('b-flip').disabled = !(sel && (sel.t === 'dev' || sel.t === 'term' || sel.t === 'pw'));
  $('b-text').disabled = !(sel && (sel.t === 'term' || sel.t === 'lab'));
  $('b-shape').disabled = $('b-io').disabled = !(sel && sel.t === 'term');
  $('b-add').disabled = !selNet();
  $('b-split').disabled = !(selNet() && !C.nets[selNet()].p);
  $('b-del').disabled = !(sel && ((sel.t === 'term' && !sel.n.startsWith('p:')) || (sel.t === 'seg' && S.wo[sel.e]) || (sel.t === 'pw' && S.pw[sel.n])));
  $('info').textContent = !sel ? '' :
    sel.t === 'dev' ? '元件: ' + C.devs[sel.i].name :
    sel.t === 'term' ? (t => 'label: ' + t.text + ' (' + (t.io === 'in' ? '輸入' : '輸出') + ', net ' + t.net + ')')(findTerm(sel.n)) :
    sel.t === 'lab' ? '名稱: ' + C.devs[sel.i].name :
    sel.t === 'pw' ? '電源符號: ' + sel.n.split(':')[0] + (S.pw[sel.n] ? ' (已移動, Delete 回原位)' : '') :
    sel.t === 'seg' ? '連線: ' + sel.e.split('|')[0] + (S.wo[sel.e] ? ' (手動)' : ' (自動)') : '節點: ' + sel.n;
}

// ---------------------------------------------------------------- interaction
function svgPt(e) { const p = svg.createSVGPoint(); p.x = e.clientX; p.y = e.clientY; return p.matrixTransform(svg.getScreenCTM().inverse()); }
function pwOf(id) {
  if (S.pw[id]) return S.pw[id];
  const np = pinPoints(devs());
  for (const n in np) for (const q of np[n]) if (q.id === id) return {x: q.x, y: q.y, dir: q.dir};
  return {x: 0, y: 0, dir: 'u'};
}
function getPos(t) {
  if (t.t === 'pw') { const w = pwOf(t.n); return [w.x, w.y]; }
  if (t.t === 'dev') return [S.devs[t.i].x, S.devs[t.i].y];
  if (t.t === 'lab') return [S.devs[t.i].lx, S.devs[t.i].ly];
  if (t.t === 'term') { const m = findTerm(t.n); return [m.x, m.y]; }
  return (S.nl[t.n] || [0, 0]).slice();
}
function setPos(t, x, y) {
  if (t.t === 'dev') { S.devs[t.i].x = x; S.devs[t.i].y = y; }
  else if (t.t === 'lab') { S.devs[t.i].lx = x; S.devs[t.i].ly = y; }
  else if (t.t === 'term') { const m = findTerm(t.n); m.x = x; m.y = y; }
  else if (t.t === 'pw') S.pw[t.n] = Object.assign({}, pwOf(t.n), {x, y});
  else S.nl[t.n] = [x, y];
}
function moveSeg(e, k, base, delta) {
  // 平移第 k 段; 接到元件 pin 的第一/最後段先插一個轉折;
  // 接到 I/O label 的那一端則把 label 一起移動
  const [, ida, idb] = e.split('|');
  if (ida === '*') {       // I/O label 的線: 平移 = 把 label 往垂直方向推
    const t = findTerm(idb.slice(1)), hz = base[k][1] === base[k + 1][1];
    if (hz) t.y = base[0][1] + delta; else t.x = base[0][0] + delta;
    return;
  }
  const ta = ida.startsWith('T') ? findTerm(ida.slice(1)) : null;
  const tb = idb.startsWith('T') ? findTerm(idb.slice(1)) : null;
  let p = base.map(q => q.slice());
  if (k === 0 && !ta) { p.unshift(p[0].slice()); k = 1; }
  if (k === p.length - 2 && !tb) { p.push(p[p.length - 1].slice()); }
  const hz = p[k][1] === p[k + 1][1], ax = hz ? 1 : 0;
  let c = p[k][ax] + delta;
  // 接到元件 pin 的那端: 最多拉到 pin 本身, 不能拉進元件裡
  const pinOf = id => { for (const q of (pinPoints(devs())[e.split('|')[0]] || [])) if (q.id === id) return q; return null; };
  for (const [id, end] of [[ida, base[0]], [idb, base[base.length - 1]]]) {
    const q = !id.startsWith('T') && pinOf(id);
    if (!q || q.x !== end[0] || q.y !== end[1]) continue;
    const dv = DV[q.dir][ax];
    if (dv !== 0 && ((k === 1 && end === base[0]) || (k === p.length - 3 && end === base[base.length - 1]))) {
      const lim = ax ? q.py : q.px;
      if ((c - lim) * dv < 0) c = lim;
    }
  }
  p[k][ax] = c; p[k + 1][ax] = c;
  if (ta && k === 0) { ta.x = p[0][0]; ta.y = p[0][1]; }
  if (tb && k + 1 === p.length - 1) { tb.x = p[k + 1][0]; tb.y = p[k + 1][1]; }
  S.wo[e] = pathToOv(p);
}
let lastDown = null;
svg.addEventListener('pointerdown', e => {
  hideEd(true);
  const g = e.target.closest('[data-t]');
  if (!g) { sel = null; draw(); updBtns(); return; }
  const t = {t: g.dataset.t, i: g.dataset.i !== undefined ? +g.dataset.i : undefined, n: g.dataset.n, e: g.dataset.e, k: +g.dataset.k};
  // 雙擊 (畫面每次重畫, 所以自己判斷): 編輯文字
  const id = JSON.stringify(t), now = Date.now();
  if (lastDown && lastDown.id === id && now - lastDown.time < 400 && (t.t === 'term' || t.t === 'lab')) {
    lastDown = null; sel = t; draw(); updBtns(); editText(); e.preventDefault(); return;
  }
  lastDown = {id, time: now};
  sel = t;
  const p = svgPt(e);
  drag = {t, p0: [p.x, p.y], before: JSON.stringify(S), moved: false};
  if (t.t === 'seg') { drag.base = paths[t.e].map(q => q.slice()); drag.hz = drag.base[t.k][1] === drag.base[t.k + 1][1]; }
  else drag.o = getPos(t);
  svg.setPointerCapture(e.pointerId);
  draw(); updBtns();
  e.preventDefault();
});
svg.addEventListener('pointermove', e => {
  if (!drag) return;
  const p = svgPt(e);
  if (drag.t.t === 'seg') {
    const d = snap(drag.hz ? p.y - drag.p0[1] : p.x - drag.p0[0]);
    if (d === drag.last || (!drag.moved && d === 0)) return;
    drag.last = d; drag.moved = true;
    S = JSON.parse(drag.before);
    moveSeg(drag.t.e, drag.t.k, drag.base, d);
    draw(); updBtns();
    return;
  }
  const x = snap(drag.o[0] + p.x - drag.p0[0]), y = snap(drag.o[1] + p.y - drag.p0[1]);
  const cur = getPos(drag.t);
  if (cur[0] === x && cur[1] === y) return;
  drag.moved = true;
  setPos(drag.t, x, y);
  draw();
  if (drag.t.t === 'term' && autoDir(drag.t.n)) draw();
});
function endDrag() {
  if (!drag) return;
  if (drag.moved) { undo.push(drag.before); redo = []; commit(); }
  drag = null;
}
svg.addEventListener('pointerup', endDrag);
svg.addEventListener('pointercancel', endDrag);
function autoDir(id) {
  // 文字放在 label 線的反方向 (由上一次繞線結果決定)
  const t = findTerm(id), d = termDir[id];
  if (d && d !== t.dir) { t.dir = d; return true; }
  return false;
}
function rotSel(dr) {
  if (!sel || sel.t !== 'dev') return;
  snapshot(); const d = S.devs[sel.i]; d.rot = ((d.rot + dr) % 360 + 360) % 360; commit();
}
function flipSel() {
  if (!sel) return;
  if (sel.t === 'dev') { snapshot(); S.devs[sel.i].sx *= -1; commit(); }
  else if (sel.t === 'term') { snapshot(); const t = findTerm(sel.n); t.dir = {r: 'd', d: 'l', l: 'u', u: 'r'}[t.dir]; commit(); }
  else if (sel.t === 'pw') { snapshot(); const w = Object.assign({}, pwOf(sel.n)); w.dir = {u: 'r', r: 'd', d: 'l', l: 'u'}[w.dir]; S.pw[sel.n] = w; commit(); }
}
function cycleShape() {
  if (!sel || sel.t !== 'term') return;
  snapshot(); const t = findTerm(sel.n); t.shape = {o: 'flag', flag: 'text', text: 'o'}[t.shape] || 'o'; commit();
}
function toggleIO() {
  if (!sel || sel.t !== 'term') return;
  snapshot(); const t = findTerm(sel.n); t.io = t.io === 'in' ? 'out' : 'in'; if (t.shape === 'o') t.shape = 'flag'; commit();
}
function addLabel() {
  const n = selNet(); if (!n) return;
  snapshot();
  let x, y, dir = 'r';
  if (sel.t === 'seg') {
    const p = paths[sel.e], a = p[sel.k], b = p[sel.k + 1];
    if (a[1] === b[1]) { x = snap((a[0] + b[0]) / 2); y = a[1] - 30; dir = 'u'; }
    else { x = a[0] + 30; y = snap((a[1] + b[1]) / 2); dir = 'r'; }
  } else if (sel.t === 'term') { const t = findTerm(sel.n); x = t.x; y = t.y + 40; dir = t.dir; }
  else { const q = pinPoints(devs())[n][0]; x = q.x + 30; y = q.y - 30; }
  const t = {id: 'u' + (S.uid++), net: n, x, y, dir, text: n, shape: 'flag',
             io: C.nets[n].port ? guessIO(n) : 'out'};
  S.terms.push(t);
  sel = {t: 'term', n: t.id};
  commit();
}
function delSel() {
  if (!sel) return;
  if (sel.t === 'term' && !sel.n.startsWith('p:')) { snapshot(); S.terms = S.terms.filter(t => t.id !== sel.n); sel = null; commit(); }
  else if (sel.t === 'seg' && S.wo[sel.e]) { snapshot(); delete S.wo[sel.e]; commit(); }
  else if (sel.t === 'pw' && S.pw[sel.n]) { snapshot(); delete S.pw[sel.n]; commit(); }
}
// ---- 文字編輯 (頁面內輸入框)
const ed = document.getElementById('ed');
let edTarget = null;
function editText() {
  if (!sel || (sel.t !== 'term' && sel.t !== 'lab')) return;
  const g = sel.t === 'term' ? svg.querySelector(`.term[data-n="${window.CSS.escape(sel.n)}"]`)
                             : svg.querySelector(`.lab[data-i="${sel.i}"]`);
  if (!g) return;
  const r = g.getBoundingClientRect();
  edTarget = Object.assign({}, sel);
  ed.value = sel.t === 'term' ? findTerm(sel.n).text : (S.devs[sel.i].txt !== undefined ? S.devs[sel.i].txt : C.devs[sel.i].name);
  ed.style.left = Math.max(4, r.left - 4) + 'px'; ed.style.top = (r.top + r.height / 2 - 13) + 'px';
  ed.style.display = 'block'; ed.focus(); ed.select();
}
function hideEd(apply) {
  if (ed.style.display !== 'block') return;
  ed.style.display = 'none';
  const tg = edTarget; edTarget = null;
  if (!apply || !tg) return;
  const v = ed.value.trim(); if (!v) return;
  snapshot();
  if (tg.t === 'term') findTerm(tg.n).text = v; else S.devs[tg.i].txt = v;
  commit();
}
ed.addEventListener('keydown', e => {
  e.stopPropagation();
  if (e.key === 'Enter') hideEd(true); else if (e.key === 'Escape') hideEd(false);
});
ed.addEventListener('blur', () => hideEd(true));

document.addEventListener('keydown', e => {
  if (e.target.tagName === 'INPUT' || e.target.tagName === 'SELECT') return;
  const k = e.key.toLowerCase();
  if ((e.metaKey || e.ctrlKey) && k === 'z') { e.preventDefault(); e.shiftKey ? doRedo() : doUndo(); return; }
  if ((e.metaKey || e.ctrlKey) && k === 'y') { e.preventDefault(); doRedo(); return; }
  if (e.metaKey || e.ctrlKey || e.altKey) return;
  if (k === 'r') rotSel(e.shiftKey ? -90 : 90);
  else if (k === 'f' || k === 'm') flipSel();
  else if (k === 's') cycleShape();
  else if (k === 'i') toggleIO();
  else if (k === 'l') addLabel();
  else if (k === 'g') toggleSplit();
  else if (k === 'enter') { e.preventDefault(); editText(); }
  else if (k === 'delete' || k === 'backspace') { e.preventDefault(); delSel(); }
  else if (k === 'escape') { sel = null; draw(); updBtns(); }
  else if (sel && k.startsWith('arrow') && sel.t !== 'seg') {
    e.preventDefault();
    const st = e.shiftKey ? 20 : GRID, v = {arrowup: [0, -st], arrowdown: [0, st], arrowleft: [-st, 0], arrowright: [st, 0]}[k];
    snapshot(); const p = getPos(sel); setPos(sel, p[0] + v[0], p[1] + v[1]); commit();
  }
});

// ---------------------------------------------------------------- toolbar
const $ = id => document.getElementById(id);
$('b-rot').onclick = () => rotSel(90);
$('b-flip').onclick = flipSel;
$('b-undo').onclick = doUndo;
$('b-redo').onclick = doRedo;
$('b-text').onclick = editText;
$('b-shape').onclick = cycleShape;
$('b-io').onclick = toggleIO;
$('b-add').onclick = addLabel;
$('b-split').onclick = toggleSplit;
$('b-del').onclick = delSel;
$('allshape').onchange = e => {
  const v = e.target.value; e.target.value = ''; if (!v) return;
  snapshot(); for (const t of S.terms) t.shape = v; commit();
};
$('b-autow').onclick = () => { snapshot(); S.wo = {}; S.rc = {}; commit(); };
$('b-reset').onclick = () => { snapshot(); freshState(); sel = null; fitAll = true; commit(); };
$('b-zi').onclick = () => { zoom = Math.min(3, zoom * 1.2); setView(); };
$('b-zo').onclick = () => { zoom = Math.max(0.3, zoom / 1.2); setView(); };
$('o-grid').onchange = e => { opts.grid = e.target.checked; draw(); };
$('o-nodes').onchange = e => { opts.nodes = e.target.checked; draw(); };
function download(name, text, type) {
  const a = document.createElement('a');
  a.href = URL.createObjectURL(new Blob([text], {type}));
  a.download = name; document.body.appendChild(a); a.click(); a.remove();
  setTimeout(() => URL.revokeObjectURL(a.href), 1000);
}
const base = () => DATA.file.replace(/\.[^.]*$/, '') + (DATA.circuits.length > 1 ? '_' + C.name : '');
$('b-svg').onclick = () => {
  const bb = document.getElementById('content').getBBox();
  const x0 = Math.floor(bb.x - 20), y0 = 0, W = Math.ceil(bb.width + 40), H = Math.ceil(bb.y + bb.height + 20);
  const out = `<svg xmlns="http://www.w3.org/2000/svg" width="${W}" height="${H}" viewBox="${x0} ${y0} ${W} ${H}" font-family="Helvetica, Arial, sans-serif"><style>${CSS}</style><rect x="${x0}" y="${y0}" width="${W}" height="${H}" fill="white"/><text class="ttl" x="${x0 + 12}" y="22" text-anchor="start">${esc(C.title)}</text>${render(true)}</svg>`;
  download(base() + '.svg', out, 'image/svg+xml');
};
$('b-json').onclick = () => download(base() + '_layout.json', JSON.stringify({file: DATA.file, circuit: C.name, layout: exportState()}, null, 1), 'application/json');
$('b-load').onclick = () => $('f-load').click();
$('f-load').onchange = e => {
  const f = e.target.files[0]; if (!f) return;
  f.text().then(t => { try { const o = JSON.parse(t); snapshot(); importState(o.layout || o); fitAll = true; commit(); } catch (err) { alert('JSON 格式錯誤: ' + err); } });
  e.target.value = '';
};
// ---------------------------------------------------------------- → 畫圖頁 (反向: 改電路後產生 netlist)
const PWROT = {v: {u: 0, r: 90, d: 180, l: 270}, g: {d: 0, l: 90, u: 180, r: 270}};
function checkDraw(wires, expect) {
  // 用畫圖頁同樣的規則 (端點相碰 / T 字接到線中間 / 同名相連) 檢查: 有沒有短路或斷開
  const par = new Map(), K = (x, y) => x + ',' + y;
  const f = k => { if (!par.has(k)) par.set(k, k); while (par.get(k) !== k) { par.set(k, par.get(par.get(k))); k = par.get(k); } return k; };
  const uni = (a, b) => { a = f(a); b = f(b); if (a !== b) par.set(a, b); };
  const pts = expect.map(e => [e[0], e[1]]);
  wires.forEach(w => { uni(K(w[0], w[1]), K(w[2], w[3])); pts.push([w[0], w[1]], [w[2], w[3]]); });
  const on = (w, x, y) => (w[1] === w[3] && y === w[1] && x > Math.min(w[0], w[2]) && x < Math.max(w[0], w[2])) ||
                          (w[0] === w[2] && x === w[0] && y > Math.min(w[1], w[3]) && y < Math.max(w[1], w[3]));
  wires.forEach(w => pts.forEach(([x, y]) => { if (on(w, x, y)) uni(K(x, y), K(w[0], w[1])); }));
  expect.forEach(([x, y, n, named]) => { f(K(x, y)); if (named) uni(K(x, y), 'name:' + n.toLowerCase()); });
  const byRoot = new Map(), roots = new Map();
  expect.forEach(([x, y, n]) => {
    const r = f(K(x, y));
    (byRoot.get(r) || byRoot.set(r, new Set()).get(r)).add(n);
    (roots.get(n) || roots.set(n, new Set()).get(n)).add(r);
  });
  const shorted = new Set(), split = new Set();
  byRoot.forEach(set => { if (set.size > 1) set.forEach(n => shorted.add(n)); });
  roots.forEach((set, n) => { if (set.size > 1) split.add(n); });
  return {shorted, split};
}
function mergeRuns(segs) {
  // 同一條 net 在直線中間被切成兩段 (例如在別條線經過的地方) -> 合回一段, 交叉才不會被當成相連
  let ws = segs.map(w => w.slice());
  for (let changed = true; changed;) {
    changed = false;
    const ends = new Map();
    ws.forEach((w, i) => [w[0] + ',' + w[1], w[2] + ',' + w[3]].forEach(k => (ends.get(k) || ends.set(k, []).get(k)).push(i)));
    for (const [k, ids] of ends) {
      if (ids.length !== 2) continue;
      const a = ws[ids[0]], b = ws[ids[1]], ha = a[1] === a[3], hb = b[1] === b[3];
      if (ha !== hb) continue;
      const [x, y] = k.split(',').map(Number);
      const xs = [a[0], a[2], b[0], b[2]], ys = [a[1], a[3], b[1], b[3]];
      const m = ha ? [Math.min(...xs), y, Math.max(...xs), y] : [x, Math.min(...ys), x, Math.max(...ys)];
      ws = ws.filter((_, i) => i !== ids[0] && i !== ids[1]); ws.push(m); changed = true; break;
    }
  }
  return ws;
}
function toDraw() {
  GEO = {w: [], pw: []};
  let geo;
  try { render(true); } finally { geo = GEO; GEO = null; }
  const byNet = new Map();
  geo.w.forEach(w => { if (!(w[1] === w[3] && w[2] === w[4])) (byNet.get(w[0]) || byNet.set(w[0], []).get(w[0])).push(w.slice(1)); });
  geo.w = [];
  byNet.forEach((segs, n) => mergeRuns(segs).forEach(w => geo.w.push([n, ...w])));
  const M = devs(), np = pinPoints(M);
  const pins = [];      // 每個看得到的 pin: 位置 / net / 朝外方向
  M.forEach(d => d.pins.forEach(pn => { if (!pn) return; const [px, py] = tf(d, pn.x, pn.y); pins.push({x: px, y: py, net: pn.net, dir: tdir(d, pn.dir)}); }));
  const build = (bad, lab) => {
    const parts = M.map(d => {
      const dr = d.draw || {key: 'raw', props: {name: d.name}};
      const p = {key: dr.key, x: d.x, y: d.y, rot: ((d.rot % 360) + 360) % 360, sx: d.sx, p: JSON.parse(JSON.stringify(dr.props))};
      if (dr.sym) p.sym = dr.sym;
      return p;
    });
    const wires = geo.w.filter(w => !bad.has(w[0])).map(w => w.slice(1));
    const expect = pins.map(q => [q.x, q.y, q.net, false]);
    const add = (key, x, y, r, props, net) => { parts.push({key, x, y, rot: r, sx: 1, p: props}); expect.push([x, y, net, true]); };
    const pwPart = (info, net, x, y, dir) => add(info.p === 'v' ? 'vdd' : 'gnd', x, y, PWROT[info.p][dir] || 0,
                                                 info.p === 'v' ? {name: net, volt: '1.8'} : {name: net}, net);
    geo.pw.forEach(s => { if (!bad.has(s.net)) pwPart(C.nets[s.net], s.net, s.x, s.y, s.dir); });
    const termNets = new Set();
    S.terms.forEach(t => {
      const info = C.nets[t.net];
      if (!np[t.net] || !info || info.p || bad.has(t.net)) return;
      termNets.add(t.net);
      add('port', t.x, t.y, 0, {name: t.net, dir: t.io === 'out' ? 'out' : 'in'}, t.net);
    });
    const first = new Set();
    pins.forEach(q => {
      const n = q.net, info = C.nets[n];
      if (bad.has(n)) {               // 這條 net 改用標示: 每個 pin 放電源符號 / port / net 名稱
        if (info.p) pwPart(info, n, q.x, q.y, q.dir);
        else if (info.port && !first.has(n)) add('port', q.x, q.y, 0, {name: n, dir: guessIO(n) === 'out' ? 'out' : 'in'}, n);
        else add('label', q.x, q.y, 0, {name: n}, n);
      } else if (lab.has(n)) add('label', q.x, q.y, 0, {name: n}, n);
      else if (!info.p && !info.port && !termNets.has(n) && !first.has(n)) add('label', q.x, q.y, 0, {name: n}, n);   // 保留內部 net 的名稱
      first.add(n);
    });
    return {parts, wires, expect};
  };
  const bad = new Set(), lab = new Set();
  let res;
  for (let it = 0; it < 8; it++) {
    res = build(bad, lab);
    const c = checkDraw(res.wires, res.expect);
    if (!c.shorted.size && !c.split.size) break;
    c.shorted.forEach(n => bad.add(n)); c.split.forEach(n => lab.add(n));
  }
  const top = C.name === 'TOP';
  return {
    from: DATA.file + (DATA.circuits.length > 1 ? ' : ' + C.name : ''), fixed: [...bad, ...lab],
    parts: res.parts, wires: res.wires,
    opt: {name: top ? DATA.file.replace(/\.[^.]*$/, '') : C.name, mode: top ? 'top' : 'subckt',
          ports: top ? '' : (C.ports || []).join(' '), pp: true, vs: false, extra: top ? (C.extra || []).join('\n') : ''}};
}
function sendToDraw(replace) {
  const o = toDraw();
  o.id = Date.now() + ':' + Math.random();
  const js = JSON.stringify(o);
  // 三種管道 (瀏覽器對本機檔案的限制不同): localStorage / window.name / postMessage
  try { localStorage.setItem('hspice2sch:draw:import', js); } catch (e) {}
  if (o.fixed.length) console.log('改用 net 名稱標示 (避免線碰在一起造成短路):', o.fixed.join(', '));
  if (!DATA.draw) { download(base() + '_draw.json', js, 'application/json'); return; }
  if (replace) { window.name = 'hspice2sch:' + js; location.replace(DATA.draw); return; }
  const w = window.open(DATA.draw, '_blank');
  if (!w) { download(base() + '_draw.json', js, 'application/json'); alert('瀏覽器擋住了新分頁: 已下載 JSON, 請在畫圖頁按「開啟 (JSON)」'); return; }
  let n = 0;
  const t = setInterval(() => { try { w.postMessage({type: 'hspice2sch-import', data: js}, '*'); } catch (e) {} if (++n > 40) clearInterval(t); }, 250);
  window.addEventListener('message', e => { if (e.data && e.data.type === 'hspice2sch-ack' && e.data.id === o.id) clearInterval(t); });
}
$('b-todraw').onclick = () => sendToDraw(false);
function loadCircuit(k) {
  C = DATA.circuits[k]; fitAll = true; sel = null; undo = []; redo = []; lastView = null;
  let o = null;
  try { o = JSON.parse(localStorage.getItem(key()) || 'null'); } catch (e) {}
  importState(o);
  draw(); updBtns();
}
DATA.circuits.forEach((c, k) => { const op = document.createElement('option'); op.value = k; op.textContent = c.name + ' (' + c.devs.length + ')'; $('circ').appendChild(op); });
$('circ').style.display = DATA.circuits.length > 1 ? '' : 'none';
$('circ').onchange = e => loadCircuit(+e.target.value);
let autoDone = true;
try { autoDone = !DATA.auto || localStorage.getItem('hspice2sch:auto') === DATA.auto.token; } catch (e) {}
if (!autoDone) {        // 從面板 / draw('x.sp') 開: 直接把電路搬到畫圖頁 (只做一次)
  try { localStorage.setItem('hspice2sch:auto', DATA.auto.token); } catch (e) {}
  $('circ').value = DATA.auto.cell; loadCircuit(DATA.auto.cell);
  sendToDraw(true);
} else loadCircuit(0);
</script></body></html>
'''

# 反向畫圖頁樣板 (--draw); __CSS__/__BOOK__/__LIB__ 由 write_draw 代入
# === UI BEGIN (共用頁首樣式與中 / EN 語言切換) ===
UI_CSS = r'''/* hspice2sch 共用: 深色頁首、語言切換 */
.i18n-tg{display:inline-flex;border:1px solid #46536b;border-radius:7px;overflow:hidden;flex:none}
.i18n-tg button{border:none!important;background:transparent!important;color:#aeb8c9!important;padding:4px 10px!important;font:600 12px -apple-system,"Segoe UI",sans-serif!important;cursor:pointer;margin:0!important;border-radius:0!important;height:auto!important;box-shadow:none!important}
.i18n-tg button.on{background:#2563eb!important;color:#fff!important}
.i18n-tg button:not(.on):hover{color:#fff!important;background:#2f3a4d!important}
.hs-top{display:flex;align-items:center;gap:12px;background:#1f2633;color:#fff;padding:10px 18px;font:13px -apple-system,"Segoe UI","PingFang TC","Microsoft JhengHei",sans-serif}
.hs-top .logo{font-weight:700;font-size:15px;letter-spacing:.3px;white-space:nowrap}
.hs-top .logo b{color:#8fb4ff}
.hs-top .logo i{font-style:normal;font-weight:500;color:#dfe5ef}
.hs-top .sub{color:#aeb8c9;font-size:12px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.hs-top .sp{flex:1}
.hs-top a,.hs-top .hb{background:#2f3a4d;border:1px solid #46536b;color:#e6ebf3;border-radius:6px;padding:5px 12px;font-size:12.5px;cursor:pointer;text-decoration:none;white-space:nowrap}
.hs-top a:hover,.hs-top .hb:hover{filter:brightness(1.15)}'''

I18N_JS = r'''/* ===== hspice2sch 介面語言 (中文 / English) =====
   頁面照常用中文寫; 選 English 時, 載入後 (以及之後動態產生的文字) 依字典換成英文。
   畫布 (#cv)、<pre>、輸入框內容 (使用者資料) 不翻譯。 */
const I18N = (() => {
'use strict';
const KEY = 'hspice2sch:lang';
let lang = '';
try { lang = localStorage.getItem(KEY) || ''; } catch (e) {}
if (lang !== 'zh' && lang !== 'en') lang = '__LANG__' === 'en' ? 'en' : 'zh';
const CJK = /[　-〿㐀-鿿＀-￯]/;

// ---------------------------------------------------------------- 字典 (整句 / 片語)
const D = {
// 共用
'說明': 'Help', '? 說明': '? Help', '操作說明': 'How to use', '語言': 'Language', '中文': '中文',
'複製': 'Copy', '刪除': 'Delete', '取消': 'Cancel', '名稱': 'Name', '設定': 'Settings', '自動': 'Auto', '其他': 'Other',
'已複製': 'Copied', '已複製 ✓': 'Copied ✓', '已複製到剪貼簿': 'Copied to clipboard', '格點': 'Grid', '縮小': 'Zoom out', '放大': 'Zoom in',
'復原': 'Undo', '重做': 'Redo', '旋轉': 'Rotate', '鏡像': 'Mirror', '輸入': 'Input', '輸出': 'Output', '雙向': 'Bidirectional', '方向': 'Direction',
'個元件': 'parts', '條線': 'wires', '錯誤': 'Error', '週期': 'Period', '週期性': 'Periodic', '非週期': 'Non-periodic', '直流': 'DC',
'Sedra/Smith 風格': 'Sedra/Smith style', 'Razavi 風格': 'Razavi style', '風格': 'style',
// 畫圖頁: 標題 / 工具列
'畫電路 → HSPICE netlist': 'Draw circuit → HSPICE netlist', '· 畫電路 → HSPICE netlist': '· Draw circuit → HSPICE netlist',
'⬚ 選取': '⬚ Select', '✎ 畫線': '✎ Wire', '⟳ 旋轉': '⟳ Rotate', '⇋ 鏡像': '⇋ Mirror', '⧉ 複製': '⧉ Duplicate', '✕ 刪除': '✕ Delete',
'↶ 復原': '↶ Undo', '↷ 重做': '↷ Redo', '標 W/L 與值': 'Show W/L & values', '開啟 JSON': 'Open JSON', '存檔 JSON': 'Save JSON',
'匯出 SVG': 'Export SVG', '全部清除': 'Clear all', '清除整張圖': 'Clear the whole drawing',
'E 或 Shift+R: 每按一次轉 45° (兩腳元件)': 'E or Shift+R: rotate 45° per press (two-pin parts)',
// 畫圖頁: 側欄
'元件屬性': 'Part properties', '(點選一個元件)': '(select a part)', 'Netlist 設定': 'Netlist settings', '電路名稱': 'Circuit name',
'輸出形式': 'Output form', '.subckt (port 當成腳位)': '.subckt (ports become pins)', '頂層電路 (可直接模擬)': 'Top level (ready to simulate)',
'腳位順序': 'Pin order', '空白 = 自動 (輸入, 輸出, 電源)': 'blank = auto (inputs, outputs, supplies)',
'VDD / 非 0 的地也列為 .subckt 腳位': 'Also list VDD / non-0 grounds as .subckt pins', '頂層: VDD 沒接電壓源時自動加上': 'Top level: add a VDD source automatically',
'其他指令 (.lib / .model / .tran …, 放在最後)': 'Other statements (.lib / .model / .tran …, placed at the end)',
'⤓ 下載 .sp': '⤓ Download .sp', '下載 .sp': 'Download .sp', '種類': 'Type', '大小': 'Size', '標準': 'Standard', '小': 'Small', 'S 鍵切換': 'S key toggles',
'阻值': 'Resistance', '電容值': 'Capacitance', '電感值': 'Inductance', '值 (DC / PULSE / SIN …)': 'Value (DC / PULSE / SIN …)', '值 (DC …)': 'Value (DC …)',
'增益': 'Gain', '轉導 gm (A/V)': 'Transconductance gm (A/V)', '控制電流的電壓源 (量它的電流)': 'Controlling V source (its current is sensed)',
'電流增益': 'Current gain', '轉阻 (V/A)': 'Transresistance (V/A)', 'node 之後的內容 (subckt 名 / model / 參數)': 'Text after the nodes (subckt / model / params)',
'電源名稱': 'Supply name', '電壓 (頂層自動加電源)': 'Voltage (top level adds a source)', '名稱 (0 = 全域地)': 'Name (0 = global ground)',
'port 名稱': 'Port name', 'net 名稱': 'Net name', 'bulk (空白=自動)': 'bulk (blank = auto)', '其他 (m=2 …)': 'Other (m=2 …)',
'⏱ 波形編輯…': '⏱ Edit waveform…', '用圖形介面設定 PULSE / SIN / PWL / PAT … 波形': 'Set up PULSE / SIN / PWL / PAT … waveforms graphically',
'⚠ 設定有問題': '⚠ Settings have errors',
// 畫圖頁: 元件庫
'電晶體': 'Transistors', '被動元件': 'Passives', '電源 / 放大器': 'Sources / amplifiers', '連接': 'Connections',
'電阻 R': 'Resistor R', '電容 C': 'Capacitor C', '小電阻 R': 'Small resistor R', '小電容 C': 'Small capacitor C', '電感 L': 'Inductor L',
'直流電壓源': 'DC voltage source', '訊號源': 'Signal source', '電流源 I': 'Current source I', '二極體 D': 'Diode D',
'相依電壓源 E': 'VCVS E', '相依電流源 G': 'VCCS G', '電流控制電流源 F': 'CCCS F', '電流控制電壓源 H': 'CCVS H', '運算放大器': 'Op-amp',
'電源 VDD': 'Supply VDD', '地 GND': 'Ground GND', '輸入/輸出 port': 'I/O port',
// 畫圖頁: 狀態列 / 訊息
'選取': 'Select', '畫線': 'Wire', '放置': 'Place', '先橫': 'H first', '先直': 'V first', '45° 斜線': '45° diagonal',
'點轉折點或終點': 'click corners or the end point', '空白鍵切換 先橫 / 先直 / 45°': 'Space cycles H-first / V-first / 45°',
'雙擊 / Esc 結束': 'double-click / Esc to finish', '點起點 (pin、線或空白處)': 'click a start point (pin, wire or empty space)',
'點一下放置': 'click to place', 'R 旋轉': 'R rotate', 'E 轉 45°': 'E rotate 45°', 'F 鏡像': 'F mirror', 'Esc 結束': 'Esc to stop',
'拖曳移動': 'drag to move', 'Delete 刪除': 'Delete removes', '點選或框選': 'click or box-select', '拖曳名稱文字可移動位置': 'drag a name label to move it',
'已選': 'Selected', '只有電阻 / 電容可調大小': 'Only resistors / capacitors can change size',
'只有兩腳元件 (R / C / L / D / 電源) 可轉 45°': 'Only two-pin parts (R / C / L / D / sources) rotate by 45°',
'元件底下有接點, 線沒有剪 (請先移開或改接)': 'A junction is under the part, so the wire was not cut (move it or rewire first)',
'已下載': 'Downloaded', '已開啟': 'Opened', '已匯入': 'Imported', '已套用波形到': 'Waveform applied to',
'不是這個畫圖頁存的 JSON 檔': 'This is not a JSON file saved by this drawing page',
'清除畫布上全部元件和線? (可用「復原」救回)': 'Clear every part and wire on the canvas? (Undo brings them back)',
'.subckt 沒有任何腳位: 請放「輸入/輸出 port」': '.subckt has no pins: place an "I/O port"',
// 編輯頁
'旋轉 ⟳': 'Rotate ⟳', '鏡像 ⇋': 'Mirror ⇋', '復原 ↶': 'Undo ↶', '重做 ↷': 'Redo ↷', '改文字': 'Edit text', '端點樣式': 'Terminal style',
'輸入/輸出': 'Input/Output', '加 Label': 'Add label', '輸入: 各自標示 / 連線': 'Inputs: separate labels / wired', '刪除 / 線改回自動': 'Delete / reset wire to auto',
'所有 I/O 端點樣式': 'Style of all I/O terminals', '全部 I/O 樣式…': 'All I/O styles…', '○ 圓圈': '○ Circle', '▷ 箭頭標籤': '▷ Arrow flag', '文字': 'Text',
'全部線自動繞': 'Auto-route all wires', '重設排版': 'Reset layout', '內部節點名': 'Internal node names', '→ 畫圖頁 (改電路)': '→ Drawing page (edit circuit)',
'把目前的電路 (含排版與連線) 搬到畫圖頁: 可以加元件、改連線, 再產生 HSPICE netlist': 'Move this circuit (layout and wiring included) to the drawing page to add parts, rewire and generate an HSPICE netlist',
'匯出排版 JSON': 'Export layout JSON', '匯入排版 JSON': 'Import layout JSON', 'Enter / 雙擊': 'Enter / double-click',
'元件: ': 'Part: ', '名稱: ': 'Name: ', '電源符號: ': 'Supply symbol: ', '連線: ': 'Wire: ', '節點: ': 'Node: ',
'(已移動, Delete 回原位)': '(moved, Delete resets)', '(手動)': '(manual)', '(自動)': '(auto)', 'JSON 格式錯誤: ': 'Bad JSON: ',
'改用 net 名稱標示 (避免線碰在一起造成短路):': 'Labelled by net name instead (to avoid wires touching and shorting):',
'瀏覽器擋住了新分頁: 已下載 JSON, 請在畫圖頁按「開啟 (JSON)」': 'The browser blocked the new tab: the JSON was downloaded — use "Open JSON" on the drawing page',
'排版編輯': 'Layout editor', '個電路': 'circuits',
// 電路圖頁 / 範例集
'電路圖': 'Schematic', '個範例, 由 hspice2sch.py 自動產生': 'examples, generated by hspice2sch.py', '✎ 拖曳編輯排版': '✎ Drag to edit layout',
'→ 改看 Razavi 風格': '→ Razavi style', '→ 改看 Sedra/Smith 風格': '→ Sedra/Smith style', '課本電路範例': 'Textbook circuit examples',
// 波形
'波形產生器 → HSPICE': 'Waveform generator → HSPICE', '· 波形產生器 → HSPICE': '· Waveform generator → HSPICE', '週期性 / 非週期波形, 即時預覽': 'periodic / non-periodic waveforms, live preview',
'匯入現有電源…': 'Import sources…', '匯入現有電源': 'Import existing sources', '電源清單': 'Sources', '＋ 電壓源 V': '＋ Voltage V', '＋ 電流源 I': '＋ Current I',
'正端 n+': 'n+', '負端 n−': 'n−', '電壓 V': 'Voltage V', '電流 I': 'Current I', '全部電源的 HSPICE 程式碼': 'HSPICE code for all sources', '加上建議的 .tran': 'Add the suggested .tran',
'貼上 netlist 裡的電源行 (V 或 I 開頭, 可含 + 續行), 每一行會變成一個電源。': 'Paste source lines from a netlist (starting with V or I; + continuation lines are fine). Each line becomes a source.',
'取代目前清單': 'Replace current list', '匯入': 'Import', '至少保留一個電源': 'Keep at least one source', '沒有找到 V 或 I 開頭的電源行': 'No lines starting with V or I were found',
'⏱ 波形編輯': '⏱ Waveform editor', '套用到元件': 'Apply to part', '有錯誤, 修正後才能套用': 'Fix the errors before applying',
'原始 / 自訂': 'Raw / custom', '方波 / 時脈': 'Square / clock', '正弦波': 'Sine', '三角波': 'Triangle', '鋸齒波': 'Sawtooth', '任意週期 PWL': 'Periodic PWL',
'位元圖樣 (重複)': 'Bit pattern (repeat)', 'FM 調頻': 'FM', 'AM 調幅': 'AM', '直流 DC': 'DC', '單一脈衝': 'Single pulse', '步階': 'Step', '斜坡': 'Ramp',
'指數 (RC 充放電)': 'Exponential (RC)', '阻尼正弦': 'Damped sine', '任意 PWL': 'Arbitrary PWL', '位元序列 (一次)': 'Bit sequence (once)', 'PULSE 原始參數': 'PULSE raw parameters', '自訂文字': 'Custom text',
'低準位': 'Low level', '高準位': 'High level', '延遲 td': 'Delay td', '頻率': 'Frequency', '責任週期': 'Duty cycle', '上升時間 tr': 'Rise time tr', '下降時間 tf': 'Fall time tf',
'偏移 (中心)': 'Offset (center)', '振幅 (峰值)': 'Amplitude (peak)', '相位': 'Phase', '回落時間': 'Fall-back time', '從哪個時間點重複': 'Repeat from time',
'每個位元時間': 'Bit time', '從第幾個位元重複': 'Repeat from bit #', '重複次數 (-1 = 無限)': 'Repeat count (-1 = forever)', '偏移': 'Offset', '振幅': 'Amplitude',
'載波頻率': 'Carrier frequency', '調變指數': 'Modulation index', '訊號頻率': 'Signal frequency', '偏移常數': 'Offset constant', '調變頻率': 'Modulation frequency',
'數值': 'Value', '脈寬 pw': 'Pulse width pw', '起始值': 'Start value', '最終值': 'Final value', '開始時間': 'Start time', '上升時間': 'Rise time', '結束時間': 'End time',
'初始值': 'Initial value', '目標值': 'Target value', '上升開始 td1': 'Rise start td1', '上升時間常數 τ1': 'Rise time constant τ1', '下降開始 td2': 'Fall start td2', '下降時間常數 τ2': 'Fall time constant τ2',
'阻尼係數 θ': 'Damping θ', 'v1 初始值': 'v1 initial', 'v2 脈衝值': 'v2 pulsed', 'tr 上升': 'tr rise', 'tf 下降': 'tf fall', 'pw 脈寬': 'pw width', 'per 週期': 'per period', '位元': 'Bits',
'責任週期以 50% 準位量測: (pw + (tr+tf)/2) / per': 'Duty cycle is measured at the 50% level: (pw + (tr+tf)/2) / per', '用 PWL 加 R (重複) 產生': 'Made with PWL + R (repeat)',
'一個週期的轉折點, 跑完最後一點後從「重複起點」再來一次 (R=)': 'Corner points of one period; after the last point it restarts from the "repeat from" time (R=)',
'PULSE(v1 v2 td tr tf pw per); pw / per 留白 = HSPICE 預設 (到模擬結束, 只有一個脈衝)': 'PULSE(v1 v2 td tr tf pw per); blank pw / per = HSPICE default (single pulse until the end)',
'(留白 = 預設)': '(blank = default)', '其他設定': 'More settings', 'DC 值 (給 .op / .dc 用)': 'DC value (for .op / .dc)', 'AC 小訊號 (給 .ac 用)': 'AC small signal (for .ac)', '幅度': 'Magnitude', '相位 (°)': 'Phase (°)',
'＋ 加一點': '＋ Add point', '依時間排序': 'Sort by time', '刪除這一點': 'Delete this point', '預覽圖上: 拖曳圓點調整、雙擊空白處加點、雙擊圓點刪除': 'On the preview: drag points, double-click empty space to add, double-click a point to delete',
'時間 (s)': 'Time (s)', '電壓 (V)': 'Voltage (V)', '電流 (A)': 'Current (A)', '顯示到': 'Show until', '建議模擬:': 'Suggested:', '請先修正下面的錯誤': 'Fix the errors below first',
'無法預覽 (含參數或看不懂的語法)': 'No preview (parameters or unknown syntax)', '欄位裡有參數名稱或運算式: 會原樣輸出, 但無法預覽': 'Fields contain parameter names or expressions: output as typed, but no preview',
'看不懂這段文字, 會原樣輸出, 但無法預覽 (可能含參數或 HSPICE 其他語法)': 'Could not read this text; it is output as typed, without preview (it may use parameters or other HSPICE syntax)',
'不是數字: 會原樣輸出 (當成參數 / 運算式)': 'Not a number: output as typed (treated as a parameter / expression)', '勾了 DC 值但沒有填': 'DC value is ticked but empty',
'只會有一個脈衝 (沒有填週期 per, HSPICE 會把週期當成整個模擬時間)': 'Only one pulse (no period per given, so HSPICE uses the whole simulation time)',
'沒有週期 per: 只有一個脈衝': 'No period per: single pulse', 'PULSE 的參數是照位置排的: 中間的參數不能空白 (後面的才可以省略)': 'PULSE parameters are positional: only trailing ones may be left blank',
'v1、v2 一定要填': 'v1 and v2 are required', '週期 per 要大於 0': 'Period per must be > 0', '責任週期要在 0% 和 100% 之間': 'Duty cycle must be between 0% and 100%',
'上升+下降時間超過半個週期, 波形會很像三角波': 'Rise + fall time exceeds half a period; the waveform will look triangular',
'阻尼係數 θ = 0 時就是一般正弦波': 'With damping θ = 0 this is a plain sine', '上升時間要大於 0 (PWL 的時間點必須遞增)': 'Rise time must be > 0 (PWL times must increase)',
'結束時間要比開始時間晚': 'End time must be after start time', '下降開始 td2 要比上升開始 td1 晚': 'Fall start td2 must be after rise start td1', 'PWL 至少要兩個點': 'PWL needs at least two points',
'重複起點要比最後一點早': 'Repeat start must be before the last point', '請輸入位元, 例如 10110010': 'Enter bits, e.g. 10110010',
'位元只能用 0、1 (也可用 m = 中間準位、z = 高阻抗)': 'Bits can only be 0, 1 (or m = mid level, z = high impedance)', '重複次數要 ≥ 1, 或 -1 代表無限': 'Repeat count must be ≥ 1, or -1 for forever',
'z (高阻抗) 在預覽裡畫成中間準位': 'z (high impedance) is drawn at mid level in the preview', '請輸入電源的值, 例如 PULSE(0 1.8 0 50p 50p 1n 2n)': 'Enter a source value, e.g. PULSE(0 1.8 0 50p 50p 1n 2n)',
'有欄位沒填': 'Some fields are empty', '要填數字才算得出波形': 'must be numbers to compute the waveform', '大於': 'greater than', '不小於': 'at least',
'例如 PULSE(0 1.8 0 50p 50p 1n 2n)': 'e.g. PULSE(0 1.8 0 50p 50p 1n 2n)', '電源波形 (由 hspice2sch 波形產生器產生)': 'source waveforms (generated by hspice2sch waveform generator)',
'(由 hspice2sch 畫圖產生)': '(generated by hspice2sch drawing page)', '(還沒有元件)': '(no parts yet)', '個位元': 'bits', '一輪': 'one cycle',
'不是數字 (會原樣輸出)': 'is not a number (output as typed)', 'DC 值': 'DC value', 'AC 設定': 'AC setting',
};
// 動態訊息 (先套這些, 再做片語替換)
const P = [
  [/(\S+) 的 (\S+) 沒有接線/g, '$1: pin $2 is not connected'],
  [/(\S+) 兩端接在同一個 net \(([^)]*)\), 被線短路了/g, '$1: both ends on the same net ($2) — shorted by a wire'],
  [/(\S+) \(PMOS\) 的 bulk 預設接 vdd, 但圖上沒有 VDD/g, '$1 (PMOS): bulk defaults to vdd, but there is no VDD on the drawing'],
  [/(\S+) 沒有填控制電流的電壓源/g, '$1: no controlling voltage source given'],
  [/(\S+) 的控制電壓源 (\S+) 不在圖上 \(請放一顆名為 \S+ 的電壓源, 例如 0V 的量測源\)/g, '$1: controlling source $2 is not on the drawing (add a voltage source named $2, e.g. a 0 V sense source)'],
  [/線只接到一個 pin: (\S+)/g, 'Wire connects to only one pin: $1'],
  [/名稱重複: (\S+) 改成 (\S+)/g, 'Duplicate name: $1 renamed to $2'],
  [/同一條線同時叫 (\S+) 和 (\S+) \(用 (\S+)\)/g, 'One net has two names, $1 and $2 (using $3)'],
  [/腳位 (\S+) 在圖上找不到/g, 'Pin $1 is not on the drawing'],
  [/port (\S+) 不在指定的腳位順序裡, 加在最後/g, 'port $1 is not in the given pin order; added at the end'],
  [/已選 (\d+) 個元件 (\d+) 條線/g, 'Selected $1 parts, $2 wires'],
  [/已選 (\d+) 個元件/g, 'Selected $1 parts'],
  [/(\d+) 個元件 · (\d+) 條線/g, '$1 parts · $2 wires'],
  [/(\d+) 個元件/g, '$1 parts'],
  [/第 (\d+) 點: t = /g, 'Point $1: t = '],
  [/第 (\d+) 點沒填完/g, 'Point $1 is incomplete'],
  [/第 (\d+) 點的時間 \(([^)]*)\) 沒有比前一點晚: PWL 時間必須遞增/g, 'Point $1 time ($2) is not after the previous one: PWL times must increase'],
  [/重複起點 (\S+) 必須剛好是其中一個點的時間 \(HSPICE 規定\)/g, 'Repeat start $1 must equal one of the point times (HSPICE rule)'],
  [/「從第幾個位元重複」要在 1 到 (\d+) 之間/g, '"Repeat from bit #" must be between 1 and $1'],
  [/責任週期 ([\d.]+)% 太小: 上升\+下降時間 (\S+) 佔掉太多 \(週期 (\S+)\)/g, 'Duty cycle $1% is too small: rise + fall time $2 takes too much of the period ($3)'],
  [/責任週期 ([\d.]+)% 太大: 高準位加上升\/下降時間超過一個週期/g, 'Duty cycle $1% is too large: high time plus rise/fall exceeds one period'],
  [/tr \+ pw \+ tf \((\S+)\) 比週期 per \((\S+)\) 長/g, 'tr + pw + tf ($1) is longer than the period per ($2)'],
  [/回落時間要比週期 \((\S+)\) 短/g, 'Fall-back time must be shorter than the period ($1)'],
  [/(\S+) 要大於 0/g, '$1 must be > 0'], [/(\S+) 要不小於 0/g, '$1 must be ≥ 0'],
  [/= (\S+) — 注意: M 是 milli \(10⁻³\), 百萬要寫 meg/g, '= $1 — note: M means milli (10⁻³); write meg for mega'],
  [/= (\S+) — 注意: a 是 atto \(10⁻¹⁸\)/g, '= $1 — note: a means atto (10⁻¹⁸)'],
  [/\(週期 ([-\d.]+\S*)\)/g, '(period $1)'],
  [/週期 ([-\d.]+\S*) · 頻率 ([-\d.]+\S*)/g, 'Period $1 · frequency $2'], [/週期 ([-\d.]+\S*)/g, 'Period $1'],
  [/(\d+) 個位元, 一輪 (\S+)/g, '$1 bits, one cycle $2'], [/(\d+) 個位元/g, '$1 bits'],
  [/→ 轉成「([^」]+)」用表單編輯/g, (m, a) => `→ Convert to "${tr(a)}" form`],
  [/建議 \.tran: 步階取所有電源裡最細的 \((\S+)\), 結束時間取最長的 \((\S+)\)。可自行調整。/g, 'Suggested .tran: the finest step of all sources ($1) and the longest end time ($2). Adjust as needed.'],
  [/匯入 (\d+) 個電源, 略過 (\d+) 行/g, 'Imported $1 sources, skipped $2 lines'], [/匯入 (\d+) 個電源/g, 'Imported $1 sources'],
  [/刪除 (\S+)\?/g, 'Delete $1?'], [/注意: 有 (\d+) 個電源的設定有錯誤/g, 'Note: $1 sources have errors'],
  [/自動 ([-\d.]+\S*)/g, 'auto $1'],
];
const B = {};                   // 整塊 HTML (說明) 的英文版: selector -> html
let FR = null;
function tr(s) {
  if (lang !== 'en' || !s || !CJK.test(s)) return s;
  const t = s.trim();
  if (Object.prototype.hasOwnProperty.call(D, t)) return s.replace(t, D[t]);
  const pm = /^([⚠✕•·→✓\s]+)(.+)$/.exec(t);          // 前面有 ⚠ / ✕ 等符號
  if (pm && Object.prototype.hasOwnProperty.call(D, pm[2])) return s.replace(t, pm[1] + D[pm[2]]);
  let o = s;
  for (const [re, rep] of P) { re.lastIndex = 0; if (re.test(o)) { re.lastIndex = 0; o = o.replace(re, rep); } }
  if (!CJK.test(o)) return o;
  if (!FR) FR = new RegExp(Object.keys(D).filter(k => CJK.test(k)).sort((a, b) => b.length - a.length).map(k => k.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')).join('|'), 'g');
  o = o.replace(FR, m => D[m]);
  return o.replace(/，/g, ', ').replace(/、/g, ', ').replace(/：/g, ': ').replace(/；/g, '; ').replace(/。/g, '. ').replace(/[「『]/g, '"').replace(/[」』]/g, '"');
}
const SKIP = '#cv, pre, textarea, script, style, [data-noi18n]';
function el(e) {
  if (e.closest && e.closest('#cv, pre, [data-noi18n]')) return;
  ['title', 'placeholder', 'aria-label'].forEach(a => { const v = e.getAttribute && e.getAttribute(a); if (v && CJK.test(v)) { const w = tr(v); if (w !== v) e.setAttribute(a, w); } });
}
function walk(n) {
  if (n.nodeType === 3) { const p = n.parentElement, v = n.nodeValue; if (p && !p.closest(SKIP) && CJK.test(v)) { const w = tr(v); if (w !== v) n.nodeValue = w; } return; }   // 只在有變時才寫, 避免觀察者無限循環
  if (n.nodeType !== 1 || n.matches(SKIP)) return;
  el(n);
  for (let c = n.firstChild; c; c = c.nextSibling) walk(c);
}
function blocks() { for (const s in B) document.querySelectorAll(s).forEach(e => { if (!e._i18n) { e.innerHTML = B[s]; e._i18n = 1; } }); }
function start() {
  document.documentElement.lang = lang === 'en' ? 'en' : 'zh-Hant';
  document.querySelectorAll('.i18n-tg button').forEach(b => b.classList.toggle('on', b.dataset.l === lang));
  if (lang !== 'en') return;
  document.title = tr(document.title);
  blocks(); walk(document.body);
  new MutationObserver(rs => rs.forEach(r => {
    const t = r.target, e = t.nodeType === 1 ? t : t.parentElement;
    if (e && e.closest && e.closest('#cv')) return;
    if (r.type === 'characterData') walk(t);
    else if (r.type === 'attributes') el(t);
    else r.addedNodes.forEach(walk);
  })).observe(document.body, {childList: true, subtree: true, characterData: true, attributes: true, attributeFilter: ['title', 'placeholder']});
  const oa = window.alert, oc = window.confirm;
  window.alert = m => oa.call(window, tr(String(m)));
  window.confirm = m => oc.call(window, tr(String(m)));
}
function set(l) { try { localStorage.setItem(KEY, l); } catch (e) {} location.reload(); }
const toggle = () => `<span class="i18n-tg" data-noi18n title="中文 / English"><button type="button" data-l="zh">中</button><button type="button" data-l="en">EN</button></span>`;
document.addEventListener('click', e => { const b = e.target.closest && e.target.closest('.i18n-tg button'); if (b && b.dataset.l !== lang) set(b.dataset.l); });
if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', start); else setTimeout(start, 0);
return {t: tr, get lang() { return lang; }, set, toggle, block: (sel, html) => { B[sel] = html; }, D, P};
})();'''

LANG_TOGGLE = ('<span class="i18n-tg" data-noi18n title="中文 / English">'
               '<button type="button" data-l="zh">中</button><button type="button" data-l="en">EN</button></span>')


def ui_assets(page):
    """代入共用樣式、語言切換按鈕與翻譯程式 (預設語言 = LANG, 網頁上可隨時切換)"""
    return (page.replace('__UI_CSS__', UI_CSS).replace('__LANG_TG__', LANG_TOGGLE)
            .replace('__I18N_JS__', I18N_JS.replace('__LANG__', 'en' if LANG == 'en' else 'zh')))
# === UI END ===

# === WAVE BEGIN (波形編輯器: 畫圖頁的電源對話框和獨立的波形產生器頁共用) ===
WAVE_CSS = r'''.wv{--wa:#2563eb;--wl:#dde1e8;--wm:#8a93a3;--ws:#5b6475;color:#1d2433;font:13px/1.45 -apple-system,"Segoe UI","PingFang TC","Microsoft JhengHei",sans-serif;text-align:left}
.wv *{box-sizing:border-box}
.wv [hidden]{display:none!important}
.wv-tpl{display:flex;flex-direction:column;gap:6px}
.wv-g{display:flex;align-items:flex-start;gap:8px}
.wv-gt{width:84px;flex:none;font-size:11px;font-weight:600;color:var(--wm);padding-top:6px;letter-spacing:.5px}
.wv-chips{display:flex;flex-wrap:wrap;gap:5px}
.wv .wv-chip{display:inline-flex;align-items:center;gap:5px;border:1px solid var(--wl);background:#fff;border-radius:7px;padding:3px 9px 3px 6px;cursor:pointer;font:12px/1.3 inherit;color:#34405a;height:auto;margin:0}
.wv .wv-chip:hover{border-color:#a9bdf0;background:#f7f9ff}
.wv .wv-chip svg{width:30px;height:14px;color:#6b7a99;flex:none}
.wv .wv-chip.on{border-color:var(--wa);background:#eaf1ff;color:#1747b3;box-shadow:0 0 0 1px var(--wa) inset}
.wv .wv-chip.on svg{color:var(--wa)}
.wv-main{display:grid;grid-template-columns:minmax(260px,330px) minmax(0,1fr);gap:16px;margin-top:12px;align-items:start}
@media(max-width:760px){.wv-main{grid-template-columns:1fr}}
.wv-form,.wv-opts{background:#fff;border:1px solid var(--wl);border-radius:9px;padding:10px 12px}
.wv-opts{margin-top:10px}
.wv-ft{font-weight:600;font-size:13px;margin-bottom:6px}
.wv-ft span{display:block;font-weight:normal;font-size:11px;color:var(--wm);margin-top:2px}
.wv-f{display:grid;grid-template-columns:112px minmax(0,1fr);align-items:center;gap:0 8px;margin:4px 0}
.wv-f label{font-size:12px;color:var(--ws)}
.wv-f label i{font-style:normal;color:var(--wm)}
.wv input,.wv textarea{width:100%;padding:4px 7px;border:1px solid var(--wl);border-radius:6px;font:12.5px ui-monospace,Menlo,Consolas,monospace;color:#1d2433;background:#fff;margin:0;height:auto}
.wv input:focus,.wv textarea:focus{outline:none;border-color:var(--wa);box-shadow:0 0 0 2px #dbe6ff}
.wv input.bad{border-color:#e5484d;background:#fff6f6}
.wv input[type=checkbox]{width:auto;margin:0 4px 0 0;vertical-align:-2px}
.wv-f .h{grid-column:2;font-size:11px;color:var(--wm);min-height:14px;line-height:14px}
.wv-f .h.w{color:#c2410c}
.wv-ck{display:block;font-size:12px;margin:6px 0 2px;cursor:pointer}
.wv-sub{margin-left:18px}
.wv-pts{margin-top:6px}
.wv-pth,.wv-ptr{display:grid;grid-template-columns:22px 1fr 1fr 24px;gap:5px;align-items:center;margin:3px 0}
.wv-pth{font-size:11px;color:var(--wm)}
.wv-ptr>span{font-size:11px;color:var(--wm);text-align:right}
.wv .wv-x{border:none;background:none;color:#b3b9c5;cursor:pointer;font-size:13px;padding:0;height:auto}
.wv .wv-x:hover{color:#e5484d}
.wv-pta{display:flex;gap:6px;margin-top:6px}
.wv-note{font-size:11px;color:var(--wm);margin-top:5px}
.wv .wv-btn{border:1px solid var(--wl);background:#fff;border-radius:6px;padding:3px 10px;font:12px inherit;color:#34405a;cursor:pointer;height:auto;margin:0}
.wv .wv-btn:hover{background:#f3f5f9}
.wv-plot{background:#fff;border:1px solid var(--wl);border-radius:9px;position:relative;overflow:hidden}
.wv-plot svg{display:block;width:100%;height:auto;user-select:none;-webkit-user-select:none;font-family:ui-monospace,Menlo,Consolas,monospace}
.wv-pt{cursor:grab}.wv-pt:hover{fill:#2563eb}
.wv-ro{position:absolute;top:4px;right:12px;font:11.5px ui-monospace,Menlo,Consolas,monospace;color:#34405a;background:rgba(255,255,255,.9);padding:1px 4px;border-radius:4px;pointer-events:none}
.wv-pbar{display:flex;align-items:center;gap:8px;padding:6px 10px;border-top:1px solid var(--wl);font-size:12px;color:var(--ws);background:#fafbfc}
.wv-pbar input{width:86px}
.wv-tag{display:inline-block;font-size:11px;font-weight:600;padding:1px 8px;border-radius:10px;background:#eaf1ff;color:#1747b3;margin-right:6px}
.wv-tag.once{background:#eef0f4;color:#5b6475}
.wv-msg div{font-size:12px;padding:4px 9px;border-radius:6px;margin-top:6px}
.wv-msg .e{background:#fff0f0;color:#b42318;border:1px solid #fbd3d0}
.wv-msg .w{background:#fff8eb;color:#9a5b00;border:1px solid #f6dfb1}
.wv-out{margin-top:10px}
.wv-oh{display:flex;align-items:center;font-size:12px}
.wv-out pre{background:#1f2633;color:#e6e9ef;border-radius:8px;padding:10px 12px;font:12.5px/1.55 ui-monospace,Menlo,Consolas,monospace;white-space:pre-wrap;word-break:break-all;margin:6px 0}
.wv-tr{font-size:12px;color:var(--ws)}
.wv-tr code{background:#eef0f4;padding:1px 6px;border-radius:4px;font-family:ui-monospace,Menlo,Consolas,monospace}
.wv-raw{resize:vertical}
.wv-conv{margin-top:6px}
.wv-modal{position:fixed;inset:0;background:rgba(17,24,39,.45);display:flex;align-items:center;justify-content:center;z-index:9999}
.wv-dlg{background:#f4f6f9;border-radius:12px;box-shadow:0 24px 70px rgba(0,0,0,.35);width:min(1120px,96vw);max-height:94vh;display:flex;flex-direction:column;font:13px -apple-system,"Segoe UI","PingFang TC","Microsoft JhengHei",sans-serif;color:#1d2433}
.wv-dh{display:flex;align-items:center;gap:10px;padding:12px 18px;background:#1f2633;color:#fff;border-radius:12px 12px 0 0;font-weight:600;font-size:14px}
.wv-dn{font-weight:normal;color:#aeb8c9;font-family:ui-monospace,Menlo,Consolas,monospace}
.wv-dlg .wv-btn{border:1px solid #d5dae3;background:#fff;border-radius:6px;padding:5px 14px;font:13px inherit;color:#34405a;cursor:pointer;height:auto}
.wv-dlg .wv-dh .wv-btn{background:transparent;border-color:#46536b;color:#dfe5ef;padding:2px 9px}
.wv-dlg .wv-btn.pri{background:#2563eb;border-color:#2563eb;color:#fff}
.wv-dlg .wv-btn.pri:disabled{opacity:.45;cursor:not-allowed}
.wv-db{padding:14px 18px;overflow:auto}
.wv-df{display:flex;align-items:center;gap:8px;padding:10px 18px;border-top:1px solid #dde1e8}
.wv-dm{font-size:12px;color:#b42318}'''

WAVE_JS = r'''/* ===== hspice2sch 波形編輯器 (Wave): 設定波形 -> 預覽 -> HSPICE 電源語法 ===== */
const Wave = (() => {
'use strict';
// ------------------------------------------------------------ 數字 / 單位
const SUF = {t: 1e12, g: 1e9, meg: 1e6, x: 1e6, k: 1e3, mil: 25.4e-6, m: 1e-3, u: 1e-6, n: 1e-9, p: 1e-12, f: 1e-15, a: 1e-18};
const NUMRE = /^([-+]?(?:\d+\.?\d*|\.\d+)(?:e[-+]?\d+)?)(meg|mil|[tgxkmunpfa])?([a-z]*)$/i;
function num(s) {
  if (typeof s === 'number') return s;
  const m = NUMRE.exec(String(s == null ? '' : s).trim());
  if (!m) return NaN;
  return parseFloat(m[1]) * (m[2] ? SUF[m[2].toLowerCase()] : 1);
}
const blank = s => s == null || String(s).trim() === '';
const ENG = [[1e12, 't'], [1e9, 'g'], [1e6, 'meg'], [1e3, 'k'], [1, ''], [1e-3, 'm'], [1e-6, 'u'], [1e-9, 'n'], [1e-12, 'p'], [1e-15, 'f'], [1e-18, 'a']];
function eng(v, d = 4) {                       // HSPICE 寫法: 2.5n, 1meg
  if (v === 0 || Object.is(v, -0)) return '0';
  if (!isFinite(v)) return String(v);
  const a = Math.abs(v);
  let i = ENG.findIndex(([s]) => a >= s * (1 - 1e-12));
  if (i < 0) i = ENG.length - 1;
  let x = +(v / ENG[i][0]).toPrecision(d);
  if (Math.abs(x) >= 1000 && i > 0) { i--; x = +(v / ENG[i][0]).toPrecision(d); }
  return String(x) + ENG[i][1];
}
const pretty = (v, d = 4) => eng(v, d).replace(/meg$/, 'M').replace(/g$/, 'G').replace(/t$/, 'T').replace(/u$/, 'µ');   // 給人看的寫法
const esc = s => String(s == null ? '' : s).replace(/[&<>"]/g, c => ({'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;'}[c]));

// ------------------------------------------------------------ 範本 (使用者看到的波形種類)
const F = (key, label, unit, dV, dI, opt) => ({key, label, unit, dV, dI: dI == null ? dV : dI, opt: !!opt});
const LO = F('lo', '低準位', 'v', '0', '0'), HI = F('hi', '高準位', 'v', '1.8', '100u');
const TD = F('td', '延遲 td', 't', '0'), FREQ = F('f', '頻率', 'f', '100meg');
const TPL = [
  {id: 'clock', grp: 'per', name: '方波 / 時脈', fields: [LO, HI, FREQ, F('duty', '責任週期', 'pct', '50'), F('tr', '上升時間 tr', 't', '50p'), F('tf', '下降時間 tf', 't', '50p'), TD],
   tip: '責任週期以 50% 準位量測: (pw + (tr+tf)/2) / per'},
  {id: 'sine', grp: 'per', name: '正弦波', fields: [F('vo', '偏移 (中心)', 'v', '0.9', '50u'), F('va', '振幅 (峰值)', 'v', '0.9', '50u'), F('f', '頻率', 'f', '1meg'), F('ph', '相位', 'deg', '0'), TD]},
  {id: 'tri', grp: 'per', name: '三角波', fields: [LO, HI, F('f', '頻率', 'f', '1meg'), TD], tip: '用 PWL 加 R (重複) 產生'},
  {id: 'saw', grp: 'per', name: '鋸齒波', fields: [LO, HI, F('f', '頻率', 'f', '1meg'), F('fall', '回落時間', 't', '1n'), TD], tip: '用 PWL 加 R (重複) 產生'},
  {id: 'pwlr', grp: 'per', name: '任意週期 PWL', pts: true, fields: [F('rst', '從哪個時間點重複', 't', '0'), TD],
   tip: '一個週期的轉折點, 跑完最後一點後從「重複起點」再來一次 (R=)'},
  {id: 'patr', grp: 'per', name: '位元圖樣 (重複)', bits: true, fields: [HI, LO, F('ts', '每個位元時間', 't', '1n'), F('tr', '上升時間 tr', 't', '50p'), F('tf', '下降時間 tf', 't', '50p'), TD,
   F('rb', '從第幾個位元重複', 'x', '1'), F('rep', '重複次數 (-1 = 無限)', 'x', '-1')]},
  {id: 'sffm', grp: 'per', name: 'FM 調頻', fields: [F('vo', '偏移', 'v', '0.9', '50u'), F('va', '振幅', 'v', '0.9', '50u'), F('fc', '載波頻率', 'f', '10meg'), F('mdi', '調變指數', 'x', '5'), F('fs', '訊號頻率', 'f', '1meg')]},
  {id: 'am', grp: 'per', name: 'AM 調幅', fields: [F('sa', '振幅', 'v', '0.5', '50u'), F('oc', '偏移常數', 'x', '1'), F('fm', '調變頻率', 'f', '1meg'), F('fc', '載波頻率', 'f', '20meg'), TD]},

  {id: 'dc', grp: 'once', name: '直流 DC', fields: [F('dcv', '數值', 'v', '1.8', '10u')]},
  {id: 'pulse1', grp: 'once', name: '單一脈衝', fields: [LO, HI, F('td', '延遲 td', 't', '1n'), F('tr', '上升時間 tr', 't', '50p'), F('tf', '下降時間 tf', 't', '50p'), F('pw', '脈寬 pw', 't', '2n')]},
  {id: 'step', grp: 'once', name: '步階', fields: [F('v0', '起始值', 'v', '0', '0'), F('v1', '最終值', 'v', '1.8', '100u'), F('t0', '開始時間', 't', '1n'), F('tr', '上升時間', 't', '50p')]},
  {id: 'ramp', grp: 'once', name: '斜坡', fields: [F('v0', '起始值', 'v', '0', '0'), F('v1', '最終值', 'v', '1.8', '100u'), F('t0', '開始時間', 't', '1n'), F('t1', '結束時間', 't', '11n')]},
  {id: 'exp', grp: 'once', name: '指數 (RC 充放電)', fields: [F('e1', '初始值', 'v', '0', '0'), F('e2', '目標值', 'v', '1.8', '100u'), F('td1', '上升開始 td1', 't', '1n'), F('tau1', '上升時間常數 τ1', 't', '2n'),
   F('td2', '下降開始 td2', 't', '20n'), F('tau2', '下降時間常數 τ2', 't', '4n')]},
  {id: 'dsin', grp: 'once', name: '阻尼正弦', fields: [F('vo', '偏移 (中心)', 'v', '0.9', '50u'), F('va', '振幅 (峰值)', 'v', '0.9', '50u'), F('f', '頻率', 'f', '100meg'), TD,
   F('th', '阻尼係數 θ', 'inv', '50meg'), F('ph', '相位', 'deg', '0')]},
  {id: 'pwl', grp: 'once', name: '任意 PWL', pts: true, fields: [TD]},
  {id: 'pat', grp: 'once', name: '位元序列 (一次)', bits: true, fields: [HI, LO, F('ts', '每個位元時間', 't', '1n'), F('tr', '上升時間 tr', 't', '50p'), F('tf', '下降時間 tf', 't', '50p'), TD]},

  {id: 'pulse', grp: 'raw', name: 'PULSE 原始參數', fields: [F('p1', 'v1 初始值', 'v', '0', '0'), F('p2', 'v2 脈衝值', 'v', '1.8', '100u'), TD, F('tr', 'tr 上升', 't', '50p'),
   F('tf', 'tf 下降', 't', '50p'), F('pw', 'pw 脈寬', 't', '1n', '1n', true), F('per', 'per 週期', 't', '2n', '2n', true)],
   tip: 'PULSE(v1 v2 td tr tf pw per); pw / per 留白 = HSPICE 預設 (到模擬結束, 只有一個脈衝)'},
  {id: 'custom', grp: 'raw', name: '自訂文字', fields: []},
];
const TP = Object.fromEntries(TPL.map(t => [t.id, t]));
const GRP = [['per', '週期性'], ['once', '非週期'], ['raw', '原始 / 自訂']];
const ICON = {   // 範本小圖 (0..1 時間 -> 0..1 準位)
  clock: u => ((u * 2) % 1) < 0.5 ? 1 : 0, sine: u => 0.5 + 0.45 * Math.sin(u * 4 * Math.PI), tri: u => 1 - Math.abs(((u * 2) % 1) * 2 - 1),
  saw: u => (u * 2) % 1, pwlr: u => [0, .2, .9, .9, .5, 0][Math.floor((u * 2 % 1) * 6)], patr: u => [1, 0, 1, 1, 0, 0, 1, 0][Math.floor(u * 8)],
  sffm: u => 0.5 + 0.45 * Math.sin(2 * Math.PI * (4 * u) + 3 * Math.sin(2 * Math.PI * u)), am: u => 0.5 + 0.45 * (0.6 + 0.4 * Math.sin(2 * Math.PI * u)) * Math.sin(2 * Math.PI * 9 * u),
  dc: () => 0.7, pulse1: u => u > 0.3 && u < 0.65 ? 1 : 0, step: u => u > 0.35 ? 1 : 0, ramp: u => u < 0.2 ? 0 : u > 0.8 ? 1 : (u - 0.2) / 0.6,
  exp: u => u < 0.15 ? 0 : u < 0.6 ? 1 - Math.exp(-(u - 0.15) * 9) : (1 - Math.exp(-0.45 * 9)) * Math.exp(-(u - 0.6) * 8),
  dsin: u => 0.5 + 0.48 * Math.exp(-u * 3) * Math.sin(2 * Math.PI * 5 * u), pwl: u => [0, .3, 1, .6, .6, .1][Math.floor(u * 6) % 6],
  pat: u => [0, 1, 1, 0, 1, 0, 0, 1][Math.floor(u * 8)], pulse: u => u > 0.2 && u < 0.5 ? 1 : 0, custom: () => NaN,
};
function iconSvg(id) {
  const f = ICON[id];
  if (id === 'custom') return '<svg viewBox="0 0 36 16"><text x="18" y="12" text-anchor="middle" font-size="10" fill="currentColor">abc</text></svg>';
  const pts = [];
  for (let i = 0; i <= 72; i++) { const u = Math.min(i / 72, 0.9999); pts.push(`${(1 + u * 34).toFixed(1)},${(14 - f(u) * 12).toFixed(1)}`); }
  return `<svg viewBox="0 0 36 16"><polyline points="${pts.join(' ')}" fill="none" stroke="currentColor" stroke-width="1.4" stroke-linejoin="round"/></svg>`;
}

// ------------------------------------------------------------ 狀態
const DEFPTS = {V: [['0', '0'], ['1n', '0'], ['1.2n', '1.8'], ['4n', '1.8'], ['4.2n', '0.9'], ['7n', '0.9'], ['7.5n', '0']],
                I: [['0', '0'], ['1n', '0'], ['1.2n', '100u'], ['4n', '100u'], ['4.2n', '50u'], ['7n', '50u'], ['7.5n', '0']]};
function fresh(kind = 'V', tpl = 'clock') {
  return {tpl, f: {}, pts: DEFPTS[kind === 'I' ? 'I' : 'V'].map(p => p.slice()), bits: '10110010', raw: '',
          useDC: false, dc: '0', useAC: false, acm: '1', acp: '0', view: ''};
}
const clone = o => JSON.parse(JSON.stringify(o));
function fv(st, key, kind) {          // 欄位值: 使用者填的, 沒填就是範本預設
  if (st.f[key] != null) return String(st.f[key]);
  for (const t of TPL) for (const fd of t.fields) if (fd.key === key && (t.id === st.tpl)) return kind === 'I' ? fd.dI : fd.dV;
  for (const t of TPL) for (const fd of t.fields) if (fd.key === key) return kind === 'I' ? fd.dI : fd.dV;
  return '';
}

// ------------------------------------------------------------ 範本 -> HSPICE 函式
// 回傳 {fn, args[], pts, R, TD, bits, RB, Rn, err[], warn[]}
function build(st, kind) {
  const t = TP[st.tpl] || TP.clock, err = [], warn = [];
  const v = k => fv(st, k, kind).trim(), n = k => num(v(k));
  const need = (...ks) => { const bad = ks.filter(k => !isFinite(n(k))); if (bad.length) err.push(`${bad.map(k => lab(t, k)).join('、')} 要填數字才算得出波形`); return !bad.length; };
  const pos = (k, strict = true) => { const x = n(k); if (isFinite(x) && (strict ? x <= 0 : x < 0)) err.push(`${lab(t, k)} 要${strict ? '大於' : '不小於'} 0`); };
  const tdOpt = () => { const x = v('td'); return blank(x) || num(x) === 0 ? '' : x; };
  let fu = {fn: '', args: []};
  switch (t.id) {
    case 'dc': fu = {fn: 'DC', args: [v('dcv')]}; break;
    case 'clock': {
      if (need('f', 'duty', 'tr', 'tf')) {
        const f = n('f'), duty = n('duty'), tr = n('tr'), tf = n('tf');
        pos('f'); pos('tr', false); pos('tf', false);
        const per = 1 / f, pw = duty / 100 * per - (tr + tf) / 2;
        if (duty <= 0 || duty >= 100) err.push('責任週期要在 0% 和 100% 之間');
        else if (pw < 0) err.push(`責任週期 ${duty}% 太小: 上升+下降時間 ${pretty(tr + tf)}s 佔掉太多 (週期 ${pretty(per)}s)`);
        else if (tr + pw + tf > per * (1 + 1e-9)) err.push(`責任週期 ${duty}% 太大: 高準位加上升/下降時間超過一個週期`);
        if (f > 0 && tr + tf > 0.5 / f) warn.push('上升+下降時間超過半個週期, 波形會很像三角波');
        fu = {fn: 'PULSE', args: [v('lo'), v('hi'), v('td') || '0', v('tr'), v('tf'), eng(Math.max(pw, 0), 6), eng(per, 6)]};
      }
      break;
    }
    case 'pulse1':
      pos('pw', false); pos('tr', false); pos('tf', false);
      fu = {fn: 'PULSE', args: [v('lo'), v('hi'), v('td') || '0', v('tr'), v('tf'), v('pw')]};
      warn.push('只會有一個脈衝 (沒有填週期 per, HSPICE 會把週期當成整個模擬時間)');
      break;
    case 'pulse': {
      const ks = ['p1', 'p2', 'td', 'tr', 'tf', 'pw', 'per'], a = ks.map(v);
      let last = a.length; while (last > 2 && blank(a[last - 1])) last--;
      if (a.slice(0, last).some(blank)) err.push('PULSE 的參數是照位置排的: 中間的參數不能空白 (後面的才可以省略)');
      if (blank(a[0]) || blank(a[1])) err.push('v1、v2 一定要填');
      const tr = num(a[3]), tf = num(a[4]), pw = num(a[5]), per = num(a[6]);
      if (isFinite(per) && isFinite(pw) && isFinite(tr) && isFinite(tf) && tr + pw + tf > per * (1 + 1e-9)) err.push(`tr + pw + tf (${pretty(tr + pw + tf)}s) 比週期 per (${pretty(per)}s) 長`);
      if (isFinite(per) && per <= 0) err.push('週期 per 要大於 0');
      if (blank(a[6])) warn.push('沒有週期 per: 只有一個脈衝');
      fu = {fn: 'PULSE', args: a.slice(0, last)};
      break;
    }
    case 'sine': case 'dsin': {
      pos('f');
      const a = [v('vo'), v('va'), v('f'), v('td') || '0', t.id === 'dsin' ? v('th') || '0' : '0', v('ph') || '0'];
      while (a.length > 3 && num(a[a.length - 1]) === 0) a.pop();       // 尾端的 0 = HSPICE 預設, 省略
      if (t.id === 'dsin' && !(n('th') > 0)) warn.push('阻尼係數 θ = 0 時就是一般正弦波');
      fu = {fn: 'SIN', args: a};
      break;
    }
    case 'tri': case 'saw':
      if (need('f') && (t.id === 'tri' || need('fall'))) {
        pos('f');
        const per = 1 / n('f'), lo = v('lo'), hi = v('hi');
        if (t.id === 'saw') pos('fall');
        if (t.id === 'saw' && n('fall') >= per) err.push(`回落時間要比週期 (${pretty(per)}s) 短`);
        const pts = t.id === 'tri' ? [['0', lo], [eng(per / 2, 6), hi], [eng(per, 6), lo]]
                                   : [['0', lo], [eng(per - n('fall'), 6), hi], [eng(per, 6), lo]];
        fu = {fn: 'PWL', pts, R: '0', TD: tdOpt()};
      }
      break;
    case 'step': case 'ramp': {
      const v0 = v('v0'), v1 = v('v1');
      if (need('t0', t.id === 'step' ? 'tr' : 't1')) {
        const t0 = n('t0'), t1 = t.id === 'step' ? t0 + n('tr') : n('t1');
        pos('t0', false);
        if (!(t1 > t0)) err.push(t.id === 'step' ? '上升時間要大於 0 (PWL 的時間點必須遞增)' : '結束時間要比開始時間晚');
        fu = {fn: 'PWL', pts: t0 > 0 ? [['0', v0], [v('t0'), v0], [eng(t1, 6), v1]] : [['0', v0], [eng(t1, 6), v1]], TD: ''};
        if (t.id === 'ramp') fu.pts[fu.pts.length - 1][0] = v('t1');
      }
      break;
    }
    case 'exp': {
      ['tau1', 'tau2'].forEach(k => pos(k));
      if (isFinite(n('td1')) && isFinite(n('td2')) && n('td2') <= n('td1')) err.push('下降開始 td2 要比上升開始 td1 晚');
      fu = {fn: 'EXP', args: ['e1', 'e2', 'td1', 'tau1', 'td2', 'tau2'].map(v)};
      break;
    }
    case 'pwl': case 'pwlr': {
      const pts = st.pts.map(p => [String(p[0]).trim(), String(p[1]).trim()]).filter(p => !(blank(p[0]) && blank(p[1])));
      if (pts.length < 2) err.push('PWL 至少要兩個點');
      pts.forEach((p, i) => { if (blank(p[0]) || blank(p[1])) err.push(`第 ${i + 1} 點沒填完`); });
      for (let i = 1; i < pts.length; i++) { const a = num(pts[i - 1][0]), b = num(pts[i][0]); if (isFinite(a) && isFinite(b) && b <= a) { err.push(`第 ${i + 1} 點的時間 (${pts[i][0]}) 沒有比前一點晚: PWL 時間必須遞增`); break; } }
      fu = {fn: 'PWL', pts, TD: tdOpt()};
      if (t.id === 'pwlr') {
        const r = v('rst') || '0'; fu.R = r;
        const rt = num(r);
        if (isFinite(rt) && !pts.some(p => Math.abs(num(p[0]) - rt) <= 1e-15 + Math.abs(rt) * 1e-9)) err.push(`重複起點 ${r} 必須剛好是其中一個點的時間 (HSPICE 規定)`);
        if (pts.length && isFinite(rt) && rt >= num(pts[pts.length - 1][0])) err.push('重複起點要比最後一點早');
      }
      break;
    }
    case 'pat': case 'patr': {
      const bits = String(st.bits || '').replace(/^b/i, '').replace(/[\s_]/g, '');
      if (!bits) err.push('請輸入位元, 例如 10110010');
      else if (!/^[01mz]+$/i.test(bits)) err.push('位元只能用 0、1 (也可用 m = 中間準位、z = 高阻抗)');
      pos('ts');
      fu = {fn: 'PAT', args: ['hi', 'lo', 'td', 'tr', 'tf', 'ts'].map(k => v(k) || '0'), bits: bits.toLowerCase()};
      if (t.id === 'patr') {
        const rb = Math.round(n('rb')), rep = Math.round(n('rep'));
        if (!(rb >= 1 && rb <= bits.length)) err.push(`「從第幾個位元重複」要在 1 到 ${bits.length || 1} 之間`);
        if (!(rep === -1 || rep >= 1)) err.push('重複次數要 ≥ 1, 或 -1 代表無限');
        fu.RB = isFinite(rb) ? String(rb) : '1'; fu.Rn = isFinite(rep) ? String(rep) : '-1';
      }
      if (/z/i.test(bits)) warn.push('z (高阻抗) 在預覽裡畫成中間準位');
      break;
    }
    case 'sffm': pos('fc'); pos('fs', false); fu = {fn: 'SFFM', args: ['vo', 'va', 'fc', 'mdi', 'fs'].map(v)}; break;
    case 'am': pos('fc'); pos('fm', false); fu = {fn: 'AM', args: ['sa', 'oc', 'fm', 'fc', 'td'].map(k => v(k) || '0')}; break;
    case 'custom': fu = {fn: 'RAW', text: String(st.raw || '').trim()}; if (!fu.text) err.push('請輸入電源的值, 例如 PULSE(0 1.8 0 50p 50p 1n 2n)'); break;
  }
  if (fu.args) fu.args.forEach((a, i) => { if (blank(a) && fu.fn !== 'PULSE') err.push('有欄位沒填'); });
  fu.err = [...new Set(err)]; fu.warn = warn;
  return fu;
}
function lab(t, k) { const f = t.fields.find(f => f.key === k); return f ? f.label : k; }

function fnText(fu) {
  switch (fu.fn) {
    case 'DC': return 'DC ' + fu.args[0];
    case 'RAW': return fu.text;
    case 'PWL': return `PWL(${fu.pts.map(p => p[0] + ' ' + p[1]).join('  ')}${fu.R != null ? (num(fu.R) === 0 ? ' R' : ' R=' + fu.R) : ''}${fu.TD ? ' TD=' + fu.TD : ''})`;
    case 'PAT': return `PAT(${fu.args.join(' ')} b${fu.bits}${fu.RB && fu.RB !== '1' ? ' RB=' + fu.RB : ''}${fu.Rn ? ' R=' + fu.Rn : ''})`;
    default: return `${fu.fn}(${fu.args.join(' ')})`;
  }
}
function value(st, kind) {
  const fu = build(st, kind), parts = [];
  if (st.useDC && fu.fn !== 'DC' && !blank(st.dc)) parts.push('DC ' + String(st.dc).trim());
  if (fu.fn === 'DC') parts.push(fnText(fu));
  if (st.useAC && !blank(st.acm)) parts.push('AC ' + String(st.acm).trim() + (blank(st.acp) || num(st.acp) === 0 ? '' : ' ' + String(st.acp).trim()));
  if (fu.fn !== 'DC') parts.push(fnText(fu));
  return {fu, text: parts.join(' ')};
}
function wrap(line, width = 80) {      // 太長的行用 + 續行
  if (line.length <= width) return line;
  const toks = line.split(/ +/), out = [];
  let cur = '';
  toks.forEach(t => {
    if (cur && (cur + ' ' + t).length > width) { out.push(cur); cur = '+ ' + t; }
    else cur = cur ? cur + ' ' + t : t;
  });
  if (cur) out.push(cur);
  return out.join('\n');
}

// ------------------------------------------------------------ 讀回現有的 HSPICE 值
function splitArgs(s) { return s.replace(/,/g, ' ').replace(/\s*=\s*/g, '=').trim().split(/\s+/).filter(Boolean); }
function parse(src, kind = 'V') {
  const s = String(src == null ? '' : src).replace(/\r/g, '').replace(/\n\s*\+/g, ' ').replace(/\s+/g, ' ').trim();
  if (!s) return null;
  const st = fresh(kind, 'dc');
  const fm = /\b(PULSE|SIN|EXP|PWL|PAT|SFFM|AM)\s*(\(([^)]*)\)?|\s(.*))/i.exec(s);
  let head = s, keyTail = [];
  if (fm) {                     // 函式後面還可能有 DC / AC 或 R= TD= RB= (寫在括號外)
    const tail = splitArgs(s.slice(fm.index + fm[0].length));
    keyTail = tail.filter(t => /^(R|TD|RB)(=.*)?$/i.test(t));
    head = s.slice(0, fm.index) + ' ' + tail.filter(t => !/^(R|TD|RB)(=.*)?$/i.test(t)).join(' ');
  }
  head = head.trim();
  let dc = null;
  let m = /\bDC\s*=?\s*([^\s=]+)/i.exec(head);
  if (m) dc = m[1];
  else if ((m = /^([-+]?(?:\d|\.\d)\S*)/.exec(head.trim()))) dc = m[1];
  m = /\bAC\s*=?\s*([^\s=]+)(?:\s+([-+]?(?:\d|\.\d)\S*))?/i.exec(head);
  if (m) { st.useAC = true; st.acm = m[1]; st.acp = m[2] || '0'; }
  const leftover = head.replace(/\bDC\s*=?\s*[^\s=]+/i, '').replace(/\bAC\s*=?\s*[^\s=]+(\s+[-+]?(?:\d|\.\d)\S*)?/i, '').replace(/^[-+]?(?:\d|\.\d)\S*/, '').trim();
  if (leftover) return null;                                     // 看不懂的東西 -> 交給「自訂文字」
  if (!fm) {
    if (dc == null) return null;
    st.tpl = 'dc'; st.f.dcv = dc; return st;
  }
  if (dc != null) { st.useDC = true; st.dc = dc; }
  const fn = fm[1].toUpperCase();
  const a = splitArgs(fm[3] != null ? fm[3] : (fm[4] || '')).concat(keyTail);
  const set = (keys, vals) => keys.forEach((k, i) => { if (vals[i] != null) st.f[k] = vals[i]; });
  if (fn === 'PULSE') {
    if (a.length < 2) return null;
    st.tpl = 'pulse'; set(['p1', 'p2', 'td', 'tr', 'tf', 'pw', 'per'], a);
    if (a.length < 7) st.f.per = ''; if (a.length < 6) st.f.pw = ''; if (a.length < 5) st.f.tf = ''; if (a.length < 4) st.f.tr = ''; if (a.length < 3) st.f.td = '';
  } else if (fn === 'SIN') {
    if (a.length < 3) return null;
    const damped = a[4] != null && num(a[4]) !== 0;
    st.tpl = damped ? 'dsin' : 'sine';
    set(['vo', 'va', 'f', 'td', 'th', 'ph'], a);
    if (a[3] == null) st.f.td = '0'; if (a[5] == null) st.f.ph = '0';
  } else if (fn === 'EXP') {
    if (a.length < 2) return null;
    st.tpl = 'exp'; set(['e1', 'e2', 'td1', 'tau1', 'td2', 'tau2'], a);
  } else if (fn === 'PWL') {
    const pts = [], rest = [];
    let R = null, TDv = '';
    a.forEach(t => {
      let mm;
      if (/^R$/i.test(t)) R = '0';
      else if ((mm = /^R=(.*)$/i.exec(t))) R = mm[1];
      else if ((mm = /^TD=(.*)$/i.exec(t))) TDv = mm[1];
      else rest.push(t);
    });
    if (rest.length < 4 || rest.length % 2) return null;
    for (let i = 0; i < rest.length; i += 2) pts.push([rest[i], rest[i + 1]]);
    st.pts = pts; st.tpl = R != null ? 'pwlr' : 'pwl';
    if (R != null) st.f.rst = R;
    st.f.td = TDv || '0';
  } else if (fn === 'PAT') {
    const nums = [], keys = {};
    let bits = '';
    a.forEach(t => { let mm; if ((mm = /^(RB|R)=(.*)$/i.exec(t))) keys[mm[1].toUpperCase()] = mm[2]; else if (/^b[01mz]+$/i.test(t)) bits += t.slice(1); else nums.push(t); });
    if (nums.length < 6 || !bits) return null;
    st.bits = bits;
    set(['hi', 'lo', 'td', 'tr', 'tf', 'ts'], nums);
    const rep = keys.R != null ? keys.R : '0';
    if (num(rep) !== 0) { st.tpl = 'patr'; st.f.rep = rep; st.f.rb = keys.RB || '1'; } else st.tpl = 'pat';
  } else if (fn === 'SFFM') {
    if (a.length < 3) return null;
    st.tpl = 'sffm'; set(['vo', 'va', 'fc', 'mdi', 'fs'], a);
  } else if (fn === 'AM') {
    if (a.length < 4) return null;
    st.tpl = 'am'; set(['sa', 'oc', 'fm', 'fc', 'td'], a); if (a[4] == null) st.f.td = '0';
  }
  return st;
}

// ------------------------------------------------------------ 數值計算 (預覽用, 照 HSPICE 的定義)
// 回傳 {f(t), bps(t0, t1), per (0 = 非週期), end (自動顯示範圍), fmax}
function evaluator(fu, tstep) {
  const N = x => (x == null || String(x).trim() === '') ? undefined : num(x);
  const ok = (...xs) => xs.every(x => x === undefined || isFinite(x));
  const rng = (t0, t1, start, per, offs, cap = 4000) => {      // 週期性的轉折點
    const out = [];
    if (!(per > 0) || !isFinite(per)) { offs.forEach(o => out.push(start + o)); return out.filter(t => t >= t0 && t <= t1); }
    let k = Math.max(0, Math.floor((t0 - start) / per) - 1);
    for (let c = 0; c < cap; c++, k++) { const b = start + k * per; if (b > t1) break; offs.forEach(o => { const t = b + o; if (t >= t0 && t <= t1) out.push(t); }); }
    return out;
  };
  switch (fu.fn) {
    case 'DC': { const v = N(fu.args[0]); if (!ok(v) || v === undefined) return null; return {f: () => v, bps: () => [], per: 0, end: 0, fmax: 0}; }
    case 'PULSE': {
      const [v1, v2] = [N(fu.args[0]), N(fu.args[1])];
      const td = N(fu.args[2]) || 0, tr = N(fu.args[3]) ?? tstep, tf = N(fu.args[4]) ?? tstep;
      const pw = N(fu.args[5]) ?? Infinity, per = N(fu.args[6]) ?? Infinity;
      if (!ok(v1, v2, td, tr, tf) || v1 === undefined || v2 === undefined || isNaN(pw) || isNaN(per)) return null;
      const f = t => {
        if (t < td) return v1;
        let x = t - td;
        if (isFinite(per) && per > 0) x %= per;
        if (x < tr) return v1 + (v2 - v1) * (tr > 0 ? x / tr : 1);
        x -= tr; if (x < pw) return v2;
        x -= pw; if (x < tf) return v2 + (v1 - v2) * (tf > 0 ? x / tf : 1);
        return v1;
      };
      const offs = [0, tr, tr + pw, tr + pw + tf].filter(isFinite);
      const once = td + tr + (isFinite(pw) ? pw + tf : 0);
      const end = isFinite(per) && per > 0 ? td + 3 * per : (once > 0 ? once + Math.max(once * 0.35, (tr + tf) * 4) : 1e-9);
      return {f, bps: (a, b) => rng(a, b, td, per, offs), per: isFinite(per) ? per : 0, end, fmax: 0, pulse: {td, tr, tf, pw, per}};
    }
    case 'SIN': {
      const [vo, va, fr] = [N(fu.args[0]), N(fu.args[1]), N(fu.args[2])];
      const td = N(fu.args[3]) || 0, th = N(fu.args[4]) || 0, ph = N(fu.args[5]) || 0;
      if (!ok(vo, va, fr, td, th, ph) || [vo, va, fr].includes(undefined) || !(fr > 0)) return null;
      const f = t => t < td ? vo + va * Math.sin(2 * Math.PI * ph / 360) : vo + va * Math.exp(-(t - td) * th) * Math.sin(2 * Math.PI * (fr * (t - td) + ph / 360));
      const end = td + (th > 0 ? Math.min(Math.max(4 / th, 2 / fr), 60 / fr) : 3 / fr);
      return {f, bps: (a, b) => td > a && td < b ? [td] : [], per: th > 0 ? 0 : 1 / fr, end, fmax: fr};
    }
    case 'EXP': {
      const [v1, v2] = [N(fu.args[0]), N(fu.args[1])];
      const td1 = N(fu.args[2]) || 0, tau1 = N(fu.args[3]) ?? tstep, td2 = N(fu.args[4]) ?? (td1 + tstep), tau2 = N(fu.args[5]) ?? tstep;
      if (!ok(v1, v2, td1, tau1, td2, tau2) || v1 === undefined || v2 === undefined || !(tau1 > 0) || !(tau2 > 0)) return null;
      const f = t => {
        if (t < td1) return v1;
        let v = v1 + (v2 - v1) * (1 - Math.exp(-(t - td1) / tau1));
        if (t >= td2) v += (v1 - v2) * (1 - Math.exp(-(t - td2) / tau2));
        return v;
      };
      return {f, bps: (a, b) => [td1, td2].filter(t => t >= a && t <= b), per: 0, end: Math.max(td2 + 5 * tau2, td1 + 5 * tau1), fmax: 0};
    }
    case 'PWL': {
      const P = fu.pts.map(p => [N(p[0]), N(p[1])]);
      const TDv = N(fu.TD) || 0, R = fu.R != null ? N(fu.R) : null;
      if (P.length < 2 || P.some(p => !ok(...p) || p[0] === undefined || p[1] === undefined) || !ok(TDv) || (fu.R != null && !ok(R))) return null;
      for (let i = 1; i < P.length; i++) if (!(P[i][0] > P[i - 1][0])) return null;
      const t0 = P[0][0], tl = P[P.length - 1][0], per = R != null ? tl - R : 0;
      const interp = x => {
        if (x <= t0) return P[0][1];
        if (x >= tl) return P[P.length - 1][1];
        let lo = 0, hi = P.length - 1;
        while (hi - lo > 1) { const md = (lo + hi) >> 1; if (P[md][0] <= x) lo = md; else hi = md; }
        const [xa, ya] = P[lo], [xb, yb] = P[hi];
        return ya + (yb - ya) * (x - xa) / (xb - xa);
      };
      const f = t => {
        let x = t - TDv;
        if (R != null && per > 0 && x > tl) x = R + ((x - tl) % per);
        return interp(x);
      };
      const bps = (a, b) => {
        const out = P.map(p => p[0] + TDv).filter(t => t >= a && t <= b);
        if (R != null && per > 0) {
          const offs = P.filter(p => p[0] > R).map(p => p[0] - R);
          out.push(...rng(a, b, TDv + tl, per, offs));
        }
        return out;
      };
      const span = tl - Math.min(t0, 0);
      return {f, bps, per: R != null && per > 0 ? per : 0, end: R != null && per > 0 ? TDv + tl + 2 * per : TDv + tl + span * 0.2, fmax: 0, pts: P, TD: TDv};
    }
    case 'PAT': {
      const [hi, lo, td, tr, tf, ts] = fu.args.map(N);
      if (!ok(hi, lo, td, tr, tf, ts) || [hi, lo, ts].includes(undefined) || !(ts > 0) || !/^[01mz]+$/.test(fu.bits || '')) return null;
      const L = [...fu.bits].map(c => c === '1' ? hi : c === '0' ? lo : (hi + lo) / 2);
      const n = L.length, rb = Math.max(1, Math.min(n, Math.round(N(fu.RB) || 1))) - 1, rep = fu.Rn != null ? Math.round(N(fu.Rn)) : 0;
      const seg = n - rb, total = rep === -1 ? Infinity : n + Math.max(0, rep) * seg;
      const lvl = k => {
        if (k < n) return L[k];
        if (k >= total) return L[n - 1];
        return L[rb + ((k - n) % seg)];
      };
      const tdd = td || 0, trr = tr || 0, tff = tf || 0;
      const f = t => {
        if (t < tdd) return L[0];
        const k = Math.floor((t - tdd) / ts), x = t - tdd - k * ts;
        const cur = lvl(k), prev = k > 0 ? lvl(k - 1) : cur;
        if (cur !== prev) { const rt = cur > prev ? trr : tff; if (x < rt) return prev + (cur - prev) * x / rt; }
        return cur;
      };
      const bps = (a, b) => { const out = []; let k = Math.max(0, Math.floor((a - tdd) / ts)); for (let c = 0; c < 20000; c++, k++) { const t = tdd + k * ts; if (t > b) break; out.push(t, t + trr, t + tff); } return out.filter(t => t >= a && t <= b); };
      const shown = rep === -1 ? n + 2 * seg : Math.min(total, n + 2 * seg);
      return {f, bps, per: rep === -1 ? seg * ts : 0, end: tdd + shown * ts * (rep === -1 ? 1 : 1.12), fmax: 0, bitsT: {td: tdd, ts, n, total}};
    }
    case 'SFFM': {
      const [vo, va, fc, mdi, fs] = fu.args.map(N);
      if (!ok(vo, va, fc, mdi, fs) || [vo, va, fc].includes(undefined) || !(fc > 0)) return null;
      const md = mdi || 0, fss = fs || 0;
      return {f: t => vo + va * Math.sin(2 * Math.PI * fc * t + md * Math.sin(2 * Math.PI * fss * t)), bps: () => [], per: fss > 0 ? 1 / fss : 1 / fc,
              end: fss > 0 ? 2 / fss : 5 / fc, fmax: fc + md * fss};
    }
    case 'AM': {
      const [sa, oc, fm, fc, td] = fu.args.map(N);
      if (!ok(sa, oc, fm, fc, td) || [sa, fc].includes(undefined) || !(fc > 0)) return null;
      const tdd = td || 0, o = oc || 0, fmm = fm || 0;
      return {f: t => t < tdd ? 0 : sa * (o + Math.sin(2 * Math.PI * fmm * (t - tdd))) * Math.sin(2 * Math.PI * fc * (t - tdd)), bps: (a, b) => tdd > a && tdd < b ? [tdd] : [],
              per: fmm > 0 ? 1 / fmm : 1 / fc, end: tdd + (fmm > 0 ? 2 / fmm : 5 / fc), fmax: fc + fmm};
    }
  }
  return null;
}

// 建議的 .tran
function tranOf(fu, ev, stop) {
  const c = [];
  if (ev && ev.pulse) [ev.pulse.tr, ev.pulse.tf, ev.pulse.pw, ev.pulse.per].forEach(x => isFinite(x) && x > 0 && c.push(x));
  if (ev && ev.fmax > 0) c.push(1 / ev.fmax / 2);
  if (ev && ev.per > 0) c.push(ev.per / 5);
  if (ev && ev.pts) for (let i = 1; i < ev.pts.length; i++) c.push(ev.pts[i][0] - ev.pts[i - 1][0]);
  if (ev && ev.bitsT) c.push(ev.bitsT.ts);
  if (fu.fn === 'PAT') fu.args.slice(3, 5).map(num).forEach(x => x > 0 && c.push(x));
  if (fu.fn === 'EXP') [num(fu.args[3]), num(fu.args[5])].forEach(x => x > 0 && c.push(x));
  let step = (c.length ? Math.min(...c) : stop) / 10;
  step = Math.max(step, stop / 1e6);
  return {step: niceDown(step), stop: niceUp(stop)};
}
function niceDown(x) { if (!(x > 0)) return x; const e = Math.pow(10, Math.floor(Math.log10(x))), m = x / e; return (m >= 5 ? 5 : m >= 2 ? 2 : 1) * e; }
function niceUp(x) { if (!(x > 0)) return x; const e = Math.pow(10, Math.floor(Math.log10(x))), m = x / e; return +((m <= 1 ? 1 : m <= 2 ? 2 : m <= 2.5 ? 2.5 : m <= 5 ? 5 : 10) * e).toPrecision(6); }
function niceStep(span, n) { const raw = span / n, e = Math.pow(10, Math.floor(Math.log10(raw))), m = raw / e; return (m < 1.5 ? 1 : m < 3.5 ? 2 : m < 7.5 ? 5 : 10) * e; }

// 全部算好: 給 UI / 外部使用
function compute(st, kind, viewOverride) {
  const {fu, text} = value(st, kind);
  const res = {fu, text, err: fu.err.slice(), warn: fu.warn.slice(), ev: null, periodic: false, per: 0};
  let fx = fu;
  if (fu.fn === 'RAW') {
    const p = parse(fu.text, kind);
    if (p) { fx = build(p, kind); res.canConvert = p; } else if (fu.text) res.warn.push('看不懂這段文字, 會原樣輸出, 但無法預覽 (可能含參數或 HSPICE 其他語法)');
  }
  const ev0 = fx.err && fx.err.length ? null : evaluator(fx, 1e-12);
  let end = ev0 ? ev0.end : 0;
  if (!(end > 0)) end = 1e-8;
  const vo = num(viewOverride);
  const view = vo > 0 ? vo : end;
  const ev = ev0 ? evaluator(fx, view / 1000) : null;
  res.ev = ev; res.view = view; res.auto = end;
  if (ev) {
    res.periodic = ev.per > 0; res.per = ev.per;
    res.tran = tranOf(fx, ev, view);
  } else if (!res.err.length && fu.fn !== 'RAW') res.warn.push('欄位裡有參數名稱或運算式: 會原樣輸出, 但無法預覽');
  if (st.useDC && fu.fn !== 'DC' && blank(st.dc)) res.err.push('勾了 DC 值但沒有填');
  ['acm', 'acp', 'dc'].forEach(k => { if (k === 'dc' ? st.useDC : st.useAC) { const x = String(st[k] || '').trim(); if (x && !isFinite(num(x))) res.warn.push(`${k === 'dc' ? 'DC 值' : 'AC 設定'} 不是數字 (會原樣輸出)`); } });
  return res;
}

// ------------------------------------------------------------ 畫預覽圖
const W = 720, H = 270, ML = 62, MR = 16, MT = 16, MB = 36;
function plotSvg(res, kind, opt = {}) {
  const ev = res.ev, unit = kind === 'I' ? 'A' : 'V';
  const pw = W - ML - MR, ph = H - MT - MB;
  if (!ev) return {svg: `<rect x="${ML}" y="${MT}" width="${pw}" height="${ph}" fill="#fafbfc" stroke="#e3e6ec"/><text x="${ML + pw / 2}" y="${MT + ph / 2}" text-anchor="middle" fill="#8a93a3" font-size="13">${res.err.length ? '請先修正下面的錯誤' : '無法預覽 (含參數或看不懂的語法)'}</text>`, map: null};
  const t1 = res.view, t0 = 0;
  const n = Math.min(24000, Math.max(1500, Math.ceil(t1 * (ev.fmax || 0) * 40)));
  const ts = new Set();
  for (let i = 0; i <= n; i++) ts.add(t0 + (t1 - t0) * i / n);
  ev.bps(t0, t1).forEach(t => { ts.add(t); const e = Math.max(Math.abs(t) * 1e-9, 1e-21); if (t - e > t0) ts.add(t - e); });
  const T = [...ts].sort((a, b) => a - b), V = T.map(ev.f);
  let lo = Math.min(...V), hi = Math.max(...V);
  if (ev.pts) ev.pts.forEach(p => { lo = Math.min(lo, p[1]); hi = Math.max(hi, p[1]); });
  if (hi - lo < 1e-30) { const d = Math.abs(hi) * 0.2 || 1; lo -= d; hi += d; }
  const pad = (hi - lo) * 0.1; lo -= pad; hi += pad;
  const X = t => ML + (t - t0) / (t1 - t0) * pw, Y = v => MT + (hi - v) / (hi - lo) * ph;
  let s = `<rect x="${ML}" y="${MT}" width="${pw}" height="${ph}" fill="#fff" stroke="#e3e6ec"/>`;
  const xs = niceStep(t1 - t0, 8), ys = niceStep(hi - lo, 5);
  for (let x = Math.ceil(t0 / xs) * xs; x <= t1 + xs * 1e-6; x += xs) {
    const xr = Math.round(x / xs) * xs, px = X(xr);
    s += `<line x1="${px.toFixed(1)}" y1="${MT}" x2="${px.toFixed(1)}" y2="${MT + ph}" stroke="#eef0f4"/><text x="${px.toFixed(1)}" y="${MT + ph + 15}" text-anchor="middle" font-size="10.5" fill="#8a93a3">${pretty(xr, 3)}</text>`;
  }
  for (let y = Math.ceil(lo / ys) * ys; y <= hi + ys * 1e-6; y += ys) {
    const yr = Math.abs(y) < ys * 1e-6 ? 0 : Math.round(y / ys) * ys, py = Y(yr);
    s += `<line x1="${ML}" y1="${py.toFixed(1)}" x2="${ML + pw}" y2="${py.toFixed(1)}" stroke="${yr === 0 ? '#cfd4dc' : '#eef0f4'}"/><text x="${ML - 6}" y="${(py + 3.5).toFixed(1)}" text-anchor="end" font-size="10.5" fill="#8a93a3">${pretty(yr, 3)}</text>`;
  }
  s += `<text x="${ML + pw}" y="${H - 4}" text-anchor="end" font-size="10.5" fill="#5b6475">時間 (s)</text><text x="12" y="${MT + 4}" font-size="10.5" fill="#5b6475">${unit}</text>`;
  // PULSE 尺寸標示
  if (ev.pulse && opt.annot !== false) {
    const {td, tr, tf, pw: pW, per} = ev.pulse, marks = [];
    const seg = (a, b, l) => { if (isFinite(a) && isFinite(b) && b > a && b <= t1) marks.push([a, b, l]); };
    seg(0, td, 'td'); seg(td, td + tr, 'tr'); seg(td + tr, td + tr + pW, 'pw'); seg(td + tr + pW, td + tr + pW + tf, 'tf');
    const yb = MT + ph - 10;
    marks.forEach(([a, b, l]) => {
      const xa = X(a), xb = X(b);
      s += `<line x1="${xb.toFixed(1)}" y1="${MT}" x2="${xb.toFixed(1)}" y2="${MT + ph}" stroke="#c9d6f5" stroke-dasharray="3 3"/>`;
      if (xb - xa > 16) s += `<line x1="${(xa + 2).toFixed(1)}" y1="${yb}" x2="${(xb - 2).toFixed(1)}" y2="${yb}" stroke="#7d9be6" marker-start="url(#wvA)" marker-end="url(#wvA)"/><text x="${((xa + xb) / 2).toFixed(1)}" y="${yb - 4}" text-anchor="middle" font-size="10" fill="#2f5bd3">${l}</text>`;
    });
    if (isFinite(per) && per > 0 && td + per <= t1) {
      const xa = X(td), xb = X(td + per), yt = MT + 10;
      s += `<line x1="${xb.toFixed(1)}" y1="${MT}" x2="${xb.toFixed(1)}" y2="${MT + ph}" stroke="#c9d6f5" stroke-dasharray="3 3"/><line x1="${(xa + 2).toFixed(1)}" y1="${yt}" x2="${(xb - 2).toFixed(1)}" y2="${yt}" stroke="#7d9be6" marker-start="url(#wvA)" marker-end="url(#wvA)"/><rect x="${((xa + xb) / 2 - 42).toFixed(1)}" y="${yt - 7}" width="84" height="13" fill="#fff"/><text x="${((xa + xb) / 2).toFixed(1)}" y="${yt + 3.5}" text-anchor="middle" font-size="10" fill="#2f5bd3">per = ${pretty(per)}s</text>`;
    }
  }
  if (ev.per > 0 && !ev.pulse) {         // 其他週期波形: 標一個週期
    const st0 = ev.pts ? (ev.TD + (ev.pts[ev.pts.length - 1][0] - ev.per)) : 0, a = Math.max(0, st0), b = a + ev.per;
    if (b <= t1 && X(b) - X(a) > 60) {
      const yt = MT + 10, xa = X(a), xb = X(b);
      s += `<line x1="${(xa + 2).toFixed(1)}" y1="${yt}" x2="${(xb - 2).toFixed(1)}" y2="${yt}" stroke="#7d9be6" marker-start="url(#wvA)" marker-end="url(#wvA)"/><rect x="${((xa + xb) / 2 - 46).toFixed(1)}" y="${yt - 7}" width="92" height="13" fill="#fff"/><text x="${((xa + xb) / 2).toFixed(1)}" y="${yt + 3.5}" text-anchor="middle" font-size="10" fill="#2f5bd3">週期 ${pretty(ev.per)}s</text>`;
    }
  }
  let d = '';
  T.forEach((t, i) => { d += (i ? 'L' : 'M') + X(t).toFixed(2) + ' ' + Y(V[i]).toFixed(2); });
  s += `<path d="${d}" fill="none" stroke="#2563eb" stroke-width="1.8" stroke-linejoin="round"/>`;
  if (ev.pts && opt.points) ev.pts.forEach((p, i) => {
    const px = X(p[0] + ev.TD), py = Y(p[1]);
    if (px >= ML - 1 && px <= ML + pw + 1) s += `<circle class="wv-pt" data-i="${i}" cx="${px.toFixed(1)}" cy="${py.toFixed(1)}" r="5.5" fill="#fff" stroke="#2563eb" stroke-width="1.8"/>`;
  });
  const defs = '<defs><marker id="wvA" viewBox="0 0 8 8" refX="4" refY="4" markerWidth="7" markerHeight="7" orient="auto-start-reverse"><path d="M0,1 L6,4 L0,7" fill="none" stroke="#7d9be6" stroke-width="1.2"/></marker></defs>';
  return {svg: defs + s, map: {X, Y, t0, t1, lo, hi, x2t: px => t0 + (px - ML) / pw * (t1 - t0), y2v: py => hi - (py - MT) / ph * (hi - lo), ML, MT, pw, ph}};
}

// ------------------------------------------------------------ 編輯器 UI
function ui(root, o = {}) {
  let kind = o.kind === 'I' ? 'I' : 'V';
  let st = o.state ? clone(o.state) : (o.value != null && String(o.value).trim() ? (parse(o.value, kind) || Object.assign(fresh(kind, 'custom'), {raw: String(o.value).trim()})) : fresh(kind));
  let res = null, map = null, drag = null;
  root.classList.add('wv');
  root.innerHTML = `<div class="wv-tpl"></div>
<div class="wv-main"><div class="wv-left"><div class="wv-form"></div><div class="wv-opts"></div></div>
<div class="wv-right"><div class="wv-plot"><svg viewBox="0 0 ${W} ${H}" preserveAspectRatio="xMidYMid meet"></svg><div class="wv-ro"></div>
<div class="wv-pbar"><span class="wv-kind"></span><span style="flex:1"></span><label>顯示到 <input class="wv-view" placeholder="自動" spellcheck="false"> s</label><button type="button" class="wv-btn wv-fit">自動</button></div></div>
<div class="wv-msg"></div>${o.showOut === false ? '' : '<div class="wv-out"></div>'}</div></div>`;
  const q = s => root.querySelector(s);
  const svg = q('svg'), ro = q('.wv-ro');
  const unitOf = u => ({v: kind === 'I' ? 'A' : 'V', t: 's', f: 'Hz', pct: '%', deg: '°', inv: '1/s', x: ''}[u]);

  function drawTpl() {
    q('.wv-tpl').innerHTML = GRP.map(([g, gl]) => `<div class="wv-g"><div class="wv-gt">${gl}</div><div class="wv-chips">${TPL.filter(t => t.grp === g).map(t =>
      `<button type="button" class="wv-chip${t.id === st.tpl ? ' on' : ''}" data-t="${t.id}" title="${esc(t.tip || t.name)}">${iconSvg(t.id)}<span>${t.name}</span></button>`).join('')}</div></div>`).join('');
    root.querySelectorAll('.wv-chip').forEach(b => b.onclick = () => switchTo(b.dataset.t));
  }
  function switchTo(id) {
    if (id === st.tpl) return;
    if (id === 'custom' && st.tpl !== 'custom') st.raw = res ? res.text : '';
    st.tpl = id; st.view = '';
    drawTpl(); drawForm(); update();
  }
  function hintOf(fd, val) {
    if (fd.unit === 'x' || blank(val)) return ['', ''];
    const x = num(val);
    if (!isFinite(x)) return [`不是數字: 會原樣輸出 (當成參數 / 運算式)`, 'w'];
    if (/^[-+]?[\d.]+(e[-+]?\d+)?M[a-z]*$/.test(String(val).trim()) && !/meg/i.test(val)) return [`= ${pretty(x)}${unitOf(fd.unit)} — 注意: M 是 milli (10⁻³), 百萬要寫 meg`, 'w'];
    if (/^[-+]?[\d.]+(e[-+]?\d+)?a$/i.test(String(val).trim())) return [`= ${pretty(x)}${unitOf(fd.unit)} — 注意: a 是 atto (10⁻¹⁸)`, 'w'];
    let h = '= ' + pretty(x) + unitOf(fd.unit);
    if (fd.unit === 'f' && x > 0) h += ` (週期 ${pretty(1 / x)}s)`;
    if (fd.unit === 't' && fd.key === 'ts' && x > 0) h += ` (${pretty(1 / x)}bps)`;
    return [h, ''];
  }
  function drawForm() {
    const t = TP[st.tpl], box = q('.wv-form');
    let h = `<div class="wv-ft">${t.name}${t.tip ? `<span>${esc(t.tip)}</span>` : ''}</div>`;
    if (t.id === 'custom') h += `<textarea class="wv-raw" rows="4" spellcheck="false" placeholder="例如 PULSE(0 1.8 0 50p 50p 1n 2n)">${esc(st.raw)}</textarea><div class="wv-conv"></div>`;
    if (t.bits) h += `<div class="wv-f"><label>位元</label><input data-bits value="${esc(st.bits)}" spellcheck="false" placeholder="10110010"><div class="h wv-bh"></div></div>`;
    t.fields.forEach(fd => {
      const val = fv(st, fd.key, kind);
      h += `<div class="wv-f"><label>${fd.label}${unitOf(fd.unit) && fd.unit !== 'x' ? ` <i>(${unitOf(fd.unit)})</i>` : ''}</label><input data-k="${fd.key}" value="${esc(val)}" spellcheck="false"${fd.opt ? ' placeholder="(留白 = 預設)"' : ''}><div class="h" data-h="${fd.key}"></div></div>`;
    });
    if (t.pts) {
      h += `<div class="wv-pts"><div class="wv-pth"><span>#</span><span>時間 (s)</span><span>${kind === 'I' ? '電流 (A)' : '電壓 (V)'}</span><span></span></div>` +
        st.pts.map((p, i) => `<div class="wv-ptr"><span>${i + 1}</span><input data-pt="${i}" data-c="0" value="${esc(p[0])}" spellcheck="false"><input data-pt="${i}" data-c="1" value="${esc(p[1])}" spellcheck="false"><button type="button" class="wv-x" data-del="${i}" title="刪除這一點">✕</button></div>`).join('') +
        `<div class="wv-pta"><button type="button" class="wv-btn wv-add">＋ 加一點</button><button type="button" class="wv-btn wv-sort">依時間排序</button></div><div class="wv-note">預覽圖上: 拖曳圓點調整、雙擊空白處加點、雙擊圓點刪除</div></div>`;
    }
    box.innerHTML = h;
    box.querySelectorAll('[data-k]').forEach(el => el.addEventListener('input', () => { st.f[el.dataset.k] = el.value; update(); }));
    const b = box.querySelector('[data-bits]'); if (b) b.addEventListener('input', () => { st.bits = b.value; update(); });
    const r = box.querySelector('.wv-raw'); if (r) r.addEventListener('input', () => { st.raw = r.value; update(); });
    box.querySelectorAll('[data-pt]').forEach(el => el.addEventListener('input', () => { st.pts[+el.dataset.pt][+el.dataset.c] = el.value; update(); }));
    box.querySelectorAll('[data-del]').forEach(el => el.onclick = () => { if (st.pts.length > 2) { st.pts.splice(+el.dataset.del, 1); drawForm(); update(); } });
    const add = box.querySelector('.wv-add');
    if (add) add.onclick = () => {
      const l = st.pts[st.pts.length - 1] || ['0', '0'], p = st.pts[st.pts.length - 2];
      const dt = p && isFinite(num(l[0]) - num(p[0])) ? num(l[0]) - num(p[0]) : 1e-9;
      st.pts.push([eng(num(l[0]) + dt, 4), l[1]]); drawForm(); update();
    };
    const so = box.querySelector('.wv-sort');
    if (so) so.onclick = () => { st.pts.sort((a, b) => num(a[0]) - num(b[0])); drawForm(); update(); };
    drawOpts();
  }
  function drawOpts() {
    const box = q('.wv-opts'), dcT = st.tpl === 'dc';
    box.innerHTML = `<div class="wv-ft">其他設定</div>` +
      (dcT ? '' : `<label class="wv-ck"><input type="checkbox" data-o="useDC"${st.useDC ? ' checked' : ''}> DC 值 (給 .op / .dc 用)</label><div class="wv-f wv-sub"${st.useDC ? '' : ' hidden'}><label>DC</label><input data-s="dc" value="${esc(st.dc)}"><div class="h"></div></div>`) +
      `<label class="wv-ck"><input type="checkbox" data-o="useAC"${st.useAC ? ' checked' : ''}> AC 小訊號 (給 .ac 用)</label><div class="wv-sub"${st.useAC ? '' : ' hidden'}><div class="wv-f"><label>幅度</label><input data-s="acm" value="${esc(st.acm)}"><div class="h"></div></div><div class="wv-f"><label>相位 (°)</label><input data-s="acp" value="${esc(st.acp)}"><div class="h"></div></div></div>`;
    box.querySelectorAll('[data-o]').forEach(el => el.onchange = () => { st[el.dataset.o] = el.checked; drawOpts(); update(); });
    box.querySelectorAll('[data-s]').forEach(el => el.addEventListener('input', () => { st[el.dataset.s] = el.value; update(); }));
  }
  function update() {
    res = compute(st, kind, st.view);
    const t = TP[st.tpl];
    t.fields.forEach(fd => {
      const el = root.querySelector(`[data-h="${fd.key}"]`), inp = root.querySelector(`[data-k="${fd.key}"]`);
      if (!el) return;
      const [h, cls] = hintOf(fd, fv(st, fd.key, kind));
      el.textContent = h; el.className = 'h' + (cls ? ' ' + cls : '');
      inp.classList.toggle('bad', !fd.opt && blank(fv(st, fd.key, kind)));
    });
    root.querySelectorAll('[data-pt]').forEach(el => el.classList.toggle('bad', blank(el.value) || !isFinite(num(el.value)) && el.dataset.c === '0'));
    const bh = q('.wv-bh');
    if (bh) { const b = String(st.bits || '').replace(/^b/i, '').replace(/[\s_]/g, ''); bh.textContent = b ? `${b.length} 個位元` + (isFinite(num(fv(st, 'ts', kind))) ? `, 一輪 ${pretty(b.length * num(fv(st, 'ts', kind)))}s` : '') : ''; }
    const cv = q('.wv-conv');
    if (cv) { cv.innerHTML = res.canConvert ? `<button type="button" class="wv-btn">→ 轉成「${TP[res.canConvert.tpl].name}」用表單編輯</button>` : ''; const bb = cv.querySelector('button'); if (bb) bb.onclick = () => { st = Object.assign(res.canConvert, {view: ''}); drawTpl(); drawForm(); update(); }; }
    drawPlot();
    q('.wv-kind').innerHTML = res.ev ? (res.periodic ? `<span class="wv-tag">週期性</span>週期 ${pretty(res.per)}s · 頻率 ${pretty(1 / res.per)}Hz` : `<span class="wv-tag once">非週期</span>`) : '';
    const vi = q('.wv-view'); if (document.activeElement !== vi) vi.value = st.view || ''; vi.placeholder = '自動 ' + pretty(res.auto, 3);
    q('.wv-msg').innerHTML = res.err.map(e => `<div class="e">✕ ${esc(e)}</div>`).join('') + res.warn.map(w => `<div class="w">⚠ ${esc(w)}</div>`).join('');
    const out = q('.wv-out');
    if (out) out.innerHTML = `<div class="wv-oh"><b>HSPICE</b><span style="flex:1"></span><button type="button" class="wv-btn wv-cp">複製</button></div><pre>${esc(wrap((o.prefix ? o.prefix + ' ' : '') + res.text))}</pre>` +
      (res.tran ? `<div class="wv-tr">建議模擬: <code>.tran ${eng(res.tran.step)} ${eng(res.tran.stop)}</code></div>` : '');
    const cp = q('.wv-cp'); if (cp) cp.onclick = () => copy(wrap((o.prefix ? o.prefix + ' ' : '') + res.text), cp);
    if (o.onChange) o.onChange(st, res);
  }
  function drawPlot() {
    const P = plotSvg(res, kind, {points: !!TP[st.tpl].pts && res.ev && res.ev.pts});
    svg.innerHTML = P.svg + '<g class="wv-hv"></g>';
    map = P.map;
  }
  q('.wv-view').addEventListener('input', e => { st.view = e.target.value; update(); });
  q('.wv-fit').onclick = () => { st.view = ''; update(); };
  const pt = e => { const r = svg.getBoundingClientRect(); return [(e.clientX - r.left) * W / r.width, (e.clientY - r.top) * H / r.height]; };
  const roundT = (t, span) => { const s = niceStep(span, 200); return Math.round(t / s) * s; };
  svg.addEventListener('mousemove', e => {
    const hv = svg.querySelector('.wv-hv');
    if (!map || !res.ev) { ro.textContent = ''; return; }
    const [x, y] = pt(e);
    if (drag) {
      const P = st.pts, i = drag.i, span = map.t1 - map.t0;
      let t = roundT(map.x2t(x) - res.ev.TD, span), v = map.y2v(y);
      const prev = i > 0 ? num(P[i - 1][0]) : -Infinity, next = i < P.length - 1 ? num(P[i + 1][0]) : Infinity, minDt = span / 1000;
      t = Math.max(prev + minDt, Math.min(next - minDt, t)); if (i === 0 && num(P[0][0]) === 0) t = 0;
      const vs = niceStep(map.hi - map.lo, 100); v = Math.round(v / vs) * vs;
      P[i] = [eng(Math.max(t, 0), 4), eng(v, 4)];
      res = compute(st, kind, st.view = st.view || eng(map.t1, 4)); drawPlot();
      root.querySelectorAll(`[data-pt="${i}"]`).forEach(el => { el.value = P[i][+el.dataset.c]; });
      ro.textContent = `第 ${i + 1} 點: t = ${pretty(num(P[i][0]))}s, ${pretty(num(P[i][1]))}${kind === 'I' ? 'A' : 'V'}`;
      return;
    }
    if (x < map.ML || x > map.ML + map.pw) { hv.innerHTML = ''; ro.textContent = ''; return; }
    const t = map.x2t(x), v = res.ev.f(t);
    hv.innerHTML = `<line x1="${x}" y1="${map.MT}" x2="${x}" y2="${map.MT + map.ph}" stroke="#94a3b8" stroke-dasharray="2 3"/><circle cx="${x}" cy="${map.Y(v)}" r="3.5" fill="#2563eb"/>`;
    ro.textContent = `t = ${pretty(t)}s   ${kind === 'I' ? 'i' : 'v'} = ${pretty(v)}${kind === 'I' ? 'A' : 'V'}`;
  });
  svg.addEventListener('mouseleave', () => { if (!drag) { const hv = svg.querySelector('.wv-hv'); if (hv) hv.innerHTML = ''; ro.textContent = ''; } });
  svg.addEventListener('mousedown', e => {
    const c = e.target.closest('.wv-pt');
    if (c) { drag = {i: +c.dataset.i}; e.preventDefault(); }
  });
  window.addEventListener('mouseup', () => { if (drag) { drag = null; drawForm(); update(); } });
  svg.addEventListener('dblclick', e => {
    if (!TP[st.tpl].pts || !map || !res.ev) return;
    const c = e.target.closest('.wv-pt');
    if (c) { if (st.pts.length > 2) st.pts.splice(+c.dataset.i, 1); }
    else {
      const [x, y] = pt(e); if (x < map.ML || x > map.ML + map.pw) return;
      const span = map.t1 - map.t0, t = roundT(map.x2t(x) - res.ev.TD, span), vs = niceStep(map.hi - map.lo, 100), v = Math.round(map.y2v(y) / vs) * vs;
      if (st.pts.some(p => Math.abs(num(p[0]) - t) < span / 1000)) return;
      st.view = st.view || eng(map.t1, 4);
      st.pts.push([eng(t, 4), eng(v, 4)]); st.pts.sort((a, b) => num(a[0]) - num(b[0]));
    }
    drawForm(); update();
  });
  drawTpl(); drawForm(); update();
  return {
    get state() { return clone(st); },
    get result() { return res; },
    value: () => res.text,
    setKind(k) { kind = k === 'I' ? 'I' : 'V'; drawForm(); update(); },
    load(v) { const p = parse(v, kind); st = p || Object.assign(fresh(kind, 'custom'), {raw: String(v || '')}); drawTpl(); drawForm(); update(); return !!p; },
    setState(s) { st = clone(s); drawTpl(); drawForm(); update(); },
    setPrefix(p) { o.prefix = p; update(); },
  };
}
function copy(text, btn) {
  const done = () => { if (btn) { const t = btn.textContent; btn.textContent = '已複製 ✓'; setTimeout(() => { btn.textContent = t; }, 1200); } };
  if (navigator.clipboard && window.isSecureContext) navigator.clipboard.writeText(text).then(done, fb); else fb();
  function fb() { const a = document.createElement('textarea'); a.value = text; document.body.appendChild(a); a.select(); document.execCommand('copy'); a.remove(); done(); }
}
// 對話框 (畫圖頁用)
function dialog(o) {
  const ov = document.createElement('div');
  ov.className = 'wv-modal';
  ov.innerHTML = `<div class="wv-dlg"><div class="wv-dh">⏱ 波形編輯 <span class="wv-dn">${esc(o.title || '')}</span><span style="flex:1"></span><button type="button" class="wv-btn wv-close" title="Esc">✕</button></div><div class="wv-db"></div><div class="wv-df"><span class="wv-dm"></span><span style="flex:1"></span><button type="button" class="wv-btn wv-cancel">取消</button><button type="button" class="wv-btn pri wv-ok">套用到元件</button></div></div>`;
  document.body.appendChild(ov);
  const u = ui(ov.querySelector('.wv-db'), {kind: o.kind, value: o.value, prefix: o.prefix, onChange: (s, r) => {
    const ok = ov.querySelector('.wv-ok'); if (ok) ok.disabled = !!r.err.length;
    const m = ov.querySelector('.wv-dm'); if (m) m.textContent = r.err.length ? '有錯誤, 修正後才能套用' : '';
  }});
  const close = () => { ov.remove(); document.removeEventListener('keydown', key, true); };
  const key = e => { if (e.key === 'Escape') { e.stopPropagation(); close(); } else e.stopPropagation(); };
  document.addEventListener('keydown', key, true);
  ov.querySelector('.wv-close').onclick = close; ov.querySelector('.wv-cancel').onclick = close;
  ov.querySelector('.wv-ok').onclick = () => { if (u.result.err.length) return; o.onApply(u.value()); close(); };
  ov.addEventListener('mousedown', e => { if (e.target === ov) close(); });
  const first = ov.querySelector('.wv-form input'); if (first) first.focus();
  return u;
}
return {num, eng, pretty, parse, build, value, compute, wrap, fresh, ui, dialog, copy, TPL, evaluator};
})();'''

WAVE_TMPL = r'''<!DOCTYPE html><html lang="zh-Hant"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>波形產生器 → HSPICE</title>
<style>
__WAVE_CSS__
__UI_CSS__
*{box-sizing:border-box}
body{margin:0;background:#eef0f4;font:13px/1.45 -apple-system,"Segoe UI","PingFang TC","Microsoft JhengHei",sans-serif;color:#1d2433}
#top{display:flex;align-items:center;gap:12px;background:#1f2633;color:#fff;padding:10px 18px}
#top .logo{font-weight:700;font-size:15px;letter-spacing:.3px}
#top .logo b{color:#8fb4ff;font-weight:700}
#top .sub{color:#aeb8c9;font-size:12px}
#top .logo span{font-weight:500;color:#dfe5ef}
#top button{background:#2f3a4d;border:1px solid #46536b;color:#e6ebf3;border-radius:6px;padding:5px 12px;font:12.5px inherit;cursor:pointer}
#top button:hover{filter:brightness(1.15)}
#top button.pri{background:#2563eb;border-color:#2563eb}
#lay{display:grid;grid-template-columns:230px minmax(0,1fr);gap:14px;padding:14px;max-width:1500px;margin:0 auto}
@media(max-width:900px){#lay{grid-template-columns:1fr}}
.card{background:#fff;border:1px solid #dde1e8;border-radius:10px;padding:12px 14px}
.card h3{margin:0 0 8px;font-size:12px;color:#5b6475;letter-spacing:.5px}
#list .src{border:1px solid #e3e6ec;border-radius:8px;padding:7px 9px;margin-bottom:6px;cursor:pointer;background:#fff}
#list .src:hover{border-color:#a9bdf0}
#list .src.on{border-color:#2563eb;box-shadow:0 0 0 1px #2563eb inset;background:#f5f8ff}
#list .src b{font-family:ui-monospace,Menlo,Consolas,monospace;font-size:13px}
#list .src .nd{color:#8a93a3;font-family:ui-monospace,Menlo,Consolas,monospace;font-size:11.5px;margin-left:4px}
#list .src .sm{font-size:11.5px;color:#5b6475;margin-top:2px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
#list .src .sm i{font-style:normal;display:inline-block;font-size:10.5px;padding:0 6px;border-radius:8px;background:#eaf1ff;color:#1747b3;margin-right:4px}
#list .src .sm i.o{background:#eef0f4;color:#5b6475}
#list .src .sm i.x{background:#fff0f0;color:#b42318}
.lbtn{display:grid;grid-template-columns:1fr 1fr;gap:6px;margin-top:8px}
.lbtn button,.btn{border:1px solid #d5dae3;background:#fff;border-radius:6px;padding:5px 8px;font:12.5px inherit;color:#34405a;cursor:pointer}
.lbtn button:hover,.btn:hover{background:#f3f5f9}
.btn.pri{background:#2563eb;border-color:#2563eb;color:#fff}
#meta{display:flex;flex-wrap:wrap;gap:12px;align-items:center;margin-bottom:12px}
#meta label{font-size:12px;color:#5b6475;display:flex;align-items:center;gap:6px}
#meta input{width:110px;padding:4px 7px;border:1px solid #dde1e8;border-radius:6px;font:12.5px ui-monospace,Menlo,Consolas,monospace}
.seg{display:inline-flex;border:1px solid #d5dae3;border-radius:6px;overflow:hidden}
.seg button{border:none;background:#fff;padding:4px 12px;font:12.5px inherit;cursor:pointer;color:#34405a}
.seg button.on{background:#2563eb;color:#fff}
#all pre{background:#1f2633;color:#e6e9ef;border-radius:8px;padding:12px 14px;font:12.5px/1.6 ui-monospace,Menlo,Consolas,monospace;white-space:pre-wrap;word-break:break-all;margin:8px 0}
#all .hd{display:flex;align-items:center;gap:8px}
#all .hd h3{margin:0;flex:1}
.hint{font-size:12px;color:#5b6475}
#imp{position:fixed;inset:0;background:rgba(17,24,39,.45);display:none;align-items:center;justify-content:center;z-index:50}
#imp .box{background:#fff;border-radius:12px;width:min(720px,94vw);padding:16px 18px;box-shadow:0 24px 70px rgba(0,0,0,.3)}
#imp textarea{width:100%;height:220px;font:12.5px ui-monospace,Menlo,Consolas,monospace;border:1px solid #dde1e8;border-radius:8px;padding:8px}
#imp .row{display:flex;gap:8px;justify-content:flex-end;margin-top:10px;align-items:center}
#help{display:none;position:fixed;top:52px;right:16px;width:min(460px,92vw);background:#fff;border:1px solid #dde1e8;border-radius:10px;box-shadow:0 12px 40px rgba(0,0,0,.18);padding:12px 16px;z-index:40;font-size:12.5px}
#help ul{padding-left:18px;margin:6px 0}
#toast{position:fixed;bottom:18px;left:50%;transform:translateX(-50%);background:#1f2633;color:#fff;padding:7px 16px;border-radius:8px;font-size:12.5px;opacity:0;transition:opacity .2s;pointer-events:none}
</style></head><body>
<div id="top"><span class="logo"><b>hspice2sch</b> <span>· 波形產生器 → HSPICE</span></span><span class="sub">週期性 / 非週期波形, 即時預覽</span><span style="flex:1"></span>
<button id="b-imp">匯入現有電源…</button><button id="b-help">? 說明</button>__LANG_TG__</div>
<div id="help"><b>使用方式</b><ul>
<li>左邊是電源清單, 可以放很多個 (例如 clk、data、vin)。點一個來編輯。</li>
<li>上方選波形種類: <b>週期性</b> (方波、正弦、三角、鋸齒、任意週期、位元圖樣、FM、AM) 或 <b>非週期</b> (DC、單一脈衝、步階、斜坡、指數、阻尼正弦、任意 PWL、位元序列)。</li>
<li>數字可用 HSPICE 單位: f p n u m k meg g (<b>M = milli</b>, 百萬要寫 meg)。欄位下方會顯示實際數值。</li>
<li>欄位也可以填參數名稱 (例如 vdd), 會原樣輸出, 只是無法預覽。</li>
<li>任意 PWL: 在預覽圖上拖曳圓點、雙擊加點、雙擊點刪除。</li>
<li>「匯入現有電源」可以貼上 netlist 裡的 V / I 行, 轉成可以編輯的波形。</li>
<li>最下面是全部電源的 HSPICE 程式碼, 可以複製或下載 .sp (用 .include 引入)。</li></ul></div>
<div id="lay">
<div><div class="card"><h3>電源清單</h3><div id="list"></div>
<div class="lbtn"><button id="b-addv">＋ 電壓源 V</button><button id="b-addi">＋ 電流源 I</button><button id="b-dup">複製</button><button id="b-del">刪除</button></div></div></div>
<div><div class="card"><div id="meta"><label>名稱 <input id="m-name" spellcheck="false"></label><label>正端 n+ <input id="m-np" spellcheck="false"></label><label>負端 n− <input id="m-nn" spellcheck="false"></label>
<label>種類 <span class="seg"><button data-k="V">電壓 V</button><button data-k="I">電流 I</button></span></label></div><div id="ed"></div></div>
<div class="card" id="all" style="margin-top:14px"><div class="hd"><h3>全部電源的 HSPICE 程式碼</h3><label class="hint"><input type="checkbox" id="o-tran" checked> 加上建議的 .tran</label><button class="btn" id="b-cp">複製</button><button class="btn pri" id="b-dl">下載 .sp</button></div><pre id="code"></pre><div class="hint" id="tinfo"></div></div></div>
</div>
<div id="imp"><div class="box"><b>匯入現有電源</b><div class="hint" style="margin:4px 0 8px">貼上 netlist 裡的電源行 (V 或 I 開頭, 可含 + 續行), 每一行會變成一個電源。</div>
<textarea id="imp-t" spellcheck="false" placeholder="Vclk clk 0 PULSE(0 1.8 0 50p 50p 0.95n 2n)
Vin in 0 DC 0.9 AC 1 SIN(0.9 0.1 1meg)
Ibias vdd b 10u"></textarea><div class="row"><span class="hint" id="imp-m" style="flex:1"></span><label class="hint"><input type="checkbox" id="imp-r"> 取代目前清單</label><button class="btn" id="imp-c">取消</button><button class="btn pri" id="imp-ok">匯入</button></div></div></div>
<div id="toast"></div>
<script>__I18N_JS__</script>
<script>I18N.block('#help', `<b>How to use</b><ul>
<li>The list on the left holds your sources (e.g. clk, data, vin). Click one to edit it.</li>
<li>Pick a waveform at the top: <b>periodic</b> (square, sine, triangle, sawtooth, periodic PWL, bit pattern, FM, AM) or <b>non-periodic</b> (DC, single pulse, step, ramp, exponential, damped sine, arbitrary PWL, bit sequence).</li>
<li>Numbers take HSPICE suffixes: f p n u m k meg g (<b>M = milli</b>; write meg for mega). The value actually used is shown under each field.</li>
<li>Fields may hold parameter names (e.g. vdd): they are output as typed, just without a preview.</li>
<li>Arbitrary PWL: drag the points on the preview, double-click to add, double-click a point to delete.</li>
<li>“Import sources…” takes V / I lines pasted from a netlist and turns them into editable waveforms.</li>
<li>The bottom box has the HSPICE code for every source; copy it or download a .sp to .include.</li></ul>`);</script>
<script>
__WAVE_JS__
(() => {
const KEY = 'hspice2sch-wave:v1', $ = id => document.getElementById(id);
const esc = s => String(s == null ? '' : s).replace(/[&<>"]/g, c => ({'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;'}[c]));
const mk = (name, np, nn, kind, st) => ({name, np, nn, kind, st: st || Wave.fresh(kind, kind === 'I' ? 'dc' : 'clock')});
let D;
try { D = JSON.parse(localStorage.getItem(KEY) || 'null'); } catch (e) { D = null; }
if (!D || !Array.isArray(D.src) || !D.src.length) {
  const s2 = Wave.fresh('V', 'sine'), s3 = Wave.fresh('V', 'patr');
  D = {cur: 0, tran: true, src: [mk('Vclk', 'clk', '0', 'V'), mk('Vin', 'in', '0', 'V', s2), mk('Vdata', 'data', '0', 'V', s3)]};
}
let ed = null, saveT = 0;
const save = () => { clearTimeout(saveT); saveT = setTimeout(() => { try { localStorage.setItem(KEY, JSON.stringify(D)); } catch (e) {} }, 200); };
const toast = t => { const e = $('toast'); e.textContent = t; e.style.opacity = 1; clearTimeout(e._t); e._t = setTimeout(() => { e.style.opacity = 0; }, 1400); };
const head = s => `${s.name || '?'} ${s.np || '?'} ${s.nn || '0'}`;
function summary(s) {
  const r = Wave.compute(s.st, s.kind, s.st.view);
  const tag = r.err.length ? '<i class="x">錯誤</i>' : r.ev ? (r.periodic ? '<i>週期</i>' : '<i class="o">非週期</i>') : '<i class="o">—</i>';
  const name = (Wave.TPL.find(t => t.id === s.st.tpl) || {}).name || '';
  return {r, html: `${tag}${esc(name)}${r.periodic ? ' · ' + Wave.pretty(1 / r.per) + 'Hz' : ''}`};
}
function drawList() {
  $('list').innerHTML = D.src.map((s, i) => `<div class="src${i === D.cur ? ' on' : ''}" data-i="${i}"><b>${esc(s.name)}</b><span class="nd">${esc(s.np)} ${esc(s.nn)}</span><div class="sm">${summary(s).html}</div></div>`).join('');
  $('list').querySelectorAll('.src').forEach(el => el.onclick = () => select(+el.dataset.i));
}
function drawAll() {
  const lines = [], rs = [];
  D.src.forEach(s => { const r = Wave.compute(s.st, s.kind, s.st.view); rs.push(r); lines.push(Wave.wrap(head(s) + ' ' + r.text)); });
  const ok = rs.filter(r => r.tran);
  let tr = '';
  if (ok.length) {
    const step = Math.min(...ok.map(r => r.tran.step)), stop = Math.max(...ok.map(r => r.tran.stop));
    tr = `.tran ${Wave.eng(step)} ${Wave.eng(stop)}`;
    $('tinfo').textContent = `建議 .tran: 步階取所有電源裡最細的 (${Wave.pretty(step)}s), 結束時間取最長的 (${Wave.pretty(stop)}s)。可自行調整。`;
  } else $('tinfo').textContent = '';
  const bad = rs.filter(r => r.err.length).length;
  const txt = ['* ' + I18N.t('電源波形 (由 hspice2sch 波形產生器產生)')].concat(lines).concat(D.tran && tr ? [tr] : []).join('\n');
  $('code').textContent = txt + (bad ? '\n\n* ' + I18N.t(`注意: 有 ${bad} 個電源的設定有錯誤`) : '');
  return txt;
}
function select(i) {
  D.cur = Math.max(0, Math.min(i, D.src.length - 1));
  const s = D.src[D.cur];
  $('m-name').value = s.name; $('m-np').value = s.np; $('m-nn').value = s.nn;
  document.querySelectorAll('.seg button').forEach(b => b.classList.toggle('on', b.dataset.k === s.kind));
  ed = Wave.ui($('ed'), {kind: s.kind, state: s.st, prefix: head(s), onChange: st => { s.st = st; save(); drawList(); drawAll(); }});
  drawList(); drawAll(); save();
}
const cur = () => D.src[D.cur];
const uniq = base => { let n = base, k = 2; while (D.src.some(s => s.name.toLowerCase() === n.toLowerCase())) n = base + (k++); return n; };
['m-name', 'm-np', 'm-nn'].forEach(id => $(id).addEventListener('input', () => {
  const s = cur(), v = $(id).value.trim();
  if (id === 'm-name') { s.name = v; if (v && !/^[vi]/i.test(v)) $('m-name').style.borderColor = '#e5484d'; else $('m-name').style.borderColor = ''; }
  if (id === 'm-np') s.np = v; if (id === 'm-nn') s.nn = v;
  ed.setPrefix(head(s)); drawList(); drawAll(); save();
}));
document.querySelectorAll('.seg button').forEach(b => b.onclick = () => {
  const s = cur(); if (s.kind === b.dataset.k) return;
  s.kind = b.dataset.k;
  if (/^[vi]/i.test(s.name)) s.name = uniq(s.kind + s.name.slice(1));
  select(D.cur);
});
$('b-addv').onclick = () => { D.src.push(mk(uniq('V' + (D.src.length + 1)), 'n' + (D.src.length + 1), '0', 'V')); select(D.src.length - 1); };
$('b-addi').onclick = () => { D.src.push(mk(uniq('I' + (D.src.length + 1)), 'n' + (D.src.length + 1), '0', 'I')); select(D.src.length - 1); };
$('b-dup').onclick = () => { const s = JSON.parse(JSON.stringify(cur())); s.name = uniq(s.name + '_2'); D.src.splice(D.cur + 1, 0, s); select(D.cur + 1); };
$('b-del').onclick = () => {
  if (D.src.length <= 1) { toast('至少保留一個電源'); return; }
  if (!confirm(`刪除 ${cur().name}?`)) return;
  D.src.splice(D.cur, 1); select(Math.min(D.cur, D.src.length - 1));
};
$('o-tran').checked = D.tran !== false;
$('o-tran').onchange = e => { D.tran = e.target.checked; drawAll(); save(); };
$('b-cp').onclick = () => Wave.copy(drawAll(), $('b-cp'));
$('b-dl').onclick = () => {
  const a = document.createElement('a');
  a.href = URL.createObjectURL(new Blob([drawAll() + '\n'], {type: 'text/plain'}));
  a.download = 'sources.sp'; document.body.appendChild(a); a.click(); setTimeout(() => { URL.revokeObjectURL(a.href); a.remove(); }, 1000);
  toast('已下載 sources.sp');
};
$('b-help').onclick = e => { e.stopPropagation(); const h = $('help'); h.style.display = h.style.display === 'block' ? 'none' : 'block'; };
document.addEventListener('click', e => { if (!e.target.closest('#help')) $('help').style.display = 'none'; });
$('b-imp').onclick = () => { $('imp').style.display = 'flex'; $('imp-m').textContent = ''; $('imp-t').focus(); };
$('imp-c').onclick = () => { $('imp').style.display = 'none'; };
$('imp-ok').onclick = () => {
  const text = $('imp-t').value.replace(/\r/g, '').replace(/\n\s*\+/g, ' ');
  const got = [], skip = [];
  text.split('\n').forEach(l => {
    l = l.replace(/\$.*$/, '').trim();
    if (!l || l[0] === '*' || l[0] === '.') return;
    const m = /^([vi]\S*)\s+(\S+)\s+(\S+)\s*(.*)$/i.exec(l);
    if (!m) { skip.push(l); return; }
    const kind = m[1][0].toUpperCase();
    const st = Wave.parse(m[4] || '0', kind) || Object.assign(Wave.fresh(kind, 'custom'), {raw: m[4]});
    got.push(mk(m[1], m[2], m[3], kind, st));
  });
  if (!got.length) { $('imp-m').textContent = '沒有找到 V 或 I 開頭的電源行'; return; }
  if ($('imp-r').checked) D.src = got; else got.forEach(g => { g.name = uniq(g.name); D.src.push(g); });
  $('imp').style.display = 'none'; $('imp-t').value = '';
  select($('imp-r').checked ? 0 : D.src.length - got.length);
  toast(`匯入 ${got.length} 個電源` + (skip.length ? `, 略過 ${skip.length} 行` : ''));
};
select(D.cur || 0);
})();
</script></body></html>'''

# === WAVE END ===

DRAW_TMPL = r'''<!DOCTYPE html><html><head><meta charset="utf-8"><title>畫電路 → HSPICE netlist</title>
<style>
:root{--ink:#1d2433;--sub:#5b6475;--mute:#8a93a3;--line:#dde1e8;--line2:#e9ecf1;--bg:#eef0f4;--panel:#fff;
  --acc:#2563eb;--acc2:#e8f0fe;--hd:#1f2937;--warn:#b45309;--warnbg:#fff7ed;--ok:#15803d}
*{box-sizing:border-box}
html,body{height:100%}
body{margin:0;font:13px/1.45 -apple-system,BlinkMacSystemFont,"Segoe UI","PingFang TC","Microsoft JhengHei",sans-serif;
  background:var(--bg);color:var(--ink);display:flex;flex-direction:column;-webkit-font-smoothing:antialiased}
/* 標題列 */
#top{background:var(--hd);color:#e5e7eb;display:flex;align-items:center;gap:12px;padding:0 14px;height:40px;flex:none}
#top .logo{font-weight:650;font-size:14px;letter-spacing:.2px;color:#fff}
#top .logo i{font-style:normal;color:#93c5fd;font-weight:500}
#top .tag{font-size:11px;padding:1px 8px;border:1px solid #4b5563;border-radius:10px;color:#cbd5e1}
#top .sp{flex:1}
#top button{background:transparent;border-color:#4b5563;color:#e5e7eb}
#top button:hover{background:#374151}
/* 工具列 */
#bar{background:var(--panel);border-bottom:1px solid var(--line);padding:6px 12px;display:flex;flex-wrap:wrap;gap:10px;align-items:center;flex:none}
.grp{display:flex;align-items:center}
.grp>button{border-radius:0;margin-left:-1px}
.grp>button:first-child{border-radius:6px 0 0 6px;margin-left:0}
.grp>button:last-child{border-radius:0 6px 6px 0}
.grp .lbl{font-size:11px;color:var(--mute);margin-right:6px;text-transform:uppercase;letter-spacing:.4px}
button{font:inherit;font-size:12.5px;height:28px;padding:0 11px;border:1px solid #cfd5de;border-radius:6px;background:#fff;color:var(--ink);
  cursor:pointer;display:inline-flex;align-items:center;gap:5px;white-space:nowrap;position:relative}
button:hover{background:#f5f7fa;z-index:1}
button.on{border-color:var(--acc);background:var(--acc2);color:#1e40af;z-index:2}
button.pri{background:var(--acc);border-color:var(--acc);color:#fff}
button.pri:hover{background:#1d4ed8}
button:disabled{opacity:.38;cursor:default;background:#fff}
button .k{font-size:10.5px;color:var(--mute);border:1px solid var(--line);border-radius:3px;padding:0 3px;line-height:14px}
button.on .k{color:#3b5bdb;border-color:#bcd0fb}
.ck{display:inline-flex;align-items:center;gap:5px;color:var(--sub);font-size:12.5px;cursor:pointer;user-select:none}
.ck input{margin:0;accent-color:var(--acc)}
#zv{min-width:46px;text-align:center;font-size:12px;color:var(--sub);border-top:1px solid #cfd5de;border-bottom:1px solid #cfd5de;height:28px;line-height:26px;margin-left:-1px}
/* 主區 */
#main{flex:1;display:flex;min-height:0}
#pal{width:186px;background:var(--panel);border-right:1px solid var(--line);overflow:auto;padding:8px 10px 14px;flex:none}
#pal h4{font-size:10.5px;font-weight:600;color:var(--mute);text-transform:uppercase;letter-spacing:.6px;margin:10px 2px 6px}
#pal h4:first-child{margin-top:2px}
#pal .gr{display:grid;grid-template-columns:1fr 1fr;gap:6px}
#pal button{height:auto;flex-direction:column;justify-content:center;gap:1px;padding:5px 2px 4px;font-size:11px;color:var(--sub);border-color:var(--line);border-radius:7px}
#pal button:hover{border-color:#b9c3d3;background:#f8fafc}
#pal button.on{border-color:var(--acc);background:var(--acc2);color:#1e40af;box-shadow:0 0 0 1px var(--acc) inset}
#pal svg{width:64px;height:40px;pointer-events:none}
#wrap{flex:1;overflow:auto;background:var(--bg);padding:16px}
#cv{background:#fff;display:block;user-select:none;border:1px solid var(--line);border-radius:4px;box-shadow:0 1px 2px rgba(16,24,40,.05),0 4px 14px rgba(16,24,40,.06)}
/* 右側 */
#side{width:370px;background:var(--bg);border-left:1px solid var(--line);display:flex;flex-direction:column;padding:10px;gap:10px;overflow:auto;flex:none}
.card{background:var(--panel);border:1px solid var(--line);border-radius:8px;padding:10px 12px}
.card.grow{flex:1;display:flex;flex-direction:column;min-height:260px}
.card h3{display:flex;align-items:center;gap:6px;font-size:11px;font-weight:650;color:var(--sub);text-transform:uppercase;letter-spacing:.6px;margin:0 0 8px}
.card h3 .sp{flex:1}
.card h3 button{height:24px;font-size:11.5px;padding:0 8px;text-transform:none;letter-spacing:0}
.row{display:flex;align-items:center;gap:8px;margin:5px 0}
.row span{width:96px;flex:none;color:var(--sub);font-size:12px}
.row b{font-weight:600}
.row input,.row select,#extra{flex:1;font:inherit;font-size:12.5px;height:28px;padding:0 8px;border:1px solid #cfd5de;border-radius:6px;min-width:0;background:#fff;color:var(--ink)}
.row input:focus,.row select:focus,#extra:focus{outline:none;border-color:var(--acc);box-shadow:0 0 0 3px rgba(37,99,235,.15)}
#props .none{color:var(--mute);font-size:12px;padding:6px 0}
.sublbl{color:var(--sub);font-size:12px;margin:8px 0 4px}
#extra{width:100%;height:56px;padding:6px 8px;font-family:"SF Mono",Menlo,Consolas,monospace;font-size:11.5px;resize:vertical}
#card-nl .ck{margin:4px 0;font-size:12px}
#nl{flex:1;font-family:"SF Mono",Menlo,Consolas,monospace;font-size:12px;line-height:1.55;min-height:160px;white-space:pre;overflow:auto;
  border-radius:6px;padding:10px 12px;background:#0f172a;color:#e2e8f0}
#warn{font-size:12px;white-space:pre-wrap;color:var(--warn);background:var(--warnbg);border:1px solid #fed7aa;border-radius:6px;padding:6px 9px;margin-top:8px}
#warn:empty{display:none}
/* 說明與狀態列 */
#help{display:none;position:absolute;right:14px;top:44px;width:430px;z-index:20;background:#fff;border:1px solid var(--line);border-radius:10px;
  box-shadow:0 12px 32px rgba(16,24,40,.18);padding:12px 16px;font-size:12.5px;color:var(--sub);line-height:1.75}
#help.show{display:block}
#help b{color:var(--ink)}
#help ul{margin:4px 0 0;padding-left:18px}
kbd{font:11px "SF Mono",Menlo,Consolas,monospace;background:#f6f7f9;border:1px solid #d5dae2;border-bottom-width:2px;border-radius:4px;padding:0 4px;color:var(--ink)}
#status{flex:none;height:26px;display:flex;align-items:center;gap:16px;padding:0 14px;background:var(--panel);border-top:1px solid var(--line);font-size:11.5px;color:var(--sub)}
#status .sp{flex:1}
#st-mode{font-weight:600;color:var(--ink)}
#msg{color:var(--ok);font-weight:600}
__WAVE_CSS__
__UI_CSS__
.wvrow{display:flex;align-items:center;gap:8px;margin:2px 0 6px 0}
.wvrow .wvsum{font-size:11px;color:var(--mute);white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
</style></head><body>
<div id="top"><span class="logo">hspice2sch <i>· 畫電路 → HSPICE netlist</i></span><span class="tag" id="booktag"></span><span class="sp"></span>
<button id="b-help" title="操作說明">? 說明</button>__LANG_TG__</div>
<div id="help"><b>操作說明</b><ul>
<li>左邊點元件 → 在畫布上點一下放置 (可連續放, <kbd>Esc</kbd> 結束)</li>
<li><kbd>W</kbd> 畫線: 點起點、點轉折點, 點到 pin 或線上就自動結束; <kbd>空白鍵</kbd> 切換 先橫 → 先直 → 45° 斜線 (從斜放元件的 pin 開始會自動用斜線), 雙擊 / 右鍵 / <kbd>Esc</kbd> 結束</li>
<li>拖曳元件或線段移動 (相連的線會跟著) · 拖曳名稱文字可單獨移動位置 · 拖曳空白處框選</li>
<li><kbd>R</kbd> 旋轉 90° · <kbd>E</kbd> (或 <kbd>Shift</kbd>+<kbd>R</kbd>) 每按一次轉 45° (電阻 / 電容 / 電感 / 二極體 / 電源) · <kbd>F</kbd> 鏡像 · <kbd>S</kbd> 電阻 / 電容切換大小 · <kbd>Delete</kbd> 刪除</li>
<li><kbd>⌘/Ctrl</kbd>+<kbd>C</kbd> / <kbd>V</kbd> / <kbd>D</kbd> 複製貼上 · <kbd>⌘/Ctrl</kbd>+<kbd>Z</kbd> 復原</li>
<li>雙擊元件改屬性 · 線的端點碰到 pin / 另一條線就算相連 (十字交叉不算, 3 條以上分支才畫黑點) · 同名的 port / net 名稱視為相連</li></ul></div>
<div id="bar">
<div class="grp"><button id="m-sel" title="V / Esc">⬚ 選取 <span class="k">V</span></button><button id="m-wire" title="W">✎ 畫線 <span class="k">W</span></button></div>
<div class="grp"><button id="b-rot" title="R">⟳ 旋轉 <span class="k">R</span></button><button id="b-rot45" title="E 或 Shift+R: 每按一次轉 45° (兩腳元件)">45° <span class="k">E</span></button><button id="b-flip" title="F">⇋ 鏡像 <span class="k">F</span></button></div>
<div class="grp"><button id="b-dup" title="⌘/Ctrl+D">⧉ 複製</button><button id="b-del" title="Delete">✕ 刪除</button></div>
<div class="grp"><button id="b-undo" title="⌘/Ctrl+Z">↶ 復原</button><button id="b-redo" title="⌘/Ctrl+Shift+Z">↷ 重做</button></div>
<div class="grp"><button id="b-zo" title="縮小">−</button><span id="zv">100%</span><button id="b-zi" title="放大">+</button></div>
<label class="ck"><input type="checkbox" id="o-grid" checked>格點</label>
<label class="ck"><input type="checkbox" id="o-wl">標 W/L 與值</label>
<span style="flex:1"></span>
<div class="grp"><button id="b-open">開啟 JSON</button><button id="b-save">存檔 JSON</button><button id="b-svg">匯出 SVG</button></div>
<button id="b-clear" title="清除整張圖">全部清除</button>
<input type="file" id="file" accept=".json" style="display:none">
</div>
<div id="main">
<div id="pal"></div>
<div id="wrap"><svg id="cv" xmlns="http://www.w3.org/2000/svg"></svg></div>
<div id="side">
<div class="card"><h3>元件屬性</h3>
<div id="props"><div class="none">(點選一個元件)</div></div></div>
<div class="card"><h3>Netlist 設定</h3>
<div class="row"><span>電路名稱</span><input id="o-name"></div>
<div class="row"><span>輸出形式</span><select id="o-mode"><option value="subckt">.subckt (port 當成腳位)</option><option value="top">頂層電路 (可直接模擬)</option></select></div>
<div class="row" id="w-po"><span>腳位順序</span><input id="o-ports" placeholder="空白 = 自動 (輸入, 輸出, 電源)" spellcheck="false"></div>
<label class="ck" id="w-pp"><input type="checkbox" id="o-pp">VDD / 非 0 的地也列為 .subckt 腳位</label>
<label class="ck" id="w-vs"><input type="checkbox" id="o-vs">頂層: VDD 沒接電壓源時自動加上</label>
<div class="sublbl">其他指令 (.lib / .model / .tran …, 放在最後)</div>
<textarea id="extra" spellcheck="false"></textarea></div>
<div class="card grow" id="card-nl"><h3>Netlist<span class="sp"></span><button id="b-copy">複製</button><button id="b-dl" class="pri">⤓ 下載 .sp</button></h3>
<div id="nl"></div>
<div id="warn"></div></div>
</div>
</div>
<div id="status"><span id="st-mode"></span><span id="st-hint"></span><span class="sp"></span><span id="msg"></span><span id="st-count"></span></div>
<script>__I18N_JS__</script>
<script>I18N.block('#help', `<b>How to use</b><ul>
<li>Click a part on the left → click on the canvas to place it (keeps placing; <kbd>Esc</kbd> to stop)</li>
<li><kbd>W</kbd> wire: click the start point and each corner; it ends by itself on a pin or a wire. <kbd>Space</kbd> cycles horizontal-first → vertical-first → 45° diagonal (a wire from a slanted pin starts diagonal). Double-click / right-click / <kbd>Esc</kbd> to finish</li>
<li>Drag parts or wire segments to move them (connected wires follow) · drag a name label to move it alone · drag on empty space to box-select</li>
<li><kbd>R</kbd> rotate 90° · <kbd>E</kbd> (or <kbd>Shift</kbd>+<kbd>R</kbd>) rotate 45° per press (resistor / capacitor / inductor / diode / sources) · <kbd>F</kbd> mirror · <kbd>S</kbd> resistor / capacitor size · <kbd>Delete</kbd> delete</li>
<li><kbd>⌘/Ctrl</kbd>+<kbd>C</kbd> / <kbd>V</kbd> / <kbd>D</kbd> copy, paste, duplicate · <kbd>⌘/Ctrl</kbd>+<kbd>Z</kbd> undo</li>
<li>Double-click a part to edit its properties · a wire end touching a pin or another wire is connected (crossings are not; junction dots only where 3+ branches meet) · ports / net labels with the same name are connected</li>
<li>V / I sources: “⏱ Edit waveform…” in the properties panel sets PULSE / SIN / PWL / PAT … with a live preview</li></ul>`);</script>
<script>__WAVE_JS__</script>
<script>
const LIB = __LIB__;
const BOOK = '__BOOK__';
const CSS = `__CSS__
.w{stroke:#111}
.whit{stroke:transparent;stroke-width:10;fill:none}
.hit{fill:transparent;stroke:none}
.part{cursor:move}
.lab{cursor:grab}
.sel{fill:none;stroke:#1f6feb;stroke-width:1.2;stroke-dasharray:4 3}
.wsel{stroke:#1f6feb;stroke-width:4;opacity:.45;fill:none}
.ghost{opacity:.5;pointer-events:none}
.band{fill:rgba(31,111,235,.08);stroke:#1f6feb;stroke-dasharray:4 3}
.prev{stroke:#1f6feb;stroke-width:1.4;stroke-dasharray:5 3;fill:none}
.nc{fill:none;stroke:#d1242f;stroke-width:1.2}`;
document.head.insertAdjacentHTML('beforeend', '<style>' + CSS + '</style>');
const LK = {}; LIB.forEach(l => LK[l.key] = l);
const lib = p => p.sym || LK[p.key];     // 自帶符號 (從 netlist 匯入的 X 等元件) 或元件庫
const GRID = 5, W = 2400, H = 1600, STORE = 'hspice2sch:draw';
const DV = {u: [0, -1], d: [0, 1], l: [-1, 0], r: [1, 0]};
const cv = document.getElementById('cv');
const $ = id => document.getElementById(id);
$('booktag').textContent = BOOK === 'razavi' ? 'Razavi 風格' : 'Sedra/Smith 風格';
$('b-help').onclick = e => { e.stopPropagation(); $('help').classList.toggle('show'); };
document.addEventListener('mousedown', e => { if (!e.target.closest('#help,#b-help')) $('help').classList.remove('show'); });
const esc = s => String(s).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;');
const snap = v => Math.round(v / GRID) * GRID;
const K = (x, y) => x + ',' + y;
const UK = k => k.split(',').map(Number);
const san = s => String(s == null ? '' : s).trim().replace(/\s+/g, '_');
const clone = o => JSON.parse(JSON.stringify(o));

function rot(x, y, r) {
  if (r % 90) {      // 45 度 (電阻 / 電容 / 電感)
    const a = r * Math.PI / 180, c = Math.cos(a), s = Math.sin(a), f = v => Math.round(v * 1e6) / 1e6;
    return [f(x * c - y * s), f(x * s + y * c)];
  }
  const k = ((r / 90) % 4 + 4) % 4; for (let i = 0; i < k; i++) { const t = x; x = -y; y = t; } return [x, y];
}
const ROT45 = new Set(['res', 'cap', 'ind', 'res_s', 'cap_s', 'dio', 'vdc', 'vsig', 'idc']);     // 兩腳元件可轉 45 度
const SIZE = {res: 'res_s', res_s: 'res', cap: 'cap_s', cap_s: 'cap'};     // 標準 <-> 小尺寸 (線跟著)
function doSize(ids, small) {
  ids = ids.filter(i => SIZE[S.parts[i].key] && (small == null || S.parts[i].key.endsWith('_s') !== small));
  if (!ids.length) { if (small == null) flash('只有電阻 / 電容可調大小'); return; }
  push(); transformParts(ids, p => { p.key = SIZE[p.key]; delete p.lo; }); sel.w = new Set(); commit();
}
function tf(p, x, y) { const [a, b] = rot(x, y, p.rot); return [p.x + p.sx * a, p.y + b]; }
function leads(L) {      // 每個 pin 的引線長度 (符號裡從 pin 往元件內延伸的那段直線): 線碰到引線也算接到這個 pin
  if (L._lead) return L._lead;
  const seg = [], num = v => +v;
  (L.svg.match(/<line [^>]*>/g) || []).forEach(t => {
    const g = k => num((t.match(new RegExp(' ' + k + '="([-\\d.]+)"')) || [])[1]);
    seg.push([g('x1'), g('y1'), g('x2'), g('y2')]);
  });
  (L.svg.match(/<polyline [^>]*points="([^"]*)"/g) || []).forEach(t => {
    const q = t.match(/points="([^"]*)"/)[1].trim().split(/[\s,]+/).map(num);
    for (let i = 0; i + 3 < q.length; i += 2) seg.push([q[i], q[i + 1], q[i + 2], q[i + 3]]);
  });
  return L._lead = L.pins.map(([x, y, n, d]) => {
    const [ux, uy] = DV[d]; let best = 0;
    seg.forEach(([a, b, c, e]) => [[a, b, c, e], [c, e, a, b]].forEach(([a, b, c, e]) => {
      if (Math.abs(a - x) > 0.01 || Math.abs(b - y) > 0.01) return;
      const dx = c - a, dy = e - b, len = Math.hypot(dx, dy);
      if (len > best && Math.abs(dx * uy - dy * ux) < 0.01 && dx * ux + dy * uy < 0) best = len;   // 往元件內的共線段
    }));
    return best;
  });
}
function pinsOf(p) {
  const L = lib(p), ld = leads(L);
  return L.pins.map(([x, y, n, d], j) => {
    const [a, b] = tf(p, x, y), [u, v] = rot(DV[d][0], DV[d][1], p.rot);
    const [la, lb] = tf(p, x - DV[d][0] * ld[j], y - DV[d][1] * ld[j]);
    return {x: Math.round(a * 2) / 2, y: Math.round(b * 2) / 2, n, h: Math.abs(p.sx * u) > 0.5, ox: p.sx * u, oy: v, lx: la, ly: lb};   // 與編輯頁相同取到 0.5
  });
}
function leadEnds(q) {     // 接在 q 引線上的線端點
  const r = [];
  S.wires.forEach(w => [[w[0], w[1]], [w[2], w[3]]].forEach(([x, y]) => { if (onLead(q, x, y)) r.push(K(x, y)); }));
  return r;
}
function onLead(q, x, y) {     // (x, y) 在 q 的引線上 (不含 pin 本身)
  const dx = q.lx - q.x, dy = q.ly - q.y, len = Math.hypot(dx, dy);
  if (len < 4 || window.__noLead) return false;
  const t = ((x - q.x) * dx + (y - q.y) * dy) / (len * len), off = Math.abs((x - q.x) * dy - (y - q.y) * dx) / len;
  return off < 0.6 && t > 0.01 && t <= 1;
}
function pbox(p) {
  const b = lib(p).box, c = [tf(p, b[0], b[1]), tf(p, b[2], b[3]), tf(p, b[0], b[3]), tf(p, b[2], b[1])];
  const xs = c.map(v => v[0]), ys = c.map(v => v[1]);
  return [Math.min(...xs), Math.min(...ys), Math.max(...xs), Math.max(...ys)];
}
function onSeg(w, x, y, strict) {
  if (w[1] === w[3] && y === w[1]) {
    const a = Math.min(w[0], w[2]), b = Math.max(w[0], w[2]);
    return strict ? x > a && x < b : x >= a && x <= b;
  }
  if (w[0] === w[2] && x === w[0]) {
    const a = Math.min(w[1], w[3]), b = Math.max(w[1], w[3]);
    return strict ? y > a && y < b : y >= a && y <= b;
  }
  const dx = w[2] - w[0], dy = w[3] - w[1];
  if (dx && dy && Math.abs(Math.abs(dx) - Math.abs(dy)) < 0.01 && Math.abs((x - w[0]) * dy - (y - w[1]) * dx) < 0.5) {   // 45 度斜線
    const t = (x - w[0]) / dx;
    return strict ? t > 0.001 && t < 0.999 : t >= -0.001 && t <= 1.001;
  }
  return false;
}
const isDiag = w => w[0] !== w[2] && w[1] !== w[3];

// ---------------------------------------------------------------- state
function fresh() {
  return {parts: [], wires: [], opt: {name: 'mycell', mode: 'subckt', pp: true, vs: true, extra: '', grid: true, wl: false, ports: ''}};
}
function load() {
  try { const s = JSON.parse(localStorage.getItem(STORE)); if (s && s.parts && s.wires) return Object.assign(fresh(), s, {opt: Object.assign(fresh().opt, s.opt)}); } catch (e) {}
  return null;
}
let S = load() || fresh();
let mode = 'sel', placeKey = null, ghost = {x: -999, y: -999, rot: 0, sx: 1};
let wireStart = null, bend = 'h', bendSet = false, mouse = {x: 0, y: 0};
let sel = {p: new Set(), w: new Set()}, undo = [], redo = [], drag = null, zoom = 1, clip = null;
function save() { try { localStorage.setItem(STORE, JSON.stringify(S)); } catch (e) {} }
function push() { undo.push(JSON.stringify(S)); if (undo.length > 300) undo.shift(); redo = []; }
function clearSel() { sel = {p: new Set(), w: new Set()}; }
function commit() { save(); render(); showProps(); updateNetlist(); updBtns(); }
function flash(t) { $('msg').textContent = t; clearTimeout(flash.t); flash.t = setTimeout(() => $('msg').textContent = '', 2500); }

function nextName(prefix) {
  let mx = 0; const re = new RegExp('^' + prefix + '(\\d+)$', 'i');
  S.parts.forEach(p => { const m = re.exec(p.p.name || ''); if (m) mx = Math.max(mx, +m[1]); });
  return prefix + (mx + 1);
}
function newPart(key, x, y, r = 0, sx = 1) {
  const L = LK[key], p = {key, x, y, rot: r, sx, p: clone(L.props)};
  if (L.prefix) p.p.name = nextName(L.prefix);
  if (L.kind === 'T') {
    const used = new Set(S.parts.filter(q => lib(q).kind === 'T').map(q => q.p.name));
    const c = 'abcdefghijklmnopqrstuvwxyz'.split('').find(ch => !used.has(ch));
    p.p.name = c || 'in' + S.parts.length;
  }
  if (L.kind === 'N') p.p.name = nextName('net');
  return p;
}

// ---------------------------------------------------------------- 線的整理
function cleanup() {
  const seen = new Set();
  let ws = S.wires.filter(w => !(w[0] === w[2] && w[1] === w[3])).map(w =>
    (w[0] < w[2] || (w[0] === w[2] && w[1] < w[3])) ? w.slice() : [w[2], w[3], w[0], w[1]]);
  ws = ws.filter(w => { const k = w.join(','); if (seen.has(k)) return false; seen.add(k); return true; });
  // 同方向、首尾相接、中間沒有其他連接的兩段線合併成一段
  const pinSet = new Set(); S.parts.forEach(p => pinsOf(p).forEach(q => pinSet.add(K(q.x, q.y))));
  for (let changed = true; changed;) {
    changed = false;
    const ends = new Map();
    ws.forEach((w, i) => { [K(w[0], w[1]), K(w[2], w[3])].forEach(k => { if (!ends.has(k)) ends.set(k, []); ends.get(k).push(i); }); });
    for (const [k, ids] of ends) {
      if (ids.length !== 2 || pinSet.has(k)) continue;
      const [x, y] = UK(k);
      if (ws.some(w => onSeg(w, x, y, true))) continue;
      const a = ws[ids[0]], b = ws[ids[1]];
      if (isDiag(a) || isDiag(b)) continue;
      const ha = a[1] === a[3], hb = b[1] === b[3];
      if (ha !== hb) continue;
      const xs = [a[0], a[2], b[0], b[2]], ys = [a[1], a[3], b[1], b[3]];
      const m = ha ? [Math.min(...xs), y, Math.max(...xs), y] : [x, Math.min(...ys), x, Math.max(...ys)];
      ws = ws.filter((_, i) => i !== ids[0] && i !== ids[1]); ws.push(m); changed = true; break;
    }
  }
  S.wires = ws;
}

// 移動: keys = 會動的點; 相連線的端點跟著動, 必要時加轉角; 碰到不動的 pin / 線中間則補一小段線保持相連
function prepMove(keys, selP) {
  const anchors = new Set();
  S.parts.forEach((p, i) => { if (!selP.has(i)) pinsOf(p).forEach(q => { const k = K(q.x, q.y); if (keys.has(k)) anchors.add(k); }); });
  const list = S.wires.map(w => ({w: w.slice(), m1: keys.has(K(w[0], w[1])), m2: keys.has(K(w[2], w[3]))}));
  list.forEach(o => { if (!o.m1 && !o.m2) keys.forEach(k => { const [x, y] = UK(k); if (onSeg(o.w, x, y, true)) anchors.add(k); }); });
  anchors.forEach(k => { const [x, y] = UK(k); list.push({w: [x, y, x, y], m1: false, m2: true, stub: true}); });
  return list;
}
function applyMove(list, fn) {
  const out = [], extra = [];
  list.forEach(o => {
    const [x1, y1, x2, y2] = o.w;
    const a = o.m1 ? fn(x1, y1) : [x1, y1], b = o.m2 ? fn(x2, y2) : [x2, y2];
    if (a[0] === b[0] || a[1] === b[1] || (!o.stub && isDiag(o.w))) { out.push([a[0], a[1], b[0], b[1]]); return; }
    const horiz = o.stub ? true : y1 === y2;
    let c;
    if (o.m1 && !o.m2) { c = horiz ? [a[0], b[1]] : [b[0], a[1]]; out.push([b[0], b[1], c[0], c[1]]); extra.push([c[0], c[1], a[0], a[1]]); }
    else { c = horiz ? [b[0], a[1]] : [a[0], b[1]]; out.push([a[0], a[1], c[0], c[1]]); extra.push([c[0], c[1], b[0], b[1]]); }
  });
  return out.concat(extra);
}
function insertInline(i) {     // 元件放到線上: 元件底下的線剪掉, 線頭接到同一直線上的 pin (元件串進線裡, 不是疊在線上)
  const p = S.parts[i];
  if (!p || 'GPTN'.includes(lib(p).kind) || p.rot % 90) return false;
  makeRoom(i);
  for (let tries = 0; tries < 3; tries++) {
    const r = tryInline(i);
    if (r.shift) { transformParts([i], o => { o.x += r.shift[0]; o.y += r.shift[1]; }); continue; }     // 蓋到別的元件的 pin (例如 VDD): 對齊到那個 pin 再剪
    if (r.blocked) { flash('元件底下有接點, 線沒有剪 (請先移開或改接)'); return false; }
    if (r.cut) S.wires = r.out.filter(w => w[0] !== w[2] || w[1] !== w[3]);
    return r.cut;
  }
  return false;
}
function makeRoom(i) {     // 兩個元件 pin 對 pin 直接相接 (中間沒有線), 新元件放在接點上: 把一邊的元件 (連同直接相接的) 推開, 讓出位置
  const p = S.parts[i], q = pinsOf(p);
  if (q.length !== 2) return false;
  const [A, B] = q, hz = A.y === B.y;
  if (!hz && A.x !== B.x) return false;
  const along = t => hz ? t.x : t.y, c = hz ? A.y : A.x, lo = Math.min(along(A), along(B)), hi = Math.max(along(A), along(B)), len = hi - lo;
  const others = S.parts.flatMap((o, j) => j === i ? [] : pinsOf(o).map(t => ({j, t})));
  const byPt = new Map();
  others.forEach(o => { if ((hz ? o.t.y : o.t.x) === c && along(o.t) > lo && along(o.t) < hi) { const k = K(o.t.x, o.t.y); byPt.set(k, (byPt.get(k) || []).concat([o])); } });
  for (const [k, list] of byPt) {
    const [jx, jy] = UK(k), J = hz ? jx : jy;
    if (S.wires.some(w => onSeg(w, jx, jy))) continue;        // 有線經過的交給剪線處理
    const side = o => Math.sign(hz ? -o.t.ox : -o.t.oy);      // 元件本體在接點的哪一邊 (-1 = lo 側, +1 = hi 側)
    const loP = list.filter(o => side(o) < 0), hiP = list.filter(o => side(o) > 0);
    if (!loP.length || !hiP.length) continue;
    const center = (lo + hi) / 2, pushHi = center >= J;                   // 往放下的那一側推
    const seed = (pushHi ? hiP : loP).map(o => o.j), grp = new Set(seed), todo = seed.slice();
    while (todo.length) {                                     // 連同 pin 對 pin 直接相接的元件一起推 (不經過接點 J)
      const g = todo.pop(), pk = new Set(pinsOf(S.parts[g]).map(t => K(t.x, t.y)).filter(x => x !== k));
      S.parts.forEach((o, j) => { if (j !== i && !grp.has(j) && pinsOf(o).some(t => pk.has(K(t.x, t.y)))) { grp.add(j); todo.push(j); } });
    }
    const dv = pushHi ? len : -len, d2 = hz ? [dv, 0] : [0, dv];
    const sh = (pushHi ? J - lo : J - hi), d1 = hz ? [sh, 0] : [0, sh];       // 新元件對齊: 一腳落在接點 J
    p.x += d1[0]; p.y += d1[1];
    const keys = new Set();
    grp.forEach(j => pinsOf(S.parts[j]).forEach(t => { keys.add(K(t.x, t.y)); leadEnds(t).forEach(x => keys.add(x)); }));
    const lst = prepMove(keys, grp);
    S.wires = applyMove(lst, (x, y) => [x + d2[0], y + d2[1]]);
    grp.forEach(j => { S.parts[j].x += d2[0]; S.parts[j].y += d2[1]; });
    return true;
  }
  return false;
}
function tryInline(i) {
  const p = S.parts[i], q = pinsOf(p), bx = pbox(p), out = [];
  let cut = false, blocked = false, shift = null;
  S.wires.forEach(w => {
    if (shift || blocked) { out.push(w); return; }
    const hz = w[1] === w[3], vt = w[0] === w[2];
    if (hz === vt) { out.push(w); return; }
    const c = hz ? w[1] : w[0], [L, R] = hz ? [bx[0], bx[2]] : [bx[1], bx[3]], [C0, C1] = hz ? [bx[1], bx[3]] : [bx[0], bx[2]];
    const a = Math.min(hz ? w[0] : w[1], hz ? w[2] : w[3]), b = Math.max(hz ? w[0] : w[1], hz ? w[2] : w[3]);
    if (c < C0 || c > C1 || b <= L || a >= R) { out.push(w); return; }
    const ps = q.filter(t => (hz ? t.y : t.x) === c).map(t => hz ? t.x : t.y).filter(v => v >= Math.min(a, L) && v <= Math.max(b, R)).sort((u, v) => u - v);
    if (!ps.length) { out.push(w); return; }       // 這條直線上沒有 pin: 只是交叉經過, 不動
    const mid = (L + R) / 2, lp = ps[0] <= mid ? ps[0] : null, rp = ps[ps.length - 1] >= mid ? ps[ps.length - 1] : null;
    const ends = [lp == null ? L : lp, rp == null ? R : rp];
    const along = (x, y) => hz ? x : y, on = (x, y) => (hz ? y === c : x === c);
    const inCut = (x, y) => on(x, y) && along(x, y) > ends[0] && along(x, y) < ends[1];
    // 別的元件的 pin 落在要剪的那段裡: 把元件挪過去, 讓最近的 pin 對齊它
    const pin = S.parts.flatMap((o, j) => j === i ? [] : pinsOf(o)).find(t => inCut(t.x, t.y));
    if (pin) {
      const v = along(pin.x, pin.y), mine = [lp, rp].filter(u => u != null).sort((u, z) => Math.abs(u - v) - Math.abs(z - v))[0];
      if (mine == null) { blocked = true; out.push(w); return; }
      const dv = v - mine; shift = hz ? [dv, 0] : [0, dv]; out.push(w); return;
    }
    // 其他方向的線接在要剪的那段中間 (T 型接點): 不動, 免得斷掉
    const sameLine = o => hz ? (o[1] === c && o[3] === c) : (o[0] === c && o[2] === c);
    if (S.wires.some(o => !sameLine(o) && (inCut(o[0], o[1]) || inCut(o[2], o[3])))) { blocked = true; out.push(w); return; }
    const seg = (u, v) => hz ? [u, c, v, c] : [c, u, c, v];
    cut = true;
    if (a < ends[0]) out.push(seg(a, ends[0]));
    if (b > ends[1]) out.push(seg(ends[1], b));
  });
  return {cut, blocked, shift, out};
}
function transformParts(ids, change) {      // 旋轉 / 鏡像 (相連的線跟著)
  ids.forEach(i => {
    const p = S.parts[i], old = pinsOf(p), onL = old.map(q => leadEnds(q).map(k => { const [x, y] = UK(k); return [k, Math.hypot(x - q.x, y - q.y)]; }));
    change(p);
    const nw = pinsOf(p), map = new Map();
    old.forEach((q, j) => map.set(K(q.x, q.y), [nw[j].x, nw[j].y]));
    nw.forEach((q, j) => onL[j].forEach(([k, d]) => {      // 接在引線上的線: 跟著移到新引線上同樣距離的位置
      const len = Math.hypot(q.lx - q.x, q.ly - q.y) || 1, t = Math.min(d, len) / len;
      map.set(k, [Math.round((q.x + (q.lx - q.x) * t) * 2) / 2, Math.round((q.y + (q.ly - q.y) * t) * 2) / 2]);
    }));
    const list = prepMove(new Set(map.keys()), new Set([i]));
    S.wires = applyMove(list, (x, y) => map.get(K(x, y)) || [x, y]);
  });
  cleanup();
}

// ---------------------------------------------------------------- 連線分析 / netlist
function analyze() {
  const par = new Map();
  const f = k => { if (!par.has(k)) par.set(k, k); while (par.get(k) !== k) { par.set(k, par.get(par.get(k))); k = par.get(k); } return k; };
  const uni = (a, b) => { a = f(a); b = f(b); if (a !== b) par.set(a, b); };
  const P = S.parts.map(pinsOf), pts = [];
  P.forEach(ps => ps.forEach(q => { f(K(q.x, q.y)); pts.push([q.x, q.y]); }));
  S.wires.forEach(w => { uni(K(w[0], w[1]), K(w[2], w[3])); pts.push([w[0], w[1]], [w[2], w[3]]); });
  S.wires.forEach(w => pts.forEach(([x, y]) => { if (onSeg(w, x, y, true)) uni(K(x, y), K(w[0], w[1])); }));
  P.forEach(ps => ps.forEach(q => S.wires.forEach(w => [[w[0], w[1]], [w[2], w[3]]].forEach(([x, y]) => { if (onLead(q, x, y)) uni(K(x, y), K(q.x, q.y)); }))));
  return {f, P};
}
function buildNetlist() {
  const {f, P} = analyze(), warn = [], nm = new Map(), o = S.opt;
  const kindOf = p => lib(p).kind;
  const gp = S.parts.find(p => kindOf(p) === 'G');
  const gndName = gp ? (san(gp.p.name) || '0') : '0';
  const vddNames = [];
  S.parts.forEach((p, i) => {
    const kd = kindOf(p), pri = {G: 4, P: 3, T: 2, N: 1}[kd];
    if (!pri) return;
    const n = san(p.p.name) || (kd === 'G' ? '0' : '');
    if (!n) return;
    if (kd === 'P' && !vddNames.includes(n)) vddNames.push(n);
    const r = f(K(P[i][0].x, P[i][0].y)), cur = nm.get(r);
    if (!cur || pri > cur.pri) { if (cur && cur.n !== n) warn.push(`同一條線同時叫 ${cur.n} 和 ${n} (用 ${n})`); nm.set(r, {n, pri}); }
    else if (cur.n !== n) warn.push(`同一條線同時叫 ${cur.n} 和 ${n} (用 ${cur.n})`);
  });
  // 同名 = 同一個 node
  const byName = new Map();
  for (const [r, v] of nm) { const k = v.n.toLowerCase(); if (byName.has(k)) { const r2 = byName.get(k); if (r2 !== r) { nm.delete(r); } } else byName.set(k, r); }
  const alias = new Map(); // 被合併的 root -> 名稱
  S.parts.forEach((p, i) => { const kd = kindOf(p); if (!'GPTN'.includes(kd)) return; const n = san(p.p.name) || (kd === 'G' ? '0' : ''); const r = f(K(P[i][0].x, P[i][0].y)); if (n && !nm.has(r) && !alias.has(r)) alias.set(r, n); });
  const used = new Set([...nm.values()].map(v => v.n.toLowerCase()).concat([...alias.values()].map(s => s.toLowerCase())));
  let k = 1;
  const netOf = (x, y) => {
    const r = f(K(x, y));
    if (alias.has(r)) return alias.get(r);
    if (!nm.has(r)) { while (used.has('n' + k)) k++; nm.set(r, {n: 'n' + k, pri: 0}); used.add('n' + k); }
    return nm.get(r).n;
  };
  // 每條 net 接了幾個 pin / 有沒有線
  const cnt = new Map(), who = new Map(), hasW = new Set();
  P.forEach((ps, i) => ps.forEach(q => { const r = f(K(q.x, q.y)); cnt.set(r, (cnt.get(r) || 0) + 1); if (!who.has(r)) who.set(r, (S.parts[i].p.name || lib(S.parts[i]).label) + '.' + q.n); }));
  S.wires.forEach(w => hasW.add(f(K(w[0], w[1]))));
  const lines = [], names = new Set();
  S.parts.forEach((p, i) => {
    const L = lib(p), q = p.p;
    if ('GPTN'.includes(L.kind)) return;
    let n = san(q.name) || L.prefix;
    if (n[0].toUpperCase() !== L.prefix && !(L.kind === 'M' && /^x/i.test(n))) n = L.prefix + n;   // xm1 … = 呼叫 PDK 的 MOS subckt, 保留
    const n0 = n; let c = 2;
    while (names.has(n.toLowerCase())) n = n0 + '_' + (c++);
    if (n !== n0) warn.push(`名稱重複: ${n0} 改成 ${n}`);
    names.add(n.toLowerCase());
    P[i].forEach(pp => { const r = f(K(pp.x, pp.y)); if (cnt.get(r) === 1 && !hasW.has(r)) warn.push(`${n} 的 ${pp.n} 沒有接線`); });
    const N = P[i].map(pp => netOf(pp.x, pp.y));
    if (N.length === 2 && N[0] === N[1] && 'RCLDVIFH'.includes(L.kind)) warn.push(`${n} 兩端接在同一個 net (${N[0]}), 被線短路了`);
    if (L.kind === 'M') {
      let b = san(q.bulk);
      if (!b) { b = L.pol === 'p' ? (vddNames[0] || 'vdd') : gndName; if (L.pol === 'p' && !vddNames.length) warn.push(`${n} (PMOS) 的 bulk 預設接 vdd, 但圖上沒有 VDD`); }
      lines.push(`${n} ${N[0]} ${N[1]} ${N[2]} ${b} ${san(q.model) || (L.pol === 'p' ? 'pch' : 'nch')}` +
                 (q.w ? ` W=${san(q.w)}` : '') + (q.l ? ` L=${san(q.l)}` : '') + (q.extra ? ' ' + q.extra.trim() : ''));
    } else if (L.kind === 'Q') lines.push(`${n} ${N[0]} ${N[1]} ${N[2]} ${san(q.model)}`);
    else if (L.kind === 'D') lines.push(`${n} ${N[0]} ${N[1]} ${san(q.model)}`);
    else if (L.key === 'opamp') lines.push(`${n} ${N[0]} ${gndName} ${N[1]} ${N[2]} ${String(q.value).trim()}`);
    else if ('FH'.includes(L.kind)) {
      const vc = san(q.vc);
      if (!vc) warn.push(`${n} 沒有填控制電流的電壓源`);
      else if (!S.parts.some(o => lib(o).kind === 'V' && ('v' + san(o.p.name).replace(/^v/i, '')).toLowerCase() === vc.toLowerCase()))
        warn.push(`${n} 的控制電壓源 ${vc} 不在圖上 (請放一顆名為 ${vc} 的電壓源, 例如 0V 的量測源)`);
      lines.push(`${n} ${N[0]} ${N[1]} ${vc || 'Vx'} ${String(q.value).trim()}`);
    } else if (L.kind === 'X') lines.push(`${n} ${L.order.map(o => typeof o === 'number' ? N[o] : o).join(' ')} ${String(q.tail || '').trim()}`.trim());
    else lines.push(`${n} ${N.join(' ')} ${String(q.value).trim()}`);
  });
  for (const [r, c] of cnt) if (c === 1 && hasW.has(r) && !(nm.get(r) && nm.get(r).pri > 0) && !alias.has(r)) warn.push(`線只接到一個 pin: ${who.get(r)}`);
  const title = san(o.name) || 'mycell', out = [`* ${title}  ${I18N.t('(由 hspice2sch 畫圖產生)')}`];
  if (!lines.length) return {text: out.concat(['* ' + I18N.t('(還沒有元件)')]).join('\n'), warn};
  if (o.mode === 'subckt') {
    const ports = [], add = n => { if (n && n !== '0' && !ports.includes(n)) ports.push(n); };
    const fixed = san(o.ports) ? String(o.ports).trim().split(/[\s,]+/) : [];
    if (fixed.length) {      // 指定腳位順序 (從 netlist 匯入時保留原本順序)
      const all = new Set(S.parts.map((p, i) => 'GPTN'.includes(kindOf(p)) ? netOf(P[i][0].x, P[i][0].y) : null).filter(Boolean));
      lines.forEach(l => l.split(/\s+/).forEach(t => all.add(t)));
      fixed.forEach(n => { if (all.has(n)) add(n); else warn.push(`腳位 ${n} 在圖上找不到`); });
    }
    ['in', 'inout', 'out'].forEach(d => S.parts.forEach((p, i) => { if (kindOf(p) === 'T' && (p.p.dir || 'in') === d) { const n = netOf(P[i][0].x, P[i][0].y); if (fixed.length && !ports.includes(n)) warn.push(`port ${n} 不在指定的腳位順序裡, 加在最後`); add(n); } }));
    if (o.pp && !fixed.length) { vddNames.forEach(add); if (gp) add(gndName); }
    if (!ports.length) warn.push('.subckt 沒有任何腳位: 請放「輸入/輸出 port」');
    out.push(`.subckt ${title} ${ports.join(' ')}`.trim(), ...lines, `.ends ${title}`);
    if (o.extra.trim()) out.push(o.extra.trim());
  } else {
    out.push(...lines);
    if (o.vs) vddNames.forEach(v => {
      const has = S.parts.some((p, i) => kindOf(p) === 'V' && P[i].some(q => netOf(q.x, q.y) === v));
      if (!has) { const pp = S.parts.find(p => kindOf(p) === 'P' && san(p.p.name) === v); out.push(`V${v} ${v} ${gndName} DC ${san(pp.p.volt) || '1.8'}`); }
    });
    if (o.extra.trim()) out.push(o.extra.trim());
    out.push('.end');
  }
  return {text: out.join('\n'), warn};
}
function updateNetlist() {
  const r = buildNetlist();
  $('nl').textContent = r.text;
  $('warn').textContent = r.warn.length ? '⚠ ' + [...new Set(r.warn)].join('\n⚠ ') : '';
  $('w-pp').style.display = S.opt.mode === 'subckt' && !san(S.opt.ports) ? '' : 'none';
  $('w-po').style.display = S.opt.mode === 'subckt' ? '' : 'none';
  $('w-vs').style.display = S.opt.mode === 'top' ? '' : 'none';
}

// ---------------------------------------------------------------- 繪圖
function subName(n, kind) {
  if (!n) return '';
  let h = n[0].toUpperCase(), r = n.slice(1);
  // 畫圖頁顯示真正的名稱 (跟屬性欄、netlist 一致); 課本的 Q 寫法只用在轉出的原理圖
  return r ? esc(h) + `<tspan class="sub" dy="3.5">${esc(r.toUpperCase())}</tspan>` : esc(h);
}
function pwrText(n) {
  if (/^v(dd|cc|ss|ee|pp)/i.test(n)) return 'V' + `<tspan class="sub" dy="3.5">${esc(n.slice(1).replace(/!$/, '').toUpperCase())}</tspan>`;
  return esc(n.toUpperCase());
}
const text = (c, x, y, a, s) => `<text class="${c}" x="${x}" y="${y}" text-anchor="${a}">${s}</text>`;
function ptxt(p, ox, oy) {
  const [x, y] = tf(p, ox, oy), dx = x - p.x, dy = y - p.y;
  if (Math.abs(dx) < 3) return [x, dy > 0 ? y + 11 : y, 'middle'];
  return [x, y, dx > 0 ? 'start' : 'end'];
}
function partSvg(p, i) {
  const L = lib(p), q = p.p;
  let s = `<g transform="translate(${p.x},${p.y}) scale(${p.sx},1) rotate(${p.rot})">${L.svg}</g>`;
  let t = '';
  if (L.kind === 'G') {
    if (!/^(0|gnd!?|vss!?|ground)$/i.test(q.name || '0')) { const [x, y, a] = ptxt(p, 14, 20); t += text('tpw', x, y, a, esc(q.name)); }
  } else if (L.kind === 'P') {
    const [x, y, a] = ptxt(p, L.lab[0], L.lab[1]); t += text('tpw', x, y, BOOK === 'razavi' ? 'start' : a, pwrText(q.name || 'vdd'));
  } else if (L.kind === 'T') {
    let x, y, a;
    const w = S.wires.find(w => (w[0] === p.x && w[1] === p.y) || (w[2] === p.x && w[3] === p.y));
    if (w) {     // 文字放在線的反方向
      const ox = w[0] === p.x && w[1] === p.y ? w[2] : w[0], oy = w[0] === p.x && w[1] === p.y ? w[3] : w[1];
      const ux = Math.sign(p.x - ox), uy = Math.sign(p.y - oy);
      x = p.x + ux * 8; y = p.y + uy * 8; a = ux > 0 ? 'start' : (ux < 0 ? 'end' : 'middle');
      if (a === 'middle' && uy > 0) y += 11;
    } else [x, y, a] = ptxt(p, -8, 0);
    t += text('tport', x, a === 'middle' ? y : y + 5, a, esc(q.name));
  } else if (L.kind === 'N') {
    t += text('tnode', p.x + 3, p.y - 5, 'start', esc(q.name));
  } else {
    const [x, y, a] = ptxt(p, L.lab[0], L.lab[1]);
    t += text('tn', x, y, a, subName(q.name, L.kind));
    if (S.opt.wl) {
      const v = L.kind === 'M' ? `${q.w}/${q.l}` : (q.value || q.model || q.tail || '');
      if (v) t += text('tv', x, y + 14, a, esc(v));
    }
  }
  if (!t) return s;
  const o = p.lo || [0, 0];
  return s + `<g class="lab"${i == null ? '' : ` data-lab="${i}"`}${o[0] || o[1] ? ` transform="translate(${o[0]},${o[1]})"` : ''}>${t}</g>`;
}
function marks() {
  const deg = new Map(), inc = (k, n = 1) => deg.set(k, (deg.get(k) || 0) + n);
  S.parts.forEach(p => pinsOf(p).forEach(q => inc(K(q.x, q.y))));
  S.wires.forEach(w => { inc(K(w[0], w[1])); inc(K(w[2], w[3])); });
  [...deg.keys()].forEach(k => { const [x, y] = UK(k); S.wires.forEach(w => { if (onSeg(w, x, y, true)) inc(k, 2); }); });
  // 黑點: 同一點有 3 個以上不同方向的分支才畫 (直線接續、轉角、標籤都不算)
  const br = new Map(), add = (k, d) => { if (!br.has(k)) br.set(k, new Set()); br.get(k).add(d); };
  const dir = (dx, dy) => ['r', 'dr', 'd', 'dl', 'l', 'ul', 'u', 'ur'][(Math.round(Math.atan2(dy, dx) / (Math.PI / 4)) + 8) % 8];   // 8 個方向 (45 度的 pin 是斜的)
  S.wires.forEach(w => {
    if (w[0] === w[2] && w[1] === w[3]) return;
    add(K(w[0], w[1]), dir(w[2] - w[0], w[3] - w[1])); add(K(w[2], w[3]), dir(w[0] - w[2], w[1] - w[3]));
  });
  S.parts.forEach(p => { if (lib(p).kind !== 'N') pinsOf(p).forEach(q => add(K(q.x, q.y), dir(-q.ox, -q.oy))); });
  [...br.keys()].forEach(k => { const [x, y] = UK(k); S.wires.forEach(w => { if (onSeg(w, x, y, true)) { add(k, dir(w[2] - w[0], w[3] - w[1])); add(k, dir(w[0] - w[2], w[1] - w[3])); } }); });
  const viaLead = new Set();
  S.parts.forEach(p => pinsOf(p).forEach(q => [...br.keys()].forEach(k => { const [x, y] = UK(k); if (onLead(q, x, y)) { add(k, dir(q.ox, q.oy)); add(k, dir(-q.ox, -q.oy)); viaLead.add(K(q.x, q.y)); } })));
  const dots = [], nc = [];
  br.forEach((d, k) => { if (d.size >= 3) dots.push(UK(k)); });
  S.parts.forEach(p => pinsOf(p).forEach(q => { if (deg.get(K(q.x, q.y)) === 1 && !viaLead.has(K(q.x, q.y))) nc.push([q.x, q.y]); }));
  return {dots, nc};
}
function bounds() {
  let x0 = 1e9, y0 = 1e9, x1 = -1e9, y1 = -1e9;
  const ext = (a, b, c, d) => { x0 = Math.min(x0, a); y0 = Math.min(y0, b); x1 = Math.max(x1, c); y1 = Math.max(y1, d); };
  S.parts.forEach(p => { const b = pbox(p); ext(b[0] - 40, b[1] - 20, b[2] + 60, b[3] + 24); });
  S.wires.forEach(w => ext(Math.min(w[0], w[2]), Math.min(w[1], w[3]), Math.max(w[0], w[2]), Math.max(w[1], w[3])));
  return x0 > x1 ? [0, 0, 200, 100] : [x0 - 10, y0 - 10, x1 + 10, y1 + 10];
}
function body(clean) {
  const g = [];
  S.wires.forEach((w, i) => {
    g.push(`<line class="w" x1="${w[0]}" y1="${w[1]}" x2="${w[2]}" y2="${w[3]}"/>`);
    if (!clean) {
      if (sel.w.has(i)) g.push(`<line class="wsel" x1="${w[0]}" y1="${w[1]}" x2="${w[2]}" y2="${w[3]}"/>`);
      g.push(`<line class="whit" data-w="${i}" x1="${w[0]}" y1="${w[1]}" x2="${w[2]}" y2="${w[3]}"/>`);
    }
  });
  S.parts.forEach((p, i) => {
    const b = pbox(p);
    g.push(clean ? partSvg(p) : `<g class="part" data-p="${i}"><rect class="hit" x="${b[0] - 3}" y="${b[1] - 3}" width="${b[2] - b[0] + 6}" height="${b[3] - b[1] + 6}"/>${partSvg(p, i)}</g>`);
    if (!clean && sel.p.has(i)) g.push(`<rect class="sel" x="${b[0] - 5}" y="${b[1] - 5}" width="${b[2] - b[0] + 10}" height="${b[3] - b[1] + 10}"/>`);
  });
  const m = marks();
  m.dots.forEach(([x, y]) => g.push(`<circle cx="${x}" cy="${y}" r="3" fill="#111"/>`));
  if (!clean) m.nc.forEach(([x, y]) => g.push(`<circle class="nc" cx="${x}" cy="${y}" r="3.5"/>`));
  return g.join('');
}
function render() {
  const g = [];
  g.push(`<defs><pattern id="gp" width="10" height="10" patternUnits="userSpaceOnUse"><circle cx="0.6" cy="0.6" r="0.7" fill="#c5cad3"/></pattern></defs>`);
  g.push(`<rect id="bg" width="${W}" height="${H}" fill="${S.opt.grid ? 'url(#gp)' : '#fff'}"/>`);
  g.push(body(false));
  if (mode === 'place' && placeKey) g.push(`<g class="ghost">${partSvg(Object.assign({key: placeKey, p: LK[placeKey].props}, ghost))}</g>`);
  if (mode === 'wire') {
    const sp = snapPoint(mouse);
    if (wireStart) route(wireStart, sp).forEach(s => g.push(`<line class="prev" x1="${s[0]}" y1="${s[1]}" x2="${s[2]}" y2="${s[3]}"/>`));
    g.push(`<circle cx="${sp.x}" cy="${sp.y}" r="${sp.c ? 5 : 3}" fill="none" stroke="${sp.c ? '#1a7f37' : '#1f6feb'}" stroke-width="1.5"/>`);
  }
  if (drag && drag.kind === 'band') {
    const x = Math.min(drag.x0, drag.x1), y = Math.min(drag.y0, drag.y1);
    g.push(`<rect class="band" x="${x}" y="${y}" width="${Math.abs(drag.x1 - drag.x0)}" height="${Math.abs(drag.y1 - drag.y0)}"/>`);
  }
  cv.innerHTML = g.join('');
  cv.setAttribute('width', W * zoom); cv.setAttribute('height', H * zoom); cv.setAttribute('viewBox', `0 0 ${W} ${H}`);
  cv.style.cursor = mode === 'wire' ? 'crosshair' : (mode === 'place' ? 'copy' : 'default');
  status();
}
function status() {
  const bn = {h: '先橫', v: '先直', d: '45° 斜線'}[bend];
  const hint = mode === 'wire' ? (wireStart ? `[${bn}] 點轉折點或終點 · 空白鍵切換 先橫 / 先直 / 45° · 雙擊 / Esc 結束` : `[${bn}] 點起點 (pin、線或空白處) · 空白鍵切換 先橫 / 先直 / 45°`)
    : mode === 'place' ? '點一下放置 · R 旋轉' + (ROT45.has(placeKey) ? ' · E 轉 45°' : '') + ' · F 鏡像 · Esc 結束'
    : sel.p.size || sel.w.size ? `已選 ${sel.p.size} 個元件 ${sel.w.size} 條線 · 拖曳移動 · R 旋轉 · Delete 刪除` : '點選或框選 · 拖曳名稱文字可移動位置';
  $('st-mode').textContent = mode === 'wire' ? '畫線' : mode === 'place' ? '放置 ' + (LK[placeKey] ? LK[placeKey].label : '') : '選取';
  $('st-hint').textContent = hint;
  const n = S.parts.filter(p => !'GPTN'.includes(lib(p).kind)).length;
  $('st-count').textContent = `${n} 個元件 · ${S.wires.length} 條線`;
  $('zv').textContent = Math.round(zoom * 100) + '%';
}

// ---------------------------------------------------------------- 畫線
const near = (v, a) => wireStart && Math.abs(v - wireStart[a]) < 6;    // 落在線 / 引線中間時對齊起點 (起點在 45 度 pin 上不出現小折線)
function snapPoint(m) {
  let best = null, bd = 10;
  S.parts.forEach(p => pinsOf(p).forEach(q => { const d = Math.hypot(q.x - m.x, q.y - m.y); if (d < bd) { bd = d; best = {x: q.x, y: q.y, c: true, h: q.h, dg: Math.abs(Math.abs(q.ox) - Math.abs(q.oy)) < 0.1}; } }));
  S.wires.forEach(w => [[w[0], w[1]], [w[2], w[3]]].forEach(([x, y]) => { const d = Math.hypot(x - m.x, y - m.y); if (d < bd) { bd = d; best = {x, y, c: true}; } }));
  if (best) return best;
  for (const p of S.parts) for (const q of pinsOf(p)) {      // 引線上 (水平 / 垂直的)
    if (q.ly === q.y && Math.abs(m.y - q.y) < 6) { let x = snap(m.x); if (near(x, 'x') && onLead(q, wireStart.x, q.y)) x = wireStart.x; if (onLead(q, x, q.y)) return {x, y: q.y, c: true}; }
    if (q.lx === q.x && Math.abs(m.x - q.x) < 6) { let y = snap(m.y); if (near(y, 'y') && onLead(q, q.x, wireStart.y)) y = wireStart.y; if (onLead(q, q.x, y)) return {x: q.x, y, c: true}; }
  }
  for (const w of S.wires) {
    if (isDiag(w)) {      // 斜線中間
      const sg = (w[3] - w[1]) / (w[2] - w[0]), x = snap((m.x + (m.y - w[1]) * sg + w[0] * sg * sg) / (1 + sg * sg)), y = w[1] + (x - w[0]) * sg;
      if (Math.hypot(x - m.x, y - m.y) < 8 && onSeg(w, x, y, true)) return {x, y, c: true};
      continue;
    }
    if (w[1] === w[3] && Math.abs(m.y - w[1]) < 6) { let x = snap(m.x); if (near(x, 'x') && onSeg(w, wireStart.x, w[1], true)) x = wireStart.x; if (onSeg(w, x, w[1], true)) return {x, y: w[1], c: true}; }
    if (w[0] === w[2] && Math.abs(m.x - w[0]) < 6) { let y = snap(m.y); if (near(y, 'y') && onSeg(w, w[0], wireStart.y, true)) y = wireStart.y; if (onSeg(w, w[0], y, true)) return {x: w[0], y, c: true}; }
  }
  let x = snap(m.x), y = snap(m.y);
  if (wireStart) {      // 起點不在格點上 (45 度的 pin): 對齊起點, 不要出現小折線
    if (Math.abs(x - wireStart.x) < 6) x = wireStart.x;
    if (Math.abs(y - wireStart.y) < 6) y = wireStart.y;
  }
  return {x, y, c: false};
}
function route(a, b) {
  if (a.x === b.x || a.y === b.y) return [[a.x, a.y, b.x, b.y]];
  if (bend === 'd') {      // 45 度: 先走斜線, 剩下的走直線
    const dx = b.x - a.x, dy = b.y - a.y, m = Math.min(Math.abs(dx), Math.abs(dy));
    const c = [a.x + Math.sign(dx) * m, a.y + Math.sign(dy) * m];
    return c[0] === b.x && c[1] === b.y ? [[a.x, a.y, b.x, b.y]] : [[a.x, a.y, c[0], c[1]], [c[0], c[1], b.x, b.y]];
  }
  const c = bend === 'h' ? [b.x, a.y] : [a.x, b.y];
  return [[a.x, a.y, c[0], c[1]], [c[0], c[1], b.x, b.y]];
}
function wireClick(m) {
  const p = snapPoint(m);
  if (!wireStart) { wireStart = p; if (!bendSet && p.h !== undefined) bend = p.dg ? 'd' : (p.h ? 'h' : 'v'); render(); return; }
  if (p.x === wireStart.x && p.y === wireStart.y) { wireStart = null; render(); return; }
  push();
  const segs = route(wireStart, p), last = segs[segs.length - 1];
  segs.forEach(s => { if (!(s[0] === s[2] && s[1] === s[3])) S.wires.push(s); });
  bendSet = false;
  if (p.c) wireStart = null;
  else { bend = last[1] === last[3] ? 'v' : 'h'; wireStart = {x: p.x, y: p.y}; }   // 下一段先轉 90 度
  cleanup(); clearSel(); commit();
}

// ---------------------------------------------------------------- 滑鼠
function mpos(e) { const r = cv.getBoundingClientRect(); return {x: (e.clientX - r.left) / zoom, y: (e.clientY - r.top) / zoom}; }
cv.addEventListener('mousedown', e => {
  if (e.button !== 0) return;
  const m = mpos(e); mouse = m;
  if (mode === 'place') {
    push(); S.parts.push(newPart(placeKey, snap(m.x), snap(m.y), ghost.rot, ghost.sx));
    if (insertInline(S.parts.length - 1)) cleanup();
    clearSel(); sel.p.add(S.parts.length - 1); commit(); return;
  }
  if (mode === 'wire') { wireClick(m); return; }
  const le = e.target.closest('[data-lab]');
  if (le && !e.shiftKey) {      // 拖名稱文字: 只移動文字位置
    const i = +le.dataset.lab, p = S.parts[i];
    clearSel(); sel.p.add(i);
    drag = {kind: 'lab', i, m0: m, o0: (p.lo || [0, 0]).slice(), before: JSON.stringify(S), moved: false};
    render(); showProps(); return;
  }
  const pe = e.target.closest('[data-p]'), we = e.target.closest('[data-w]');
  if (pe || we) {
    const isP = !!pe, i = +(isP ? pe.dataset.p : we.dataset.w), set = isP ? sel.p : sel.w;
    if (e.shiftKey) { set.has(i) ? set.delete(i) : set.add(i); render(); showProps(); return; }
    if (!set.has(i)) { clearSel(); (isP ? sel.p : sel.w).add(i); }
    const keys = new Set();
    sel.p.forEach(j => pinsOf(S.parts[j]).forEach(q => { keys.add(K(q.x, q.y)); leadEnds(q).forEach(k => keys.add(k)); }));
    sel.w.forEach(j => { const w = S.wires[j]; keys.add(K(w[0], w[1])); keys.add(K(w[2], w[3])); });
    let axis = null;
    if (!sel.p.size && sel.w.size === 1) { const w = S.wires[[...sel.w][0]]; axis = isDiag(w) ? null : (w[1] === w[3] ? 'y' : 'x'); }
    drag = {kind: 'move', m0: m, before: JSON.stringify(S), parts: [...sel.p].map(j => [j, S.parts[j].x, S.parts[j].y]),
            list: prepMove(keys, sel.p), axis, moved: false};
  } else {
    if (!e.shiftKey) clearSel();
    drag = {kind: 'band', x0: m.x, y0: m.y, x1: m.x, y1: m.y};
  }
  render(); showProps();
});
window.addEventListener('mousemove', e => {
  const m = mpos(e); mouse = m;
  if (mode === 'place') { ghost.x = snap(m.x); ghost.y = snap(m.y); render(); return; }
  if (mode === 'wire') { render(); return; }
  if (!drag) return;
  if (drag.kind === 'band') { drag.x1 = m.x; drag.y1 = m.y; render(); return; }
  if (drag.kind === 'lab') {
    const dx = Math.round(m.x - drag.m0.x), dy = Math.round(m.y - drag.m0.y);
    if (!dx && !dy && !drag.moved) return;
    drag.moved = true; S.parts[drag.i].lo = [drag.o0[0] + dx, drag.o0[1] + dy]; render(); return;
  }
  let dx = snap(m.x - drag.m0.x), dy = snap(m.y - drag.m0.y);
  if (drag.axis === 'y') dx = 0;
  if (drag.axis === 'x') dy = 0;
  if (!dx && !dy && !drag.moved) return;
  drag.moved = true;
  drag.parts.forEach(([j, x, y]) => { S.parts[j].x = x + dx; S.parts[j].y = y + dy; });
  S.wires = applyMove(drag.list, (x, y) => [x + dx, y + dy]);
  render();
});
window.addEventListener('mouseup', () => {
  if (!drag) return;
  const d = drag; drag = null;
  if (d.kind === 'band') {
    const x0 = Math.min(d.x0, d.x1), x1 = Math.max(d.x0, d.x1), y0 = Math.min(d.y0, d.y1), y1 = Math.max(d.y0, d.y1);
    if (x1 - x0 > 3 || y1 - y0 > 3) {
      S.parts.forEach((p, i) => { const b = pbox(p); if (b[0] >= x0 && b[2] <= x1 && b[1] >= y0 && b[3] <= y1) sel.p.add(i); });
      S.wires.forEach((w, i) => { if ([w[0], w[2]].every(x => x >= x0 && x <= x1) && [w[1], w[3]].every(y => y >= y0 && y <= y1)) sel.w.add(i); });
    }
    render(); showProps(); return;
  }
  if (d.kind === 'lab') { if (d.moved) { undo.push(d.before); redo = []; commit(); } return; }
  if (d.moved) { undo.push(d.before); redo = []; d.parts.forEach(([j]) => insertInline(j)); cleanup(); sel.w = new Set(); commit(); }
});
cv.addEventListener('dblclick', e => {
  if (mode === 'wire') { wireStart = null; bendSet = false; render(); return; }
  const pe = e.target.closest('[data-p]');
  if (pe) { clearSel(); sel.p.add(+pe.dataset.p); render(); showProps(); const f = document.querySelector('#props input'); if (f) { f.focus(); f.select(); } }
});
cv.addEventListener('contextmenu', e => { if (mode !== 'sel') { e.preventDefault(); if (mode === 'wire' && wireStart) { wireStart = null; render(); } else setMode('sel'); } });

// ---------------------------------------------------------------- 指令
function setMode(m, key) {
  mode = m; placeKey = key || null; wireStart = null; bendSet = false;
  if (m === 'place') { ghost.rot = 0; ghost.sx = 1; ghost.x = -999; }
  document.querySelectorAll('#pal button').forEach(b => b.classList.toggle('on', m === 'place' && b.dataset.key === key));
  $('m-sel').classList.toggle('on', m === 'sel'); $('m-wire').classList.toggle('on', m === 'wire');
  render();
}
function doRotate(step = 90) {
  if (mode === 'place') {
    if (step === 45 && !ROT45.has(placeKey)) { flash('只有兩腳元件 (R / C / L / D / 電源) 可轉 45°'); return; }
    ghost.rot = (ghost.rot + step) % 360; render(); return;
  }
  if (!sel.p.size) return;
  let ids = [...sel.p];
  if (step === 45) { ids = ids.filter(i => ROT45.has(S.parts[i].key)); if (!ids.length) { flash('只有兩腳元件 (R / C / L / D / 電源) 可轉 45°'); return; } }
  push(); transformParts(ids, p => { p.rot = (p.rot + step) % 360; delete p.lo; }); sel.w = new Set(); commit();
}
function doFlip() {
  if (mode === 'place') { ghost.sx = -ghost.sx; render(); return; }
  if (!sel.p.size) return;
  push(); transformParts([...sel.p], p => { p.sx = -p.sx; delete p.lo; }); sel.w = new Set(); commit();
}
function doDelete() {
  if (!sel.p.size && !sel.w.size) return;
  push();
  S.parts = S.parts.filter((_, i) => !sel.p.has(i));
  S.wires = S.wires.filter((_, i) => !sel.w.has(i));
  clearSel(); cleanup(); commit();
}
function copySel() {
  if (!sel.p.size && !sel.w.size) return false;
  clip = {parts: [...sel.p].map(i => clone(S.parts[i])), wires: [...sel.w].map(i => S.wires[i].slice())};
  return true;
}
function paste() {
  if (!clip) return;
  push(); clearSel();
  clip.parts.forEach(p => {
    const q = clone(p); q.x += 40; q.y += 40;
    const L = lib(q);
    if (L.prefix) q.p.name = nextName(L.prefix);
    S.parts.push(q); sel.p.add(S.parts.length - 1);
  });
  clip.wires.forEach(w => { S.wires.push([w[0] + 40, w[1] + 40, w[2] + 40, w[3] + 40]); });
  clip = {parts: clip.parts.map(p => Object.assign(clone(p), {x: p.x + 40, y: p.y + 40})), wires: clip.wires.map(w => [w[0] + 40, w[1] + 40, w[2] + 40, w[3] + 40])};
  cleanup(); commit();
}
function doUndo() { if (!undo.length) return; redo.push(JSON.stringify(S)); S = JSON.parse(undo.pop()); clearSel(); syncOpts(); commit(); }
function doRedo() { if (!redo.length) return; undo.push(JSON.stringify(S)); S = JSON.parse(redo.pop()); clearSel(); syncOpts(); commit(); }
function updBtns() {
  $('b-undo').disabled = !undo.length; $('b-redo').disabled = !redo.length;
  const any = sel.p.size || sel.w.size;
  $('b-del').disabled = !any; $('b-dup').disabled = !any;
  $('b-rot').disabled = !(sel.p.size || mode === 'place'); $('b-flip').disabled = $('b-rot').disabled; $('b-rot45').disabled = $('b-rot').disabled;
}
document.addEventListener('keydown', e => {
  const t = e.target.tagName;
  if (t === 'INPUT' || t === 'TEXTAREA' || t === 'SELECT') return;
  const mod = e.metaKey || e.ctrlKey, k = e.key.toLowerCase();
  if (mod && k === 'z') { e.preventDefault(); e.shiftKey ? doRedo() : doUndo(); return; }
  if (mod && k === 'y') { e.preventDefault(); doRedo(); return; }
  if (mod && k === 'c') { if (copySel()) { e.preventDefault(); flash('已複製'); } return; }
  if (mod && k === 'v') { e.preventDefault(); paste(); return; }
  if (mod && k === 'd') { e.preventDefault(); if (copySel()) paste(); return; }
  if (mod) return;
  if (k === 'escape') { if (mode === 'wire' && wireStart) { wireStart = null; render(); } else if (mode !== 'sel') setMode('sel'); else { clearSel(); render(); showProps(); } updBtns(); }
  else if (k === 'w') setMode('wire');
  else if (k === 'v') setMode('sel');
  else if (k === 'r') doRotate(e.shiftKey ? 45 : 90);
  else if (k === 'e') doRotate(45);
  else if (k === 'f') doFlip();
  else if (k === 's') doSize([...sel.p]);
  else if (k === 'delete' || k === 'backspace') { e.preventDefault(); doDelete(); }
  else if (k === ' ' && mode === 'wire') { e.preventDefault(); bend = {h: 'v', v: 'd', d: 'h'}[bend]; bendSet = true; render(); }
});

// ---------------------------------------------------------------- 屬性面板
const FIELDS = {
  M: [['name', '名稱'], ['model', 'model'], ['w', 'W'], ['l', 'L'], ['bulk', 'bulk (空白=自動)'], ['extra', '其他 (m=2 …)']],
  Q: [['name', '名稱'], ['model', 'model']], D: [['name', '名稱'], ['model', 'model']],
  R: [['name', '名稱'], ['value', '阻值']], C: [['name', '名稱'], ['value', '電容值']], L: [['name', '名稱'], ['value', '電感值']],
  V: [['name', '名稱'], ['value', '值 (DC / PULSE / SIN …)']], I: [['name', '名稱'], ['value', '值 (DC …)']],
  E: [['name', '名稱'], ['value', '增益']], Gm: [['name', '名稱'], ['value', '轉導 gm (A/V)']],
  F: [['name', '名稱'], ['vc', '控制電流的電壓源 (量它的電流)'], ['value', '電流增益']],
  H: [['name', '名稱'], ['vc', '控制電流的電壓源 (量它的電流)'], ['value', '轉阻 (V/A)']], X: [['name', '名稱'], ['tail', 'node 之後的內容 (subckt 名 / model / 參數)']],
  P: [['name', '電源名稱'], ['volt', '電壓 (頂層自動加電源)']], G: [['name', '名稱 (0 = 全域地)']],
  T: [['name', 'port 名稱'], ['dir', '方向']], N: [['name', 'net 名稱']],
};
function waveSum(v, kind) {      // 屬性欄: 目前波形的一句話摘要
  try {
    const r = Wave.compute(Wave.parse(v, kind) || Object.assign(Wave.fresh(kind, 'custom'), {raw: String(v || '')}), kind);
    if (r.err.length) return '⚠ 設定有問題';
    if (!r.ev) return '';
    return r.periodic ? `週期 ${Wave.pretty(r.per)}s · ${Wave.pretty(1 / r.per)}Hz` : (/^DC /.test(r.text) && !/[A-Z]{3}\(/.test(r.text) ? '直流' : '非週期');
  } catch (e) { return ''; }
}
function showProps() {
  const box = $('props');
  updBtns();
  [...sel.p].forEach(i => { if (!S.parts[i]) sel.p.delete(i); });
  [...sel.w].forEach(i => { if (!S.wires[i]) sel.w.delete(i); });
  if (sel.p.size !== 1) { box.innerHTML = `<div class="none">${sel.p.size ? '已選 ' + sel.p.size + ' 個元件' : '(點選一個元件)'}</div>`; return; }
  const i = [...sel.p][0], p = S.parts[i], L = lib(p);
  const sz = SIZE[p.key] ? `<div class="row"><span>大小</span><div class="grp"><button data-sz="0" class="${p.key.endsWith('_s') ? '' : 'on'}">標準</button><button data-sz="1" class="${p.key.endsWith('_s') ? 'on' : ''}">小</button></div><span style="width:auto;color:var(--mute)">S 鍵切換</span></div>` : '';
  box.innerHTML = `<div class="row"><span>種類</span><b>${esc(L.label)}</b></div>` + sz + FIELDS[L.kind].map(([k, lab]) => k === 'dir'
    ? `<div class="row"><span>${lab}</span><select data-k="dir">${[['in', '輸入'], ['out', '輸出'], ['inout', '雙向']].map(([v, t]) => `<option value="${v}"${p.p.dir === v ? ' selected' : ''}>${t}</option>`).join('')}</select></div>`
    : `<div class="row"><span>${lab}</span><input data-k="${k}" value="${esc(p.p[k] == null ? '' : p.p[k])}" spellcheck="false"></div>` +
      (k === 'value' && 'VI'.includes(L.kind) ? `<div class="wvrow"><span style="width:auto"></span><button id="b-wave" title="用圖形介面設定 PULSE / SIN / PWL / PAT … 波形">⏱ 波形編輯…</button><span class="wvsum">${waveSum(p.p.value, L.kind)}</span></div>` : '')).join('');
  box.querySelectorAll('[data-sz]').forEach(b => b.onclick = () => doSize([i], b.dataset.sz === '1'));
  const wb = $('b-wave');
  if (wb) wb.onclick = () => Wave.dialog({kind: L.kind, value: p.p.value, title: p.p.name || L.prefix, prefix: (p.p.name || L.prefix) + ' n+ n-',
    onApply: v => { push(); p.p.value = v; save(); render(); updateNetlist(); showProps(); flash('已套用波形到 ' + (p.p.name || L.prefix)); }});
  box.querySelectorAll('[data-k]').forEach(el => {
    el.addEventListener('focus', () => { el._u = false; });
    const upd = () => { if (!el._u) { push(); el._u = true; } p.p[el.dataset.k] = el.value; save(); render(); updateNetlist(); updBtns(); };
    el.addEventListener('input', upd); el.addEventListener('change', upd);
    el.addEventListener('keydown', e => { if (e.key === 'Enter' || e.key === 'Escape') el.blur(); });
  });
}

// ---------------------------------------------------------------- 檔案
function download(name, data, type) {
  const a = document.createElement('a');
  a.href = URL.createObjectURL(new Blob([data], {type}));
  a.download = name; document.body.appendChild(a); a.click();
  setTimeout(() => { URL.revokeObjectURL(a.href); a.remove(); }, 1000);
}
function exportSvg() {
  const [x0, y0, x1, y1] = bounds(), w = x1 - x0, h = y1 - y0;
  return `<svg xmlns="http://www.w3.org/2000/svg" width="${w}" height="${h}" viewBox="${x0} ${y0} ${w} ${h}" font-family="Helvetica, Arial, sans-serif"><style>${CSS}</style><rect x="${x0}" y="${y0}" width="${w}" height="${h}" fill="white"/>${body(true)}</svg>`;
}
const fname = ext => (san(S.opt.name) || 'mycell') + ext;
$('b-dl').onclick = () => { download(fname('.sp'), buildNetlist().text + '\n', 'text/plain'); flash('已下載 ' + fname('.sp')); };
$('b-copy').onclick = () => {
  const t = buildNetlist().text;
  const done = () => flash('已複製到剪貼簿');
  if (navigator.clipboard && window.isSecureContext) navigator.clipboard.writeText(t).then(done, fallback); else fallback();
  function fallback() { const a = document.createElement('textarea'); a.value = t; document.body.appendChild(a); a.select(); document.execCommand('copy'); a.remove(); done(); }
};
$('b-svg').onclick = () => download(fname('.svg'), exportSvg(), 'image/svg+xml');
$('b-save').onclick = () => download(fname('.json'), JSON.stringify(S, null, 1), 'application/json');
$('b-open').onclick = () => $('file').click();
$('file').onchange = e => {
  const f = e.target.files[0]; if (!f) return;
  f.text().then(t => {
    try { const o = JSON.parse(t); if (!o.parts || !o.wires) throw 0; push(); S = Object.assign(fresh(), o, {opt: Object.assign(fresh().opt, o.opt)}); clearSel(); syncOpts(); commit(); flash('已開啟 ' + f.name); }
    catch (err) { alert('不是這個畫圖頁存的 JSON 檔'); }
    e.target.value = '';
  });
};
$('b-clear').onclick = () => { if ((S.parts.length || S.wires.length) && confirm('清除畫布上全部元件和線? (可用「復原」救回)')) { push(); S.parts = []; S.wires = []; clearSel(); commit(); } };
$('m-sel').onclick = () => setMode('sel');
$('m-wire').onclick = () => setMode('wire');
$('b-rot').onclick = () => doRotate(90); $('b-rot45').onclick = () => doRotate(45); $('b-flip').onclick = doFlip; $('b-del').onclick = doDelete;
$('b-dup').onclick = () => { if (copySel()) paste(); };
$('b-undo').onclick = doUndo; $('b-redo').onclick = doRedo;
$('b-zi').onclick = () => { zoom = Math.min(3, zoom * 1.25); render(); };
$('b-zo').onclick = () => { zoom = Math.max(0.4, zoom / 1.25); render(); };
function syncOpts() {
  $('o-name').value = S.opt.name; $('o-mode').value = S.opt.mode; $('o-ports').value = S.opt.ports || ''; $('o-pp').checked = S.opt.pp; $('o-vs').checked = S.opt.vs;
  $('extra').value = S.opt.extra; $('o-grid').checked = S.opt.grid; $('o-wl').checked = S.opt.wl;
}
[['o-name', 'name', 'value'], ['o-mode', 'mode', 'value'], ['o-ports', 'ports', 'value'], ['o-pp', 'pp', 'checked'], ['o-vs', 'vs', 'checked'],
 ['extra', 'extra', 'value'], ['o-grid', 'grid', 'checked'], ['o-wl', 'wl', 'checked']].forEach(([id, k, prop]) => {
  const el = $(id), f = () => { S.opt[k] = el[prop]; save(); render(); updateNetlist(); };
  el.addEventListener('input', f); el.addEventListener('change', f);
});

// 元件面板
const palBtn = l => {
  const b = l.box, pad = 8, vb = [b[0] - pad, b[1] - pad, b[2] - b[0] + 2 * pad, b[3] - b[1] + 2 * pad];
  let extra = '';
  if (l.kind === 'P') extra = text('tpw', l.lab[0], l.lab[1], BOOK === 'razavi' ? 'start' : 'middle', pwrText('vdd'));
  if (l.kind === 'T') extra = text('tport', -8, 5, 'end', 'a');
  if (l.kind === 'N') extra = text('tnode', 3, -5, 'start', 'net');
  if (l.kind === 'P' || l.kind === 'T' || l.kind === 'N') { vb[0] -= 16; vb[2] += 34; vb[1] -= 6; vb[3] += 8; }
  return `<button data-key="${l.key}" title="${esc(l.label)}"><svg viewBox="${vb.join(' ')}">${l.svg}${extra}</svg>${esc(l.label)}</button>`;
};
const PALG = [['電晶體', ['nmos', 'pmos', 'npn', 'pnp']], ['被動元件', ['res', 'cap', 'res_s', 'cap_s', 'ind', 'dio']],
  ['電源 / 放大器', ['vdc', 'vsig', 'idc', 'vcvs', 'vccs', 'cccs', 'ccvs', 'opamp']], ['連接', ['vdd', 'gnd', 'port', 'label']]];
{ const used = new Set(PALG.flatMap(g => g[1])), rest = LIB.filter(l => !used.has(l.key)).map(l => l.key);
  $('pal').innerHTML = PALG.concat(rest.length ? [['其他', rest]] : []).map(([t, ks]) =>
    `<h4>${t}</h4><div class="gr">${ks.filter(k => LK[k]).map(k => palBtn(LK[k])).join('')}</div>`).join(''); }
document.querySelectorAll('#pal button').forEach(b => b.onclick = () => setMode(mode === 'place' && placeKey === b.dataset.key ? 'sel' : 'place', b.dataset.key));

let lastImport = '';
function takeImport(js) {     // 編輯頁按「→ 畫圖頁」時送來的電路 (postMessage / window.name / localStorage)
  let o = null;
  try {
    if (!js && window.name.startsWith('hspice2sch:')) { js = window.name.slice(11); window.name = ''; }
    const ls = localStorage.getItem(STORE + ':import');
    if (!js && ls) js = ls;
    if (ls && ls === js) localStorage.removeItem(STORE + ':import');
    o = JSON.parse(js || 'null');
  } catch (e) {}
  if (!o || !o.parts || (o.id && o.id === lastImport)) return false;
  lastImport = o.id || '';
  push(); S = Object.assign(fresh(), o, {opt: Object.assign(fresh().opt, o.opt)});
  cleanup(); clearSel(); syncOpts(); commit();
  const b = bounds(); $('wrap').scrollTo(Math.max(0, b[0] * zoom - 60), Math.max(0, b[1] * zoom - 60));
  flash('已匯入 ' + (o.from || S.opt.name));
  return true;
}
window.addEventListener('storage', e => { if (e.key === STORE + ':import' && e.newValue) takeImport(); });
window.addEventListener('focus', () => takeImport());
window.addEventListener('message', e => {
  if (!e.data || e.data.type !== 'hspice2sch-import') return;
  let id = ''; try { id = JSON.parse(e.data.data).id; } catch (err) {}
  takeImport(e.data.data);
  try { e.source.postMessage({type: 'hspice2sch-ack', id}, '*'); } catch (err) {}
});
syncOpts(); setMode('sel'); commit(); takeImport();
if (S.parts.length) { const b = bounds(); $('wrap').scrollTo(Math.max(0, b[0] - 60), Math.max(0, b[1] - 60)); }
// 測試用
window.__draw = {takeImport, get S() { return S; }, set S(v) { S = v; clearSel(); syncOpts(); commit(); }, buildNetlist, newPart, cleanup, commit, LK};
</script></body></html>
'''

if __name__ == '__main__':
    if len(sys.argv) > 1:          # 命令列: python3 hspice2sch.py input.sp ...
        main()
    elif NETLIST and not USE_GUI:  # Spyder 按 F5: 直接用上面的設定產生
        convert(NETLIST, edit=EDIT, output=OUTPUT, open_browser=OPEN_BROWSER)
    else:                          # 沒有參數: 開操作面板
        gui()
