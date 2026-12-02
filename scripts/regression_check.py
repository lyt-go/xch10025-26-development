"""回归核验：19 个模块列表可读取，旧模块动作在新动作上下文下不受影响。"""
import sys

sys.path.insert(0, "/workspace/backend")

from app.services import SERVICES, service_for  # noqa: E402

failures = []

# 1. 全部模块可查询、快照可生成
for key, svc in SERVICES.items():
    rows, total = svc.list_entries()
    snap = svc.domain_snapshot()
    assert snap["count"] == total == len(rows), key
    print(f"PASS | 模块 {key} 记录 {total} 条，状态分布 {snap['by_status']}")

# 2. 新模块种子
equip_rows, _ = service_for("equipment_mgmt").list_entries()
names = {r["装备名称"]: r for r in equip_rows}
for n in ("M4", "M5", "M6"):
    assert n in names, n
assert names["M4"]["status"] == "已领用" and names["M4"]["归还凭据"]["凭据状态"] == "无归还凭据"
assert names["M5"]["status"] == "在库" and names["M5"]["归还凭据"]["有效凭据"]
assert names["M6"]["status"] == "暂放" and names["M6"]["归还凭据"]["库房实收"] is False
print("PASS | M4/M5/M6 种子状态正确")

res_rows, _ = service_for("patrol_reservation").list_entries()
assert len(res_rows) == 2
assert res_rows[0]["预约装备"] == "M4" and res_rows[0]["归还凭据状态"] == "无有效归还凭据"
print("PASS | 巡护预约种子正确")

# 3. 旧模块动作在新 run_action 签名（operator/evidence 上下文）下行为不变
species = service_for("species_register")
entry, msg = species.run_action(3, "确认入库", operator="张凤龙", evidence="ignored")
assert entry is not None and entry["status"] == "已入库", (entry, msg)
print("PASS | 物种登记旧动作正常：", msg)

patrol = service_for("patrol_record")
from app.store import store as _store  # noqa: E402
with _store.edit("patrol_record"):
    _store.find("patrol_record", 3)["处置措施"] = "现场核查并记录"
entry, msg = patrol.run_action(3, "提交日志", operator="陈小东")
assert entry is not None and entry["status"] == "已填写", (entry, msg)
print("PASS | 巡护记录旧动作正常：", msg)

# 4. 未带 operator 的旧调用方式仍兼容
with _store.edit("tracking_device"):
    _store.find("tracking_device", 3)["部署日期"] = "2026-06-01"
entry, msg = service_for("tracking_device").run_action(3, "确认部署")
assert entry is not None and entry["status"] == "已部署", (entry, msg)
print("PASS | 无上下文旧调用方式兼容：", msg)

# 5. 未知动作仍被拒
entry, msg = service_for("equipment_mgmt").run_action(9, "不存在的动作")
assert entry is None
print("PASS | 未知动作拒绝：", msg)

print()
print("REGRESSION PASSED" if not failures else f"FAILED: {failures}")
sys.exit(1 if failures else 0)
