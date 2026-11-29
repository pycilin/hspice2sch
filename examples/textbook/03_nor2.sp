* CMOS 2-input NOR
.model nch nmos level=54
.model pch pmos level=54
.subckt nor2 a b y vdd vss
MPA n1 a vdd vdd pch w=4u l=0.18u
MPB y b n1 vdd pch w=4u l=0.18u
MNA y a vss vss nch w=1u l=0.18u
MNB y b vss vss nch w=1u l=0.18u
.ends nor2
.end
