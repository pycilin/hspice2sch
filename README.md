# hspice2sch

把 HSPICE netlist 轉成課本風格的電路圖 (SVG / HTML)，也可以反過來在網頁上畫電路、產生 HSPICE netlist。

Convert HSPICE netlists into textbook-style schematics (SVG / HTML), or draw a circuit in the browser and get an HSPICE netlist back.

- 單一檔案 `hspice2sch.py`，只用 Python 標準函式庫 (Python 3.7+，已在 3.9 與 Spyder 6 / Python 3.12 測試)，不需要安裝任何套件。
- 兩種課本風格：Sedra/Smith (`--book smith`，預設) 與 Razavi (`--book razavi`)。
- 產生的 HTML 都是自含式，不需要網路 / CDN。

📖 **說明頁**：[`index.html`](index.html)（開啟 GitHub Pages 後在 https://pycilin.github.io/hspice2sch/ ，可直接試用畫圖頁與範例集）

## 用法

```bash
python3 hspice2sch.py input.sp                  # 輸出 input.html (top + 所有 subckt)
python3 hspice2sch.py input.sp -o inv.svg --cell inv   # 只輸出某個 subckt 成 SVG
python3 hspice2sch.py input.sp --style label    # 不畫連線, 每個 pin 標 net 名稱 (大電路適用)
python3 hspice2sch.py input.sp --edit           # 可用滑鼠拖曳排版的編輯頁
python3 hspice2sch.py input.sp --book razavi    # Razavi 風格
python3 hspice2sch.py --draw                    # 畫圖頁: 放元件、拉線 -> 產生 HSPICE netlist
python3 hspice2sch.py input.sp --draw           # 把現有電路搬進畫圖頁修改
python3 hspice2sch.py                           # 不加參數 -> 開 tkinter 操作面板
```

在 Spyder：打開 `hspice2sch.py` 按 F5 會開操作面板；或在 console 輸入

```python
from hspice2sch import convert, draw
convert('C:/work/nand2.sp')             # 產生電路圖並用瀏覽器打開
convert('C:/work/nand2.sp', edit=True)  # 產生拖曳編輯頁
draw()                                  # 畫電路 -> netlist
```

支援元件：R C L D V I M Q J E G F H X (subckt instance)
支援語法：title 行、`*` 註解、`$` 行內註解、`+` 續行、`.subckt/.ends`、`.model`、`.include/.inc`、`.global`、`.end`

## 畫圖頁 (hspice_draw.html)

- 從左邊元件庫放 MOS / BJT / R / C / L / 電源 / 運算放大器，拖曳、旋轉 (R、E=45°)、鏡像，拉線 (空白鍵切換 先橫 / 先直 / 45° 斜線)。
- 三條以上分支相交才畫黑點；元件放在線上會自動剪開變成串聯。
- 右側即時產生 HSPICE netlist (.subckt 或 top-level)，可複製或下載。

## 範例

- `examples/textbook/`：30 個課本電路 (`.sp`)，`build_gallery.py` 會產生 `gallery.html` / `gallery_razavi.html` 與各自的編輯頁。
- `examples/`：opamp、RLC、6T SRAM 等範例與輸出。
