RLC filter with diode
V1 in 0 AC 1 SIN(0 1 1k)
R1 in n1 1k
L1 n1 n2 10m
C1 n2 0 1u
D1 n2 out dmod
R2 out 0 10k
E1 buf 0 out 0 2
Q1 c1 buf e1 npn1
RC vcc c1 1k
RE e1 0 100
.model npn1 npn
.model dmod d
.end
