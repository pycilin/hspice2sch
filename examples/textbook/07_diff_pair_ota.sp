* 5-transistor OTA (diff pair + current mirror load)
.model nch nmos level=54
.model pch pmos level=54
.subckt ota5t inp inn out vb vdd vss
M1 x inn tail vss nch w=4u l=0.5u
M2 out inp tail vss nch w=4u l=0.5u
M3 x x vdd vdd pch w=8u l=0.5u
M4 out x vdd vdd pch w=8u l=0.5u
M5 tail vb vss vss nch w=4u l=1u
.ends ota5t
.end
