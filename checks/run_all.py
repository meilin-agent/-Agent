"""一键跑所有自检。"""
import os
import subprocess
import sys

CHECKS = [
    ("契约门禁", "checks/check_contract.py"),
    ("编排：幂等/去重/接管", "checks/check_channel_behaviour.py"),
    ("WebSocket 编解码", "checks/check_ws.py"),
    ("CDP 采集（合成事件）", "checks/check_recorder.py"),
    ("检索质量 + 随机基线", "checks/check_retrieval.py"),
    ("Agent 端到端行为", "checks/check_agent.py"),
    ("指标计算", "checks/check_metrics.py"),
    ("参数扫描与阈值实验", "checks/check_experiments.py"),
    ("WebChat 适配器", "checks/check_webchat_adapter.py"),
    ("CDPSession（假服务端）", "checks/check_cdp_session.py"),
    ("槽位适配（尺码推理）", "checks/check_slots.py"),
    ("拼多多渠道（DOM 夹具）", "checks/check_pdd_channel.py"),
    ("会话身份与防串号", "checks/check_pdd_identity.py"),
    ("监控页", "checks/check_dashboard.py"),
    ("幂等持久化", "checks/check_idempotency.py"),
    ("真实 msg_id（含回退）", "checks/check_msgid.py"),
    ("性能回归（需浏览器，缺失则跳过）", "checks/check_perf.py"),
    ("会话初筛", "checks/check_prefilter.py"),
    ("消息类型分流（系统提示/商品卡）", "checks/check_msg_type.py"),
    ("LLM 生成与护栏", "checks/check_llm.py"),
    ("自适应轮询间隔", "checks/check_adaptive.py"),
    # ---- 移植能力（商品库 / 发送闸门 / 合规词库）
    ("合规护栏（词库/分级/豁免）", "checks/check_guard.py"),
    ("商品库与自动识别", "checks/check_catalog.py"),
    ("发送闸门与人机协同", "checks/check_sendpolicy.py"),
    ("轮询器全链路（聚合/接管/审批）", "checks/check_poller_flow.py"),
    ("Web API 全路由（HTTP 端到端）", "checks/check_web_api.py"),
    ("前端页面初始化（静态）", "checks/check_page_init.py"),
]


def main() -> int:
    env = dict(os.environ, PYTHONPATH=".", PYTHONIOENCODING="utf-8")
    failed = []
    for name, path in CHECKS:
        r = subprocess.run([sys.executable, path], env=env,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        status = "PASS" if r.returncode == 0 else "FAIL"
        print(f"[{status}] {name:24s} {path}")
        if r.returncode != 0:
            failed.append(name)
    print()
    if failed:
        print(f"FAILED: {', '.join(failed)}")
        return 1
    print(f"ALL PASSED ({len(CHECKS)} suites)")
    return 0


if __name__ == "__main__":
    sys.exit(main())