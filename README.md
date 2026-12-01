# hspice2sch

Convert HSPICE netlists into textbook-style schematics (SVG / HTML), or draw a circuit in the browser and get an HSPICE netlist back.

- One file, `hspice2sch.py`, using only the Python standard library (Python 3.7+; tested on 3.9 and on Spyder 6 / Python 3.12). Nothing to install.
- Two textbook styles: Sedra/Smith (`--book smith`, default) and Razavi (`--book razavi`).
- All generated HTML is self-contained: no network or CDN needed.
- Bilingual UI: every page has a 中 / EN switch (top right) and the control panel has 中文 / English; set the default with `LANG = 'en'` or `--lang en`.

📖 **Help page**: [`index.html`](index.html) ([中文版](index_zh.html)). With GitHub Pages turned on it is at https://pycilin.github.io/hspice2sch/, where the drawing page and galleries also run live.

## Usage

```bash
python3 hspice2sch.py input.sp                  # writes input.html (top level + every subckt)
python3 hspice2sch.py input.sp -o inv.svg --cell inv   # one subckt as SVG
python3 hspice2sch.py input.sp --style label    # no wires, label each pin with its net (large circuits)
python3 hspice2sch.py input.sp --edit           # drag-and-drop layout editor
python3 hspice2sch.py input.sp --book razavi    # Razavi style
python3 hspice2sch.py --draw                    # drawing page: place parts, draw wires -> HSPICE netlist
python3 hspice2sch.py input.sp --draw           # load an existing circuit into the drawing page
python3 hspice2sch.py --wave                    # waveform generator -> HSPICE source lines
python3 hspice2sch.py                           # no arguments -> tkinter control panel
```

In Spyder, open `hspice2sch.py` and press F5 to get the control panel, or use the console:

```python
from hspice2sch import convert, draw
convert('C:/work/nand2.sp')             # make the schematic and open it in a browser
convert('C:/work/nand2.sp', edit=True)  # make the layout editor page
draw()                                  # schematic -> netlist
wave()                                  # waveform generator
```

Devices: R C L D V I M Q J E G F H X (subckt instance)
Syntax: title line, `*` comments, `$` inline comments, `+` continuation, `.subckt/.ends`, `.model`, `.include/.inc`, `.global`, `.end`

## Drawing page (hspice_draw.html)

- Place MOSFETs, BJTs, R/C/L, sources, dependent sources (E G F H) and op-amps from the library on the left; drag, rotate (R; E = 45°), mirror, and draw wires (Space cycles horizontal-first / vertical-first / 45° diagonal).
- Junction dots only where 3 or more branches meet; a part dropped on a wire cuts it and sits in series.
- The HSPICE netlist (.subckt or top level) on the right updates live and can be copied or downloaded.
- The page's own labels are in Traditional Chinese; see the help page for an English key list.

## Waveform generator (hspice_wave.html)

- Periodic: square/clock (frequency + duty → PULSE), sine, triangle, sawtooth, arbitrary periodic PWL, repeating bit pattern (PAT), FM (SFFM), AM.
- Non-periodic: DC, single pulse, step, ramp, exponential (EXP), damped sine, arbitrary PWL, one-shot bit sequence; or raw PULSE / custom text.
- Live preview with pulse dimensions, draggable PWL points, unit checks (M = milli warning), DC/AC options, suggested `.tran`, `+` line wrapping, and import of existing V/I lines.
- Also available as a dialog from any V/I source on the drawing page.

## Examples

- `examples/textbook/`: 30 textbook circuits (`.sp`). `build_gallery.py` builds `gallery.html` / `gallery_razavi.html` and their editor pages.
- `examples/`: op-amp, RLC, 6T SRAM and other examples with their output.
