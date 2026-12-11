# Same with zram but INCOMPRESSIBLE data (worst case: compressed swap cannot help).
sudo modprobe zram; sudo sh -c 'echo zstd > /sys/block/zram0/comp_algorithm 2>/dev/null; echo 1G > /sys/block/zram0/disksize; mkswap /dev/zram0 >/dev/null; swapon -p 100 /dev/zram0'
phase overcommit python3 -c "
import os,time
n=int(1.3*$(awk '/MemTotal/{print $2}' /proc/meminfo))*1024
b=bytearray(n)
for i in range(0,n,1<<20): b[i:i+(1<<20)]=os.urandom(1<<20)
time.sleep(10)
print('survived')
"
emit "ZRAM_STAT $(cat /sys/block/zram0/mm_stat 2>/dev/null)"
