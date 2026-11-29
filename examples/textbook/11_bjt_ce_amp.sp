* BJT common-emitter amplifier with voltage-divider bias
.model qn npn
VCC vcc 0 12
VIN vs 0 SIN(0 10m 1k)
CIN vs b 10u
R1 vcc b 47k
R2 b 0 10k
RC vcc c 4.7k
RE e 0 1k
CE e 0 100u
Q1 c b e qn
COUT c out 10u
RL out 0 10k
.tran 10u 5m
.end
