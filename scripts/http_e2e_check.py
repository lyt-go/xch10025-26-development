"""HTTP 端到端：完整演练 M4 空归还凭据故事 + M6 暂放链 + 晨班预约闸门。"""
import json
import sys
import urllib.request

import os

BASE = os.environ.get("E2E_BASE", "http://127.0.0.1:8012")
failures = []


def call(method, path, body=None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(BASE + path, data=data, method=method,
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req) as resp:
            return resp.status, json.loads(resp.read())
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read())


def act(module, eid, action, **ctx):
    code, j = call("POST", f"/api/{module}/{eid}/actions", {"action": action, **ctx})
    print(f"  {action} {ctx} -> {j['ok']} | {j['message']}")
    return j["ok"], j


def expect(label, cond, detail=""):
    print(("PASS" if cond else "FAIL") + " | " + label + (f" | {detail}" if detail and not cond else ""))
    if not cond:
        failures.append(label)


print("=== 健康检查 ===")
_, h = call("GET", "/api/health")
expect("19 个模块已注册", h["modules"] == 19, str(h))

print("=== M4 归还详情（初始：无凭据、双方可发起待核、无人可最终补签）===")
_, d = call("GET", "/api/equipment_mgmt/8/return-detail")
expect("初始实际保管=夜班", d["实际保管责任"] == "夜班")
expect("初始双方可发起待核", set(d["可发起待核角色"]) == {"夜班", "库岗"})
expect("初始无人可最终补签", d["可完成补签角色"] == [])

print("=== 双方各自从原申请尝试提交同一归还证据 ===")
ok, _ = act("equipment_mgmt", 8, "申请待核补签", operator="夜班", evidence="同一证据EV-001")
expect("夜班从旧领用单提交待核补签成功", ok)
ok, _ = act("equipment_mgmt", 8, "申请待核接管", operator="库岗")
expect("库岗也能发起待核接管", ok)
_, d = call("GET", "/api/equipment_mgmt/8/return-detail")
expect("两边都能查到真实受理状态（待核）",
       {c["申请人"]: c["受理状态"] for c in d["待核申请"]} == {"夜班": "待核", "库岗": "待核"})
expect("下一处理人可查", d["下一处理人"] in ("夜班/库岗", "库岗"))

print("=== 夜班重复提交同一证据（真实是否受理）===")
ok, j = act("equipment_mgmt", 8, "申请待核补签", operator="夜班", evidence="同一证据EV-001")
expect("重复提交被受理为同一条待核而非新建凭据", ok)
_, d = call("GET", "/api/equipment_mgmt/8/return-detail")
night_claims = [c for c in d["待核申请"] if c["申请人"] == "夜班"]
expect("夜班只有一条申请记录（幂等）", len(night_claims) == 1 and d["有效凭据"] is None)

print("=== 库岗未实收不能伪造接管 ===")
ok, _ = act("equipment_mgmt", 8, "提交实物补签", operator="库岗", evidence="伪造")
expect("库岗最终补签被拒", not ok)

print("=== 夜班继续补交，装备暂放 ===")
ok, j = act("equipment_mgmt", 8, "提交实物补签", operator="夜班", evidence="夜班补交EV-002")
expect("夜班补交成功、状态暂放", ok and j["entry"]["status"] == "暂放")

print("=== 晨班此时从原预约重试不能用 M4 开巡 ===")
ok, _ = act("patrol_reservation", 1, "重试开巡", operator="晨班")
expect("无有效归还凭据不能开巡", not ok)
_, r1 = call("GET", "/api/patrol_reservation/1")
expect("预约被标记凭据不足", r1["status"] == "凭据不足")

print("=== 晨班改领可用件 M5 ===")
ok, j = act("patrol_reservation", 1, "领用可用件", operator="晨班", target="M5")
expect("M5 领用成功并锁定", ok and j["entry"]["实际使用装备"] == "M5")

print("=== 库岗找到当面实物签收，登记接管回执 ===")
ok, j = act("equipment_mgmt", 8, "登记接管回执", operator="库岗", evidence="交接回执RC-008")
expect("接管回执受理", ok and j["entry"]["归还凭据"]["库房实收"] is True)
_, d = call("GET", "/api/equipment_mgmt/8/return-detail")
expect("回执后实际保管责任=库岗", d["实际保管责任"] == "库岗")
expect("回执后仅库岗可完成补签", d["可完成补签角色"] == ["库岗"])

