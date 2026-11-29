* CMOS 2-input NAND
.model nch nmos level=54
.model pch pmos level=54
.subckt nand2 a b y vdd vss
MPA y a vdd vdd pch w=2u l=0.18u
MPB y b vdd vdd pch w=2u l=0.18u
MNA y a n1 vss nch w=2u l=0.18u
MNB n1 b vss vss nch w=2u l=0.18u
.ends nand2
.end
