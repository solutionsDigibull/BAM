# Guest overcommit WITHOUT compressed swap (baseline for zram.sh): grow to 1.3 x guest RAM in 64 MiB steps (a single huge allocation is refused up
# front by the kernel's overcommit heuristic, which would not show the kill), patterned (very compressible) data.
phase overcommit python3 -c "
import time
want=int(1.3*$(awk '/MemTotal/{print $2}' /proc/meminfo))*1024
keep=[]
n=0
while n<want:
    c=bytearray(64<<20)
    for i in range(0,len(c),4096): c[i]=(i//4096)%7
    keep.append(c); n+=len(c)
time.sleep(10)
print('survived')
"
