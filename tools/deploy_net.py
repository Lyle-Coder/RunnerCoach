# -*- coding: utf-8 -*-
"""把一份新的 network.json 发到服务器并让它生效。

为什么单独一个脚本：换路网要动三样东西——文件本体（原子替换）、meta.json 的
版本与历史、以及常驻规划进程（它缓存了整张图）。少一样就会出现「文件换了、
算出来的还是老路」这种最难查的状态。

    python tools/deploy_net.py --src tmp/net-osm.json --note "import OSM 城市路网"

会先把服务器上的老文件备份成 network.json.bak-<时间>，再 install + 改 meta +
重启服务，最后跑一次 status 冒烟。
"""
from __future__ import annotations

import argparse
import json
import subprocess
import time
from pathlib import Path

HOST = "39.106.174.153"
KEY = str(Path.home() / ".ssh" / "runnercoach_ed25519")
REMOTE = "/opt/runnercoach/data/routes"


def sh(args):
    return subprocess.run(args, capture_output=True, text=True)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--src", required=True)
    ap.add_argument("--note", default="update network")
    ap.add_argument("--host", default=HOST)
    a = ap.parse_args()

    src = Path(a.src)
    if not src.is_file():
        raise SystemExit(f"没有这个文件：{src}")
    stamp = time.strftime("%Y%m%d-%H%M")
    size = src.stat().st_size
    print(f"上传 {src.name}（{size / 1024 / 1024:.1f} MB）…")
    r = sh(["scp", "-i", KEY, "-o", "BatchMode=yes", str(src),
            f"admin@{a.host}:/tmp/net-new.json"])
    if r.returncode:
        raise SystemExit(r.stderr)
    script = f"""
set -e
cd /opt/runnercoach/data/routes
sudo cp -f network.json network.json.bak-{stamp}
sudo install -o runnercoach -g runnercoach -m 644 /tmp/net-new.json network.json
sudo rm -f /tmp/net-new.json
sudo -u runnercoach python3 - <<'PY'
import json, time
from pathlib import Path
p = Path('meta.json')
try:
    m = json.loads(p.read_text(encoding='utf-8'))
except Exception:
    m = {{}}
hist = list(m.get('history') or [])
v = int(m.get('version') or 0) + 1
hist.append({{'v': v, 'at': time.strftime('%Y-%m-%d %H:%M'),
             'note': {json.dumps(a.note, ensure_ascii=False)}}})
m.update(version=v, updated=time.strftime('%Y-%m-%d %H:%M'), history=hist[-40:])
p.write_text(json.dumps(m, ensure_ascii=False, indent=1) + '\\n', encoding='utf-8')
print('meta v', v)
PY
sudo systemctl restart runnercoach
sleep 6
systemctl is-active runnercoach
"""
    r = sh(["ssh", "-i", KEY, "-o", "BatchMode=yes", f"admin@{a.host}", script])
    print(r.stdout.strip() or r.stderr.strip())
    if r.returncode:
        raise SystemExit(r.stderr)
    r = sh(["ssh", "-i", KEY, "-o", "BatchMode=yes", f"admin@{a.host}",
            "cd /opt/runnercoach && sudo -u runnercoach python3 -c "
            "\"import sys; sys.path.insert(0,'.'); import route_svc; "
            "import json; print(json.dumps(route_svc.status(), ensure_ascii=False))\""])
    print(r.stdout.strip()[-400:] or r.stderr.strip())


if __name__ == "__main__":
    main()
