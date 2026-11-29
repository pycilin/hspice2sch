#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""把這個資料夾裡所有 .sp 範例轉成 gallery.html (Sedra/Smith 風格) 和 gallery_razavi.html (Razavi 風格)

用法: python3 build_gallery.py
"""
import glob
import html
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.abspath(os.path.join(HERE, '..', '..')))
import hspice2sch as h  # noqa: E402

CSS = """
body{font-family:-apple-system,Segoe UI,sans-serif;background:#f6f7f9;margin:24px;color:#222}
h1{font-size:22px;margin:0 0 4px}.sub{color:#666;font-size:13px;margin-bottom:18px}
nav{display:flex;flex-wrap:wrap;gap:6px;margin-bottom:20px}
nav a{font-size:12px;background:#fff;border:1px solid #ccd;border-radius:14px;padding:3px 10px;
      color:#245;text-decoration:none}
nav a:hover{background:#eef3ff}
section{background:#fff;border:1px solid #ddd;border-radius:8px;padding:14px 18px;margin-bottom:22px}
h2{font-size:16px;margin:0 0 10px}.ed{font-size:12px;font-weight:normal;margin-left:10px;color:#1f6feb}.file{color:#888;font-weight:normal;font-size:12px}
.row{display:flex;gap:18px;align-items:flex-start;flex-wrap:wrap}
pre{background:#f4f5f7;border:1px solid #e3e3e3;border-radius:6px;padding:10px;font-size:12px;
    margin:0;min-width:300px;max-width:420px;overflow:auto}
.sch{flex:1;min-width:320px;overflow:auto}.sch svg{max-width:100%;height:auto;display:block;margin-bottom:8px}
"""


def title_of(path):
    with open(path, errors='replace') as f:
        first = f.readline().strip()
    return first.lstrip('*').strip() or os.path.basename(path)


def build(book):
    h.BOOK = book
    sfx = '' if book == 'smith' else '_' + book
    edir = 'edit' + sfx
    files = sorted(glob.glob(os.path.join(HERE, '*.sp')))
    nav, secs = [], []
    for f in files:
        base = os.path.splitext(os.path.basename(f))[0]
        top, subckts, _, _ = h.parse_netlist(f)
        circuits = list(subckts.values()) + ([top] if top.devices else [])
        circuits = [c for c in circuits if c.devices]
        svgs = ''.join(h.render_circuit(c) for c in circuits)
        with open(f, errors='replace') as fh:
            src = fh.read()
        t = title_of(f)
        os.makedirs(os.path.join(HERE, edir), exist_ok=True)
        h.write_editor(circuits, os.path.join(HERE, edir, base + '.html'), base + '.sp')
        nav.append('<a href="#%s">%s</a>' % (base, html.escape(t)))
        secs.append('<section id="%s"><h2>%s <span class="file">%s.sp</span>'
                    ' <a class="ed" href="%s/%s.html" target="_blank">✎ 拖曳編輯排版</a></h2>'
                    '<div class="row"><pre>%s</pre><div class="sch">%s</div></div></section>'
                    % (base, html.escape(t), base, edir, base, html.escape(src), svgs))
        if book == 'smith':
            print('  %-28s %s' % (base, ', '.join('%s:%d' % (c.name, len(c.devices)) for c in circuits)))
    out = os.path.join(HERE, 'gallery%s.html' % sfx)
    other = ('<a href="gallery_razavi.html">→ 改看 Razavi 風格</a>' if book == 'smith'
             else '<a href="gallery.html">→ 改看 Sedra/Smith 風格</a>')
    with open(out, 'w', encoding='utf-8') as fo:
        fo.write('<!DOCTYPE html><html><head><meta charset="utf-8"><title>Textbook circuits</title>'
                 '<style>%s</style></head><body><h1>Textbook circuit examples</h1>'
                 '<div class="sub">%d 個範例, 由 hspice2sch.py 自動產生 (%s 風格) &nbsp; %s</div><nav>%s</nav>%s</body></html>'
                 % (CSS, len(files), 'Sedra/Smith' if book == 'smith' else 'Razavi', other,
                    ''.join(nav), ''.join(secs)))
    print('已輸出: %s (編輯頁在 %s/)' % (out, edir))


def main():
    for book in ('smith', 'razavi'):
        build(book)
    h.BOOK = 'smith'


if __name__ == '__main__':
    main()
