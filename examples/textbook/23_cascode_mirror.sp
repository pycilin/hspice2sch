* NMOS cascode current mirror
.model nch nmos level=54
VDD vdd 0 1.8
IREF vdd a 20u
M3 a a b 0 nch w=4u l=1u
M1 b b 0 0 nch w=4u l=1u
M4 out a c 0 nch w=4u l=1u
M2 c b 0 0 nch w=4u l=1u
RL vdd out 20k
.end
