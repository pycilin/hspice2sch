* Common-source amplifier with resistor load
.model nch nmos level=54
VDD vdd 0 1.8
VIN in 0 DC 0.7 AC 1
RD vdd out 10k
M1 out in 0 0 nch w=10u l=0.5u
CL out 0 1p
.end
