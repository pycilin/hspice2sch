* CMOS OAI21 gate  y = not((a+b)*c)
.model nch nmos level=54
.model pch pmos level=54
.subckt oai21 a b c y vdd vss
MPA n1 a vdd vdd pch w=4u l=0.18u
MPB y b n1 vdd pch w=4u l=0.18u
MPC y c vdd vdd pch w=2u l=0.18u
MNA y a n2 vss nch w=2u l=0.18u
MNB y b n2 vss nch w=2u l=0.18u
MNC n2 c vss vss nch w=2u l=0.18u
.ends oai21
.end
