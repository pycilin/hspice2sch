* CMOS inverter
.model nch nmos level=54
.model pch pmos level=54
.subckt inv in out vdd vss
MP out in vdd vdd pch w=2u l=0.18u
MN out in vss vss nch w=1u l=0.18u
.ends inv
.end