print("=== 库房已收件，夜班不能从旧单把自己记成实物已交 ===")
ok, _ = act("equipment_mgmt", 8, "申请待核补签", operator="夜班", evidence="迟交EV-003")
expect("夜班旧单补签被拒", not ok)
ok, _ = act("equipment_mgmt", 8, "提交实物补签", operator="夜班", evidence="EV-004")
expect("夜班最终补签被拒（保管在库岗）", not ok)

print("=== 晨班从原预约重试仍不能用 M4（本次已锁 M5）===")
ok, j = act("patrol_reservation", 1, "领用可用件", operator="晨班", target="M4")
expect("补签 M4 不能改写本次实际用的 M5", not ok)
ok, j = act("patrol_reservation", 1, "重试开巡", operator="晨班")
expect("按 M5 开巡", ok and j["entry"]["实际使用装备"] == "M5" and j["entry"]["status"] == "已开巡")

print("=== 库岗提交最终实物补签，生成唯一有效凭据 ===")
ok, j = act("equipment_mgmt", 8, "提交实物补签", operator="库岗", evidence="补签PS-008")
expect("最终补签成功、M4 回在库", ok and j["entry"]["status"] == "在库")
ok, _ = act("equipment_mgmt", 8, "提交实物补签", operator="库岗", evidence="PS-009")
expect("有效归还凭据只有一份，重复补签被拒", not ok)
ok, _ = act("equipment_mgmt", 8, "申请待核补签", operator="夜班", evidence="EV-010")
expect("夜班在凭据生成后也不能再补", not ok)

print("=== 另一条晨班预约：M4 补签后从原预约重试可开巡 ===")
_, created = call("POST", "/api/patrol_reservation", {"values": {
    "预约班次": "晨班", "预约装备": "M4", "预约人": "晨班", "预约日期": "2026-06-04"}})
new_id = created["entry"]["id"]
expect("M4 补签后新预约凭据状态有效", created["entry"]["归还凭据状态"] == "有效归还凭据")
ok, j = act("patrol_reservation", new_id, "重试开巡", operator="晨班")
expect("凭据补齐后重试开巡成功", ok and j["entry"]["status"] == "已开巡")

print("=== M6：暂放未实收，夜班补交、库岗不能伪造 ===")
ok, _ = act("equipment_mgmt", 10, "提交实物补签", operator="库岗", evidence="库岗伪造接管")
expect("M6 库岗伪造接管被拒", not ok)
ok, _ = act("equipment_mgmt", 10, "补交归还证据", operator="库岗", evidence="库岗不能补")
expect("M6 库岗不能补交证据", not ok)
ok, j = act("equipment_mgmt", 10, "补交归还证据", operator="夜班", evidence="M6-EV1")
expect("M6 夜班补交、维持暂放", ok and j["entry"]["status"] == "暂放")
ok, j = act("equipment_mgmt", 10, "登记接管回执", operator="库岗", evidence="M6-RC1")
expect("M6 当面点收后登记回执", ok)
ok, j = act("equipment_mgmt", 10, "提交实物补签", operator="库岗", evidence="M6-PS1")
expect("M6 库岗凭回执完成补签", ok and j["entry"]["status"] == "在库")

print("=== 退回处理凭据 ===")
_, created = call("POST", "/api/patrol_reservation", {"values": {
    "预约班次": "晨班", "预约装备": "不存在的装备X", "预约人": "晨班", "预约日期": "2026-06-05"}})
rid = created["entry"]["id"]
ok, j = act("patrol_reservation", rid, "退回处理", operator="晨班")
expect("退回生成处理凭据", ok and bool(j["entry"]["退回处理凭据"]))
ok, _ = act("patrol_reservation", rid, "退回处理", operator="晨班")
expect("退回凭据不重复", not ok)

print("=== 跨模块链路仍可用 ===")
code, links = call("GET", "/api/cross/data-links")
expect("链路接口正常", code == 200 and len(links["links"]) == 8)
code, snap = call("GET", "/api/cross/module-snapshot")
mods = {s["module"] for s in snap["snapshots"]}
expect("快照含新模块", "patrol_reservation" in mods and "equipment_mgmt" in mods)

print()
if failures:
    print(f"HTTP E2E FAILED {len(failures)}: {failures}")
    sys.exit(1)
print("HTTP E2E ALL PASSED")
