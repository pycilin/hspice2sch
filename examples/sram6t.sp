* 6T SRAM cell
.model nch nmos level=54
.model pch pmos level=54

.subckt sram6t bl blb wl vdd vss
* cross-coupled inverters (pull-up / pull-down)
MPU1 q  qb vdd vdd pch w=0.1u l=0.05u
MPD1 q  qb vss vss nch w=0.2u l=0.05u
MPU2 qb q  vdd vdd pch w=0.1u l=0.05u
MPD2 qb q  vss vss nch w=0.2u l=0.05u
* access transistors
MPG1 bl  wl q  vss nch w=0.15u l=0.05u
MPG2 blb wl qb vss nch w=0.15u l=0.05u
.ends sram6t

VDD vdd 0 1.0
VWL wl 0 PULSE(0 1.0 1n 50p 50p 2n 5n)
CBL bl 0 10f
CBLB blb 0 10f
X1 bl blb wl vdd 0 sram6t
.ic v(bl)=1.0 v(blb)=1.0
.tran 1p 10n
.end
