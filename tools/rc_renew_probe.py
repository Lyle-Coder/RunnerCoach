"""服务器上的一次性探针：用真实会话的副本试一次续签，不改动原文件。

跑法（服务器上）：
    sudo -u runnercoach env PYTHONPATH=/opt/runnercoach python3 /tmp/rc_renew_probe.py
"""
import shutil
import sys
from pathlib import Path

SRC = Path("/opt/runnercoach/users/1/data/session.json")
HOME = Path("/tmp/rc_probe_home")

if not SRC.exists():
    print("没有 session.json")
    sys.exit(1)

shutil.rmtree(HOME, ignore_errors=True)
(HOME / "data").mkdir(parents=True)
shutil.copy(SRC, HOME / "data" / "session.json")

from garmin_cn.auth import GarminCNAuth  # noqa: E402

a = GarminCNAuth(HOME)
st, prof = a.verify_state()
print("sha:", "verify=%s" % st, "last_verify=%s" % (a.last_verify or "-"))
print("has_sso:", a.has_sso_session())
ok = a.renew(force=True)
print("renew=%s portal=%s fresh=%s last_verify=%s"
      % (ok, a.last_portal_status, a.fresh_exchange, a.last_verify or "-"))
if ok:
    st2, _ = a.verify_state()
    print("after_verify=%s last_verify=%s" % (st2, a.last_verify or "-"))
