"""巡护预约领域服务：晨班巡护的装备预约与凭据闸门。

核心约束：
- 没有有效归还凭据时，晨班不能用对应装备（如 M4）开巡；
- 晨班已领 M5 后，M4 即便后来补签成功，也不能改写本次实际使用的 M5；
- 预约退回时生成退回处理凭据，交回装备管理链路继续核验。
"""
from __future__ import annotations

from typing import Any

from app.services.base import BaseModuleService, action_context
from app.store import store

ROLE_MORNING = "晨班"
ROLE_NIGHT = "夜班"
ROLE_STORE = "库岗"

S_RESERVED = "已预约"
S_RETURNED = "已退回"
S_ISSUED = "已领用"
S_COMPLETED = "已开巡"
S_BLOCKED = "凭据不足"

CRED_VALID = "有效归还凭据"


class PatrolReservationService(BaseModuleService):
    MODULE = "patrol_reservation"
    ENTITY = "巡护预约"
    LIST_FIELDS = [
        "预约班次", "预约装备", "预约人", "预约日期", "实际使用装备",
        "归还凭据状态", "退回处理凭据", "备注说明",
    ]
    REQUIRED_FIELDS = ["预约班次", "预约装备", "预约人", "预约日期"]
    STATUS_ORDER = [S_RESERVED, S_RETURNED, S_ISSUED, S_COMPLETED, S_BLOCKED]
    ACTION_RULES = {
        "退回处理": S_RETURNED,
        "领用可用件": S_ISSUED,
        "重试开巡": S_COMPLETED,
    }
    ACTION_SCOPES = {
        "退回处理": [S_RESERVED, S_BLOCKED],
        "领用可用件": [S_RESERVED, S_RETURNED],
        "重试开巡": [S_RETURNED, S_ISSUED, S_BLOCKED],
    }

    # ── 装备查询辅助 ──
    def _equipment(self, name: str) -> dict[str, Any] | None:
        return next(
            (row for row in store.rows("equipment_mgmt")
             if str(row.get("装备名称", "")) == str(name)),
            None,
        )

    def _has_valid_credential(self, name: str) -> bool:
        equip = self._equipment(name)
        if equip is None:
            return False
        state = equip.get("归还凭据")
        return bool(isinstance(state, dict) and state.get("有效凭据"))

    def _run_action(self, entry_id: int, action: str):
        entry = self.get_entry(entry_id)
        if entry is None:
            return None, f"{self.ENTITY} {entry_id} 不存在"
        target = self.ACTION_RULES.get(action)
        if target is None:
            return None, f"动作「{action}」不属于{self.MODULE}可执行范围"

        wanted = str(entry.get("预约装备", ""))

        if action == "退回处理":
            # 给晨班的巡护预约留下退回处理凭据
            if entry.get("退回处理凭据"):
                return None, "该预约已生成退回处理凭据，不能重复退回"
            entry["退回处理凭据"] = f"退回-{entry_id:04d}"
            entry["归还凭据状态"] = "待装备链路核验"
            entry["status"] = S_RETURNED
            entry["pending"] = True
            entry["abnormal"] = False
            return entry, "已生成退回处理凭据，预约退回装备工作台继续核验"

        if action == "领用可用件":
            target_name = str(action_context.get().get("target") or wanted).strip()
            if str(entry.get("实际使用装备", "")).strip():
                return None, (
                    f"本次已实际领用「{entry.get('实际使用装备')}」，"
                    "后来补签的装备不能改写本次实际使用"
                )
            if not self._has_valid_credential(target_name):
                entry["status"] = S_BLOCKED
                entry["pending"] = True
                return None, f"装备「{target_name}」没有有效归还凭据，晨班不能领用开巡"
            equip = self._equipment(target_name)
            if equip is not None and str(equip.get("status")) != "在库":
                entry["status"] = S_BLOCKED
                entry["pending"] = True
                return None, f"装备「{target_name}」当前为「{equip.get('status')}」，暂不可领"
            entry["实际使用装备"] = target_name
            entry["归还凭据状态"] = CRED_VALID
            entry["status"] = S_ISSUED
            entry["pending"] = True
            entry["abnormal"] = False
            return entry, f"已领用可用件「{target_name}」，实际使用装备已锁定"

        if action == "重试开巡":
            # 从原预约重试：先看本次是否已锁定实际使用装备
            locked = str(entry.get("实际使用装备", "")).strip()
            if locked:
                equip = self._equipment(locked)
                if equip is not None and not self._has_valid_credential(locked):
                    return None, f"实际使用装备「{locked}」凭据仍不足，无法开巡"
                entry["status"] = S_COMPLETED
                entry["pending"] = False
                return entry, f"按本次实际使用装备「{locked}」开巡，后续补签不改写本记录"
            # 未锁定实物：回原预约装备重试，仍受有效归还凭据闸门约束
            if not self._has_valid_credential(wanted):
                entry["status"] = S_BLOCKED
                entry["pending"] = True
                return None, f"装备「{wanted}」仍无有效归还凭据，晨班不能据此开巡"
            entry["实际使用装备"] = wanted
            entry["归还凭据状态"] = CRED_VALID
            entry["status"] = S_COMPLETED
            entry["pending"] = False
            return entry, f"装备「{wanted}」凭据已补齐，重试开巡成功"

        return None, f"动作「{action}」不属于{self.MODULE}可执行范围"

    def _create_entry(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
        missing = [f for f in self.REQUIRED_FIELDS if not str(values.get(f, "")).strip()]
        if missing:
            return None, missing
        rows = store.rows(self.MODULE)
        entry = {"id": max((int(row.get("id", 0)) for row in rows), default=0) + 1}
        entry.update({field: values.get(field) for field in self.LIST_FIELDS})
        wanted = str(values.get("预约装备", ""))
        # 建约时即校验凭据闸门：无有效归还凭据不能直接开巡，先落为已预约待退回/换件
        entry["实际使用装备"] = values.get("实际使用装备", "") or ""
        entry["归还凭据状态"] = CRED_VALID if self._has_valid_credential(wanted) else "无有效归还凭据"
        entry["退回处理凭据"] = ""
        entry["status"] = S_RESERVED
        entry["pending"] = True
        entry["abnormal"] = False
        rows.append(entry)
        return entry, []
