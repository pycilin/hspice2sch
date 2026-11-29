* CMOS transmission gate
.model nch nmos level=54
.model pch pmos level=54
.subckt tgate a b en enb vdd vss
MN a en b vss nch w=1u l=0.18u
MP a enb b vdd pch w=2u l=0.18u
.ends tgate
.end
