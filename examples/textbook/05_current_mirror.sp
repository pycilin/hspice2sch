* NMOS current mirror
.model nch nmos level=54
VDD vdd 0 1.8
IREF vdd ref 20u
M1 ref ref 0 0 nch w=4u l=1u
M2 out ref 0 0 nch w=8u l=1u
RL vdd out 20k
.end
