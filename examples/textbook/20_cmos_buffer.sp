* Two-stage CMOS buffer (inverter chain)
.model nch nmos level=54
.model pch pmos level=54
.subckt inv in out vdd vss
MP out in vdd vdd pch w=2u l=0.18u
MN out in vss vss nch w=1u l=0.18u
.ends inv
.subckt buf in out vdd vss
X1 in mid vdd vss inv
X2 mid out vdd vss inv
.ends buf
.end
