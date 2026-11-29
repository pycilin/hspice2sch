* Two-stage Miller-compensated op-amp
.model nch nmos level=54
.model pch pmos level=54
.subckt opamp2 inp inn out vb vdd vss
M1 x inn tail vss nch w=4u l=0.5u
M2 y inp tail vss nch w=4u l=0.5u
M3 x x vdd vdd pch w=8u l=0.5u
M4 y x vdd vdd pch w=8u l=0.5u
M5 tail vb vss vss nch w=2u l=1u
M6 out y vdd vdd pch w=40u l=0.5u
M7 out vb vss vss nch w=10u l=1u
CC y out 1p
.ends opamp2
.end
