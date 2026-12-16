#!/bin/sh
# 本地每日体检线（GitHub Actions 是主，本地也跑一份）：sim + csp 体检 → 动态开关 → 重建 → 同步 8790 本地线
cd /opt/tvbox-auto || exit 1
LOG=logs/ysc_local_$(date +%F).log
{
echo "=== $(date '+%F %T') start ==="

# 1) drpy-node 模拟器（没起就起）
if ! curl -fsS -m 2 http://127.0.0.1:5757/health >/dev/null 2>&1; then
  (cd /root/drpy-node && setsid nohup node index.js > /tmp/drpynode.log 2>&1 < /dev/null &)
  i=0; while [ $i -lt 30 ]; do sleep 2; curl -fsS -m 2 http://127.0.0.1:5757/health >/dev/null 2>&1 && break; i=$((i+1)); done
fi

# 2) sim 体检（我们 52 + URL 站）
python3 sim_ysc.py --multi docs/ysc/repo.json --no-push --workers 6 || true

# 3) csp JVM 体检（Ubuntu 主机跑，把最新 main.json 送过去，产物拉回来）
cat docs/ysc/main.json | ubuntu 'cat > /tmp/sp/main.json'
ubuntu 'export JAVA_HOME=/usr/lib/jvm/java-21-openjdk-amd64; cd ~/spider-jvm-test && timeout 300 ~/android-build/gradle/gradle-8.10.2/bin/gradle --no-daemon cleanTest test --tests SpiderTest.testAll > /tmp/spall.log 2>&1; cat /tmp/sp/csp_report.json' > docs/ysc/csp_report.json 2>/dev/null || true

# 3.5) 自动扩充（从大候选池试一批新候选）
python3 ysc_expand.py --limit 24 || true

# 4) 动态开关 + 重建影视仓风格线路
python3 ysc_daily.py --sim docs/ysc_report.json --csp docs/ysc/csp_report.json || true
python3 build_ysc.py || true

# 5) 同步本地 8790 镜像（本地线）
for f in main live audio kids vod repo multi structure_check; do cat docs/ysc/$f.json | ubuntu "cat > ~/tvbox-ysc/$f.json"; done
cat docs/ysc/logo.png | ubuntu "cat > ~/tvbox-ysc/logo.png"
echo "=== $(date '+%F %T') done ==="
} >> "$LOG" 2>&1
