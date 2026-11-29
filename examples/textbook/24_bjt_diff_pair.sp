* BJT differential pair with resistor loads
.model qn npn
VCC vcc 0 5
VEE vee 0 -5
VIP inp 0 DC 0 AC 0.5
VIN inn 0 DC 0 AC -0.5
RC1 vcc outn 5k
RC2 vcc outp 5k
Q1 outn inp e qn
Q2 outp inn e qn
IEE e vee 1m
.end
