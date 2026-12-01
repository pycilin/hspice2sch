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
*{box-sizing:border-box}
body{font:13px/1.5 -apple-system,"Segoe UI","PingFang TC","Microsoft JhengHei",sans-serif;background:#eef0f4;margin:0;color:#1d2433}
main{max-width:1240px;margin:0 auto;padding:18px}
nav{display:flex;flex-wrap:wrap;gap:6px;margin:4px 0 18px}
nav a{font-size:12px;background:#fff;border:1px solid #dde1e8;border-radius:14px;padding:3px 11px;color:#34405a;text-decoration:none}
nav a:hover{border-color:#2563eb;color:#2563eb}
section{background:#fff;border:1px solid #dde1e8;border-radius:10px;padding:14px 18px;margin-bottom:18px;box-shadow:0 1px 3px rgba(16,24,40,.05)}
h2{font-size:15px;margin:0 0 10px;display:flex;align-items:center;gap:10px;flex-wrap:wrap}
.ed{font-size:12px;font-weight:600;color:#fff;background:#2563eb;border-radius:6px;padding:3px 10px;text-decoration:none}
.ed:hover{filter:brightness(1.08)}
.file{color:#8a93a3;font-weight:normal;font-size:12px;font-family:ui-monospace,Menlo,Consolas,monospace}
.row{display:flex;gap:18px;align-items:flex-start;flex-wrap:wrap}
pre{background:#1f2633;color:#e6e9ef;border-radius:8px;padding:10px 12px;font:12px/1.55 ui-monospace,Menlo,Consolas,monospace;margin:0;min-width:300px;max-width:420px;overflow:auto}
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
        secs.append('<section id="%s"><h2><span>%s</span> <span class="file">%s.sp</span>'
                    ' <a class="ed" href="%s/%s.html" target="_blank">✎ 拖曳編輯排版</a></h2>'
                    '<div class="row"><pre>%s</pre><div class="sch">%s</div></div></section>'
                    % (base, html.escape(t), base, edir, base, html.escape(src), svgs))
        if book == 'smith':
            print('  %-28s %s' % (base, ', '.join('%s:%d' % (c.name, len(c.devices)) for c in circuits)))
    out = os.path.join(HERE, 'gallery%s.html' % sfx)
    other = ('<a href="gallery_razavi.html">→ 改看 Razavi 風格</a>' if book == 'smith'
             else '<a href="gallery.html">→ 改看 Sedra/Smith 風格</a>')
    style = 'Sedra/Smith 風格' if book == 'smith' else 'Razavi 風格'
    with open(out, 'w', encoding='utf-8') as fo:
        fo.write(h.ui_assets(
            '<!DOCTYPE html><html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
            '<title>課本電路範例</title><style>__UI_CSS__%s</style></head><body>'
            '<div class="hs-top"><span class="logo"><b>hspice2sch</b> <i>· 課本電路範例</i></span>'
            '<span class="sub">%d <span>個範例, 由 hspice2sch.py 自動產生</span> · <span>%s</span></span><span class="sp"></span>%s__LANG_TG__</div>'
            '<main><nav>%s</nav>%s</main><script>__I18N_JS__</script></body></html>'
            % (CSS, len(files), style, other, ''.join(nav), ''.join(secs))))
    print('已輸出: %s (編輯頁在 %s/)' % (out, edir))


def main():
    for book in ('smith', 'razavi'):
        build(book)
    h.BOOK = 'smith'


if __name__ == '__main__':
    main()
