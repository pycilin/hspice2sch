* Half-wave rectifier with filter capacitor
.model dmod d
VIN in 0 SIN(0 10 60)
D1 in out dmod
CF out 0 100u
RL out 0 1k
.tran 0.1m 50m
.end
