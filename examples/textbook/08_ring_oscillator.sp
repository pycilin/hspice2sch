* 3-stage ring oscillator
.model nch nmos level=54
.model pch pmos level=54
.subckt inv in out vdd vss
MP out in vdd vdd pch w=2u l=0.18u
MN out in vss vss nch w=1u l=0.18u
.ends inv
VDD vdd 0 1.8
X1 n1 n2 vdd 0 inv
X2 n2 n3 vdd 0 inv
X3 n3 n1 vdd 0 inv
.ic v(n1)=0
.tran 10p 5n
.end
