"""商品库与自动识别自检。

核心断言（每条都锁着一类真实事故）：
1. 商品 ID 必须**完整边界**命中 —— `P1` 不能命中 `P10`，否则答错商品参数。
2. 识别不出就返回 None，**绝不猜**；得分接近时判歧义。
3. 导入时"只覆盖文件里有的列" —— 上传一张只有价格列的表，不能清空材质。
4. 换商品要截断上下文，避免拿 A 商品的参数答 B 商品的尺码。
"""
from __future__ import annotations

import os
import sys

from csagent.agent import Agent
from csagent.catalog import (AMBIGUOUS_PRODUCT, products_mentioned_by_id,
                             resolve_product_match)
from csagent.importer import build_preview, commit_import
from csagent.kb import KnowledgeBase, RetrievalConfig, load_docs
from csagent.slots import parse_size_table
from csagent.store import Store

DB = "data/_check_catalog.db"


def fresh(path: str) -> None:
    for suffix in ("", "-wal", "-shm"):
        try:
            os.remove(path + suffix)
        except FileNotFoundError:
            pass


PRODUCTS = [
    {"product_id": "P1", "name": "纯棉圆领T恤", "price": 89.0,
     "skus": ["白色", "黑色"]},
    {"product_id": "P10", "name": "亚麻衬衫", "price": 159.0},
    {"product_id": "P2", "name": "真丝阔腿裤", "price": 129.0},
]


def main() -> int:
    results: list[tuple[str, bool, str]] = []

    def ck(name: str, ok: bool, detail: str = "") -> None:
        results.append((name, ok, detail))

    # ---------------------------------------------------------- ID 边界
    hit = products_mentioned_by_id("P1 有货吗", PRODUCTS)
    ck("ID 精确命中 P1", len(hit) == 1 and hit[0]["product_id"] == "P1",
       str([h["product_id"] for h in hit]))

    hit = products_mentioned_by_id("P10 有货吗", PRODUCTS)
    ck("P10 不会误命中 P1",
       len(hit) == 1 and hit[0]["product_id"] == "P10",
       str([h["product_id"] for h in hit]))

    hit = products_mentioned_by_id("P1 和 P10 哪个好", PRODUCTS)
    ck("多 ID 全部识别", len(hit) == 2, str(len(hit)))

    # ---------------------------------------------------------- 歧义
    m, amb = resolve_product_match("P1 和 P10 哪个好", PRODUCTS)
    ck("多 ID 判为歧义", m is None and amb, f"{m} {amb}")

    m, amb = resolve_product_match("这件纯棉圆领T恤多少钱", PRODUCTS)
    ck("名称命中唯一商品", m is not None and m["product_id"] == "P1",
       str(m))

    m, amb = resolve_product_match("随便问问", PRODUCTS)
    ck("无关消息不绑定商品", m is None and not amb, str(m))

    m, amb = resolve_product_match("", PRODUCTS)
    ck("空消息不绑定商品", m is None and not amb, str(m))

    # ---------------------------------------------------------- 尺码表解析
    # 尺码表解析只有一处实现（slots.parse_size_table），这里只是确认
    # 「商品库里的结构化尺码表」能被它读回来——不另立第二套解析口径。
    text = "M 码 适合 155-160cm / 45-50kg；L 码 适合 160-170cm / 50-60kg"
    rows = parse_size_table(text)
    ck("尺码表解析出 2 行", len(rows) == 2, str(len(rows)))
    ck("尺码区间正确",
       rows and rows[0].code == "M" and rows[0].height_min == 155
       and rows[0].weight_max == 50, str(rows[:1]))

    # ---------------------------------------------------------- 导入两阶段
    fresh(DB)
    store = Store(DB)
    store.upsert_product({"product_id": "P1", "name": "纯棉圆领T恤",
                          "price": 89.0, "material": "100%纯棉"})

    csv_text = ("商品ID,商品名称,价格\n"
                "P1,纯棉圆领T恤,79\n"
                "P9,新款卫衣,199\n"
                ",缺ID,10\n")
    pv = build_preview("商品表.csv", csv_text.encode("utf-8"), store)
    ck("预览识别为商品表", pv["kind"] == "product", pv["kind"])
    ck("预览统计正确",
       pv["summary"] == {"total": 3, "new": 1, "update": 1, "error": 1},
       str(pv["summary"]))
    ck("缺失 ID 的行被标为错误",
       any("商品 ID" in e["message"] for e in pv["errors"]),
       str(pv["errors"]))
    upd = next(i for i in pv["items"] if i["_status"] == "update")
    ck("差异只标出价格", upd["_changed"] == ["price"], str(upd["_changed"]))

    # 预览阶段绝不写库
    ck("预览不写库",
       store.get_product("P9") is None, "P9 不应存在")

    commit_import(pv["kind"], pv["items"], store)
    p1 = store.get_product("P1")
    ck("确认后价格已更新", p1["price"] == 79.0, str(p1["price"]))
    ck("未提供的列保持不变", p1["material"] == "100%纯棉", p1["material"])
    ck("新商品已写入", store.get_product("P9") is not None)

    # ---------------------------------------------------------- 商品参与作答
    kb = KnowledgeBase(load_docs("data/kb"))
    agent = Agent(kb, RetrievalConfig(), products=store.list_products())
    p1 = store.get_product("P1")

    r = agent.reply("这件纯棉圆领T恤多少钱", product=p1)
    ck("按商品档案报价", not r.handoff and "79" in r.text, r.text[:60])

    r2 = agent.reply("165cm 55kg 穿多大码", product={
        **p1,
        "size_charts": [
            {"size_label": "M", "height_min": 155, "height_max": 160,
             "weight_min_jin": 45, "weight_max_jin": 50},
            {"size_label": "L", "height_min": 160, "height_max": 170,
             "weight_min_jin": 50, "weight_max_jin": 60}]})
    ck("用商品尺码表推理", not r2.handoff and r2.trace.get("method") == "slot",
       f"{r2.handoff} {r2.trace.get('method')} {r2.text[:40]}")

    # 通用政策问题不该被商品档案挤掉
    r3 = agent.reply("多久发货", product=p1)
    ck("通用发货政策仍走知识库", "48" in r3.text, r3.text[:50])

    # ---------------------------------------------------------- 会话商品绑定
    store.save_conv_state("c1", product_id="P1", conv_title="客户A")
    ck("会话绑定商品", store.conv_state("c1")["product_id"] == "P1")
    ck("歧义原因文案存在", bool(AMBIGUOUS_PRODUCT))

    store.close()
    fresh(DB)

    fails = 0
    for name, ok, detail in results:
        fails += 0 if ok else 1
        print(f"[{'PASS' if ok else 'FAIL'}] {name}"
              + (f"  ({detail})" if detail and not ok else ""))
    print(f"\n{len(results)-fails}/{len(results)} passed")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
