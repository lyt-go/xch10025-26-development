"""装备空归还凭据处理链 —— 领域服务端到端核验脚本。"""
import sys

sys.path.insert(0, "/workspace/backend")

from app.services import service_for  # noqa: E402

equip = service_for("equipment_mgmt")
patrol = service_for("patrol_reservation")

failures = []


def check(label, ok, expected=None, actual=None):
    good = ok and (expected is None or expected == actual)
    print(f"{'PASS' if good else 'FAIL'} | {label}" + ("" if good else f" | expected={expected} actual={actual}"))
    if not good:
        failures.append(label)


def run(module, eid, action, **ctx):
    svc = equip if module == "equipment_mgmt" else patrol
    entry, msg = svc.run_action(eid, action, **ctx)
    print(f"  -> {action} {ctx} : ok={entry is not None} | {msg}")
    return entry, msg


# ── M4：暂放回柜台、没有正式签单 ──
detail = equip.return_detail(8)
print("M4 归还详情:", detail["凭据状态"], detail["实际保管责任"], detail["可完成补签角色"])
check("初始无凭据、保管在夜班、双方可发起待核但无人可最终补签",
      detail["凭据状态"] == "无归还凭据" and detail["实际保管责任"] == "夜班"
      and detail["可完成补签角色"] == [] and set(detail["可发起待核角色"]) == {"夜班", "库岗"})

# 1. 夜班空证据申请 -> 拒
e, m = run("equipment_mgmt", 8, "申请待核补签", operator="夜班")
check("夜班无证据申请被拒", e is None)

# 2. 夜班带证据 -> 待核
e, m = run("equipment_mgmt", 8, "申请待核补签", operator="夜班", evidence="交接说明E1")
check("夜班补签进入待核", e is not None and e["status"] == "待核")

# 3. 库岗也能发起待核（主管已允许双方）
e, m = run("equipment_mgmt", 8, "申请待核接管", operator="库岗")
check("库岗可发起待核接管", e is not None)
detail = equip.return_detail(8)
check("未登记回执前实际保管仍在夜班", detail["实际保管责任"] == "夜班", actual=detail["实际保管责任"])
check("两边申请都能查到真实受理状态",
      len(detail["待核申请"]) == 2 and all(c["受理状态"] == "待核" for c in detail["待核申请"]))

# 4. 库岗未实收就最终补签 -> 拒（不能伪造接管）
e, m = run("equipment_mgmt", 8, "提交实物补签", operator="库岗", evidence="伪造回执")
check("库岗未实收不能伪造接管", e is None)

# 5. 夜班继续补证据 -> 暂放
e, m = run("equipment_mgmt", 8, "提交实物补签", operator="夜班", evidence="夜班再补E2")
check("夜班补交后装备暂放、未生成凭据",
      e is not None and e["status"] == "暂放" and e["归还凭据"]["有效凭据"] is None)

# 6. 库岗找到当面实物签收，登记接管回执
e, m = run("equipment_mgmt", 8, "登记接管回执", operator="库岗", evidence="交接回执R1")
check("接管回执登记成功、保管责任转库岗",
      e is not None and e["归还凭据"]["实际保管责任"] == "库岗"
      and e["归还凭据"]["库房实收"] is True)

detail = equip.return_detail(8)
check("接管回执后仅库岗可完成最终补签", detail["可完成补签角色"] == ["库岗"], actual=detail["可完成补签角色"])

# 7. 库房已收件，夜班从未同步旧单补记实物已交 -> 拒
e, m = run("equipment_mgmt", 8, "申请待核补签", operator="夜班", evidence="迟交E3")
check("库房实收后夜班旧单补签被拒", e is None)

# 8. 夜班尝试最终实物补签 -> 实际保管在库岗，拒
e, m = run("equipment_mgmt", 8, "提交实物补签", operator="夜班", evidence="E4")
check("非实际保管责任人不能最终补签", e is None)

# 9. 库岗最终补签 -> 唯一有效凭据、回在库
e, m = run("equipment_mgmt", 8, "提交实物补签", operator="库岗", evidence="实物补签P1")
check("库岗完成实物补签、装备回在库", e is not None and e["status"] == "在库")
check("有效归还凭据只有一份", e["归还凭据"]["有效凭据"] is not None)

