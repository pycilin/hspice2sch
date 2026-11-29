* NMOS source follower with current-source load
.model nch nmos level=54
VDD vdd 0 1.8
VIN in 0 DC 1.2 AC 1
M1 vdd in out 0 nch w=10u l=0.5u
IB out 0 50u
.end
