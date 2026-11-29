* two-stage opamp + inverter test
.model nch nmos level=54
.model pch pmos level=54

.subckt inv in out vdd vss
Mp out in vdd vdd pch w=2u l=0.18u
Mn out in vss vss nch w=1u l=0.18u
.ends inv

.subckt opamp inp inn out vdd vss vb
M1 n1 inn tail vss nch w=4u l=0.5u
M2 n2 inp tail vss nch w=4u l=0.5u
M3 n1 n1 vdd vdd pch w=8u l=0.5u
M4 n2 n1 vdd vdd pch w=8u l=0.5u
M5 tail vb vss vss nch w=2u l=1u
M6 out n2 vdd vdd pch w=20u l=0.5u
M7 out vb vss vss nch w=10u l=1u
Cc n2 out 1p
Rz out
+ nz 2k
.ends opamp

VDD vdd 0 1.8
VB vb 0 0.6
VIN in 0 PULSE(0 1.8 0 1n 1n 5n 10n)
X1 in mid vdd 0 inv
X2 mid out vdd 0 inv
X3 in out amp vdd 0 vb opamp   $ unity buffer
CL amp 0 100f
R1 out 0 10k
.tran 1n 100n
.end
