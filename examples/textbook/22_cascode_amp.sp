* NMOS cascode amplifier with resistor load
.model nch nmos level=54
VDD vdd 0 1.8
VIN in 0 DC 0.7 AC 1
VB vb 0 1.2
RD vdd out 20k
M2 out vb x 0 nch w=10u l=0.5u
M1 x in 0 0 nch w=10u l=0.5u
.end