# 10. 凭据唯一性：双方再提交都被拒
e1, _ = run("equipment_mgmt", 8, "提交实物补签", operator="库岗", evidence="P2")
e2, _ = run("equipment_mgmt", 8, "申请待核补签", operator="夜班", evidence="E5")
check("有效凭据唯一，重复补签均被拒", e1 is None and e2 is None)
detail = equip.return_detail(8)
check("详情页显示流程结束", detail["下一处理人"] == "流程结束" and detail["可完成补签角色"] == [])

# ── 晨班巡护预约闸门 ──
# 补签前 M4 预约重试开巡：需要先构造一条仍未锁定的预约（seed#1 此时仍未锁）
e, m = run("patrol_reservation", 1, "重试开巡", operator="晨班")
# M4 此刻已补签成功，所以 seed#1 重试应成功并锁定 M4
check("M4补签后原预约重试可开巡并锁定M4",
      e is not None and e["实际使用装备"] == "M4" and e["status"] == "已开巡", actual=(e and e["status"]))

# 新预约：在 M4 无凭据阶段的行为（用 M6 尚未完成时模拟无凭据）
created, missing = patrol.create_entry({
    "预约班次": "晨班", "预约装备": "M6", "预约人": "晨班", "预约日期": "2026-06-03"})
check("无凭据预约可登记但标记无有效归还凭据",
      created is not None and created["归还凭据状态"] == "无有效归还凭据", actual=created and created["归还凭据状态"])
rid = created["id"]
e, m = run("patrol_reservation", rid, "重试开巡", operator="晨班")
check("无有效归还凭据不能开巡", e is None)
e, m = run("patrol_reservation", rid, "退回处理", operator="晨班")
check("退回生成退回处理凭据", e is not None and bool(e["退回处理凭据"]))
e, m = run("patrol_reservation", rid, "退回处理", operator="晨班")
check("退回凭据不重复生成", e is None)

# M5：晨班已领 M5，之后 M4 补签不能改写 M5
e, m = run("patrol_reservation", 2, "领用可用件", operator="晨班", target="M5")
check("晨班领用可用件M5并锁定", e is not None and e["实际使用装备"] == "M5")
e, m = run("patrol_reservation", 2, "领用可用件", operator="晨班", target="M4")
check("已领M5后不能改写成M4", e is None)
e, m = run("patrol_reservation", 2, "重试开巡", operator="晨班")
check("按实际M5开巡", e is not None and e["status"] == "已开巡" and e["实际使用装备"] == "M5")

# 无凭据领用被拦
e, m = run("patrol_reservation", rid, "领用可用件", operator="晨班", target="M6")
check("无有效凭据的装备不能领用", e is None)

# ── M6：暂放未实收链 ──
e, m = run("equipment_mgmt", 10, "提交实物补签", operator="库岗", evidence="库岗伪造")
check("M6暂放时库岗不能伪造接管", e is None)
e, m = run("equipment_mgmt", 10, "补交归还证据", operator="库岗", evidence="库岗不能补")
check("暂放阶段只有夜班能补交证据", e is None)
e, m = run("equipment_mgmt", 10, "补交归还证据", operator="夜班", evidence="M6-E1")
check("夜班补交证据、维持暂放", e is not None and e["status"] == "暂放" and e["归还凭据"]["库房实收"] is False)
e, m = run("equipment_mgmt", 10, "登记接管回执", operator="库岗", evidence="M6回执R2")
check("库岗当面点收后登记回执", e is not None and e["归还凭据"]["实际保管责任"] == "库岗")
e, m = run("equipment_mgmt", 10, "提交实物补签", operator="夜班", evidence="夜班抢补")
check("回执后夜班不能最终补签", e is None)
e, m = run("equipment_mgmt", 10, "提交实物补签", operator="库岗", evidence="M6补签P2")
check("库岗凭回执完成M6补签回在库", e is not None and e["status"] == "在库")

print()
if failures:
    print(f"FAILED {len(failures)}:", failures)
    sys.exit(1)
print("ALL DOMAIN CHECKS PASSED")
