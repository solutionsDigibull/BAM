# Balloon / free-page-reporting probe: grow anonymous memory by 3 GiB, hold, free it, then idle 90 s so the host-side footprint can be compared.
# The host-side numbers come from the slice samples (memory.current) in samples.csv; the guest sees MemFree in the @@S lines.
emit "MARK before_alloc"
phase spike python3 -c "
import time
b=bytearray(3*1024**3)
for i in range(0,len(b),4096): b[i]=1
time.sleep(20)
del b
"
emit "MARK after_free"
sleep 90
emit "MARK end_idle"
