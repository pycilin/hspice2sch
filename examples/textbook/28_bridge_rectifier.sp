* Full-wave bridge rectifier
.model dmod d
VIN a b SIN(0 10 60)
RS b 0 1meg
D1 a p dmod
D2 b p dmod
D3 0 a dmod
D4 0 b dmod
CF p 0 100u
RL p 0 1k
.tran 0.1m 50m
.end
