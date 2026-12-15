#!/bin/sh
# 启动「模拟影视仓环境」: drpy-node (drpyS 引擎 5757 + T4 python 守护)
if pgrep -f 'node index.js' >/dev/null 2>&1 && curl -sS -m 3 -o /dev/null http://127.0.0.1:5757/health 2>/dev/null; then
  echo "drpy-node already running"; exit 0
fi
cd /root/drpy-node && setsid nohup node index.js > /tmp/drpynode.log 2>&1 < /dev/null &
for i in 1 2 3 4 5 6 7 8 9 10; do sleep 2; curl -sS -m 2 -o /dev/null http://127.0.0.1:5757/health 2>/dev/null && { echo "drpy-node up"; exit 0; }; done
echo "drpy-node start timeout"; exit 1
