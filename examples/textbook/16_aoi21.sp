* CMOS AOI21 gate  y = not(a*b + c)
.model nch nmos level=54
.model pch pmos level=54
.subckt aoi21 a b c y vdd vss
MPA n1 a vdd vdd pch w=4u l=0.18u
MPB n1 b vdd vdd pch w=4u l=0.18u
MPC y c n1 vdd pch w=4u l=0.18u
MNA y a n2 vss nch w=2u l=0.18u
MNB n2 b vss vss nch w=2u l=0.18u
MNC y c vss vss nch w=1u l=0.18u
.ends aoi21
.end
