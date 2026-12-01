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

All pictures below come straight out of `hspice2sch.py` (no hand editing). The netlists are in [`examples/textbook/`](examples/textbook) and [`examples/`](examples).

### Netlist → schematic

```spice
* 5-transistor OTA (diff pair + current mirror load)
.model nch nmos level=54
.model pch pmos level=54
.subckt ota5t inp inn out vb vdd vss
M1 x inn tail vss nch w=4u l=0.5u
M2 out inp tail vss nch w=4u l=0.5u
M3 x x vdd vdd pch w=8u l=0.5u
M4 out x vdd vdd pch w=8u l=0.5u
M5 tail vb vss vss nch w=4u l=1u
.ends ota5t
.end
```

```bash
python3 hspice2sch.py examples/textbook/07_diff_pair_ota.sp -o ota5t.svg --cell ota5t
```

<p align="center"><img src="docs/img/ota5t.svg" width="420" alt="5-transistor OTA"></p>

### Digital gates and memory

Pull-up network on top, pull-down below, and the logic function printed beside the gate. The 6T SRAM cell is recognised and drawn in its standard layout (bit lines on the sides, word line across the top).

<table>
<tr>
<td align="center"><img src="docs/img/inverter.svg" width="250"><br><sub>CMOS inverter · <code>01_cmos_inverter.sp</code></sub></td>
<td align="center"><img src="docs/img/nand2.svg" width="300"><br><sub>2-input NAND · <code>02_nand2.sp</code></sub></td>
</tr>
<tr>
<td align="center" colspan="2"><img src="docs/img/sram6t.svg" width="520"><br><sub>6T SRAM cell · <code>examples/sram6t.sp</code></sub></td>
</tr>
<tr>
<td align="center" colspan="2"><img src="docs/img/ring.svg" width="520"><br><sub>3-stage ring oscillator built from <code>X</code> subckt instances · <code>08_ring_oscillator.sp</code></sub></td>
</tr>
</table>

### Analog building blocks

<table>
<tr>
<td align="center"><img src="docs/img/mirror.svg" width="330"><br><sub>NMOS current mirror · <code>05_current_mirror.sp</code></sub></td>
<td align="center"><img src="docs/img/cascode.svg" width="230"><br><sub>Cascode amplifier · <code>22_cascode_amp.sp</code></sub></td>
</tr>
<tr>
<td align="center"><img src="docs/img/bjt_ce.svg" width="380"><br><sub>BJT common-emitter amp with divider bias · <code>11_bjt_ce_amp.sp</code></sub></td>
<td align="center"><img src="docs/img/opamp_inv.svg" width="280"><br><sub>Inverting amplifier, op-amp as an <code>E</code> source · <code>12_opamp_inverting.sp</code></sub></td>
</tr>
<tr>
<td align="center" colspan="2"><img src="docs/img/rlc.svg" width="230"><br><sub>Series RLC · <code>10_rlc_series.sp</code></sub></td>
</tr>
</table>

### Two textbook styles

The same two-stage Miller op-amp (`14_two_stage_opamp.sp`) in both styles:

<table>
<tr>
<td align="center"><img src="docs/img/opamp2.svg" width="400"><br><sub>Sedra/Smith (default)</sub></td>
<td align="center"><img src="docs/img/opamp2_razavi.svg" width="400"><br><sub><code>--book razavi</code></sub></td>
</tr>
</table>

### Drawing page: schematic → netlist

`python3 hspice2sch.py examples/textbook/07_diff_pair_ota.sp --draw` loads the OTA into the drawing page. Move parts, add or rewire, and the HSPICE netlist on the right follows. You can also start from an empty page with `--draw`.

<p align="center"><img src="docs/img/draw_page.jpg" width="800" alt="Drawing page"></p>

### Waveform generator

`python3 hspice2sch.py --wave` opens the generator. Pick a waveform, fill in the fields or drag the preview, and copy the source line. For example, a 500 MHz clock with 50 ps edges:

```spice
Vclk clk 0 PULSE(0 1.8 0 50p 50p 0.95n 2n)
```

<p align="center"><img src="docs/img/wave_page.jpg" width="800" alt="Waveform generator"></p>

### More

- `examples/textbook/`: 30 textbook circuits (`.sp`): logic gates, latches, mirrors, amplifiers, op-amps, filters and rectifiers. `build_gallery.py` builds `gallery.html` / `gallery_razavi.html` with all of them, plus their editor pages.
- `examples/`: op-amp, RLC, 6T SRAM and other examples with their generated `.html` output.
