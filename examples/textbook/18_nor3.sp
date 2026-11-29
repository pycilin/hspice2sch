* CMOS 3-input NOR
.model nch nmos level=54
.model pch pmos level=54
.subckt nor3 a b c y vdd vss
MPA n1 a vdd vdd pch w=6u l=0.18u
MPB n2 b n1 vdd pch w=6u l=0.18u
MPC y c n2 vdd pch w=6u l=0.18u
MNA y a vss vss nch w=1u l=0.18u
MNB y b vss vss nch w=1u l=0.18u
MNC y c vss vss nch w=1u l=0.18u
.ends nor3
.end
