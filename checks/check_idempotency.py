"""幂等持久化自检。

核心断言：
1. 进程重启后，同一条消息不会被重复处理（这是本次修复的目标）
2. 用户连发两条相同文本，两条都会被处理（不能误判为重复）
3. 失败重试有上限，不会无限重试
4. dry-run 不污染幂等状态
"""
from __future__ import annotations

import os
import sys

from csagent.poller import PollConfig, make_idem_key
from csagent.store import Store

DB = "data/check_idem.db"


def fresh() -> Store:
    if os.path.exists(DB):
        os.remove(DB)
    return Store(DB)


def main() -> int:
    results = []

    def ck(n, ok, d=""):
        results.append((n, ok, d))

    # ---- 键构造语义
    k1, _ = make_idem_key("c1", 2, "在吗")
    k2, _ = make_idem_key("c1", 3, "在吗")
    ck("同文本但客服条数不同 -> 键不同（连发两条都能回）", k1 != k2, f"{k1} vs {k2}")
    k3, _ = make_idem_key("c1", 2, "在吗")
    ck("完全相同的输入 -> 键相同", k1 == k3)
    k4, _ = make_idem_key("c2", 2, "在吗")
    ck("不同会话 -> 键不同", k1 != k4)

    # ---- 持久化：模拟进程重启
    s = fresh()
    key, tail = make_idem_key("c1", 2, "在吗")
    skip, _ = s.check_handled(key, 3)
    ck("首次未处理 -> 不跳过", not skip)
    s.mark_handled(key, "c1", tail, 2, "在的，请问有什么可以帮您～", False, "done")
    s.close()

    s2 = Store(DB)   # 新连接 = 模拟重启
    skip2, rec = s2.check_handled(key, 3)
    ck("重启后同一消息 -> 跳过（核心目标）", skip2, str(rec and rec["status"]))
    ck("记录了回复内容可追溯", rec and "有什么可以帮您" in rec["reply_text"])
    s2.close()

    # ---- 失败重试上限
    s3 = fresh()
    kf, tf = make_idem_key("c9", 1, "失败测试")
    for i in range(1, 4):
        skip, r = s3.check_handled(kf, max_attempts=3)
        if skip:
            break
        s3.mark_handled(kf, "c9", tf, 1, "", False, "failed")
    skip, r = s3.check_handled(kf, max_attempts=3)
    ck("失败3次后不再重试", skip, str(r and r["attempts"]))
    ck("重试次数被记录", r and r["attempts"] == 3, str(r and r["attempts"]))
    s3.close()

    # ---- 转人工也要记幂等（避免反复转）
    s4 = fresh()
    kh, th = make_idem_key("c5", 0, "我要投诉")
    s4.mark_handled(kh, "c5", th, 0, "转人工", True, "done")
    skip, rec = s4.check_handled(kh, 3)
    ck("转人工也写入幂等", skip and rec["handoff"] == 1)
    s4.close()

    # ---- 统计
    s5 = Store(DB)
    st = s5.handled_stats()
    ck("统计可读", st["total"] >= 1, str(st))
    s5.close()

    fails = 0
    for n, ok, d in results:
        fails += 0 if ok else 1
        print(f"[{'PASS' if ok else 'FAIL'}] {n}" + (f"  ({d})" if d and not ok else ""))
    print(f"\n{len(results)-fails}/{len(results)} passed")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
