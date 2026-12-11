# Guest-side compressed swap probe (guest RAM is small on purpose): is zram available, and does it turn an anonymous overcommit into a slowdown instead of a kill?
emit "ZRAM_MODULE $(sudo modprobe zram 2>&1 && echo ok || echo missing)"
if [ -e /sys/block/zram0 ]; then
  sudo sh -c 'echo zstd > /sys/block/zram0/comp_algorithm 2>/dev/null; echo 1G > /sys/block/zram0/disksize; mkswap /dev/zram0 >/dev/null; swapon -p 100 /dev/zram0'
  emit "SWAPS $(swapon --show --noheadings | tr -s ' ' | tr '\n' ';')"
fi
phase overcommit python3 -c "
import time
b=bytearray(int(1.3*$(awk '/MemTotal/{print $2}' /proc/meminfo))*1024)
for i in range(0,len(b),4096): b[i]=(i//4096)%7
time.sleep(10)
print('survived')
"
emit "ZRAM_STAT $(cat /sys/block/zram0/mm_stat 2>/dev/null)"
