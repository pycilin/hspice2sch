* CMOS 3-input NAND
.model nch nmos level=54
.model pch pmos level=54
.subckt nand3 a b c y vdd vss
MPA y a vdd vdd pch w=2u l=0.18u
MPB y b vdd vdd pch w=2u l=0.18u
MPC y c vdd vdd pch w=2u l=0.18u
MNA y a n1 vss nch w=3u l=0.18u
MNB n1 b n2 vss nch w=3u l=0.18u
MNC n2 c vss vss nch w=3u l=0.18u
.ends nand3
.end
