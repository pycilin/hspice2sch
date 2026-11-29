* SR latch from cross-coupled NAND2 gates
.model nch nmos level=54
.model pch pmos level=54
.subckt nand2 a b y vdd vss
MPA y a vdd vdd pch w=2u l=0.18u
MPB y b vdd vdd pch w=2u l=0.18u
MNA y a n1 vss nch w=2u l=0.18u
MNB n1 b vss vss nch w=2u l=0.18u
.ends nand2
.subckt srlatch sb rb q qb vdd vss
X1 sb qb q vdd vss nand2
X2 rb q qb vdd vss nand2
.ends srlatch
.end
