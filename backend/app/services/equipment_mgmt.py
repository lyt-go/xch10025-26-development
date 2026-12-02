"""装备管理领域服务：L4链起点(装备→追踪设备+巡护)。

在通用领用/归还/报修之外，补齐「空归还凭据」处理链：
- 夜班原领用人可从原领用单「申请待核补签」，库岗可「申请待核接管」，双方都能发起待核；
- 库岗当面点收实物后「登记接管回执」，回执决定实际保管责任；
- 只有持有当前保管责任的角色能「提交实物补签」，且有效归还凭据全局只有一份；
- 仅暂放、库房未实收时，由夜班继续补交证据，库岗不能伪造接管。
"""
from __future__ import annotations

from typing import Any

from app.services.base import BaseModuleService, action_context
from app.store import store

# 角色身份：夜班=原领用人，库岗=库房/库岗，主管=批准待核的主管
ROLE_NIGHT = "夜班"
ROLE_STORE = "库岗"
ROLE_SUPERVISOR = "主管"
CLAIM_ROLES = (ROLE_NIGHT, ROLE_STORE)

# 装备状态
S_IN_STOCK = "在库"
S_BORROWED = "已领用"
S_IN_USE = "使用中"
S_PENDING = "待核"        # 待核接管：凭据缺失，等待实物/回执核验
S_TEMP = "暂放"           # 暂放回柜台：库房尚未实收
S_REPAIR = "待维修"

# 归还凭据状态
CRED_NONE = "无归还凭据"
CRED_PENDING = "待核"
CRED_VALID = "有效归还凭据"


class EquipmentMgmtService(BaseModuleService):
    MODULE = "equipment_mgmt"
    ENTITY = "装备档案"
    LIST_FIELDS = ["装备名称", "装备类型", "购入日期", "使用状态", "保管人", "存放位置", "上次维护", "备注说明"]
    REQUIRED_FIELDS = ["装备名称", "装备类型", "购入日期"]
    STATUS_ORDER = [S_IN_STOCK, S_BORROWED, S_PENDING, S_TEMP, S_IN_USE, S_REPAIR]
    ACTION_RULES = {
        "确认领用": S_BORROWED,
        "归还登记": S_IN_USE,
        "申请待核补签": S_PENDING,
        "申请待核接管": S_PENDING,
        "登记接管回执": S_PENDING,
        "提交实物补签": S_IN_STOCK,
        "补交归还证据": S_TEMP,
        "报修处理": S_REPAIR,
    }
    NEGATIVE_ACTIONS = ["报修处理"]
    # 动作可用状态范围；未声明的动作仍按状态序向后推进
    ACTION_SCOPES = {
        "申请待核补签": [S_BORROWED, S_PENDING, S_TEMP],
        "申请待核接管": [S_BORROWED, S_PENDING, S_TEMP],
        "登记接管回执": [S_PENDING, S_TEMP],
        "提交实物补签": [S_PENDING, S_TEMP, S_BORROWED],
        "补交归还证据": [S_PENDING, S_TEMP],
        "报修处理": [S_IN_STOCK, S_BORROWED, S_IN_USE, S_PENDING, S_TEMP],
    }

    # ── 通用动作 ──
    def _run_action(self, entry_id: int, action: str):
        entry = self.get_entry(entry_id)
        if entry is None:
            return None, f"{self.ENTITY} {entry_id} 不存在"
        target = self.ACTION_RULES.get(action)
        if target is None:
            return None, f"动作「{action}」不属于{self.MODULE}可执行范围"

        if action == "确认领用":
            if not str(entry.get("保管人", "")).strip():
                return None, "请先指定保管人"
            entry["status"] = target
            entry["pending"] = True
            entry["abnormal"] = False
            return entry, f"{self.ENTITY}已{action}"

        if action == "归还登记":
            if not entry.get("上次维护"):
                return None, "请先填写上次维护日期"
            if entry.get("status") == S_IN_USE:
                return None, "装备已是使用中状态，无需重复归还"
            entry["status"] = target
            entry["pending"] = False
            entry["abnormal"] = False
            return entry, f"{self.ENTITY}已{action}"

        if action == "报修处理":
            if str(entry.get("存放位置", "")) == "":
                return None, "请填写存放位置后再报修"
            entry["status"] = target
            entry["pending"] = True
            entry["abnormal"] = True
            return entry, f"{self.ENTITY}已{action}"

        # ── 空归还凭据处理链 ──
        if action == "申请待核补签":
            return self._apply_night_claim(entry)
        if action == "申请待核接管":
            return self._apply_store_claim(entry)
        if action == "登记接管回执":
            return self._register_takeover_receipt(entry)
        if action == "提交实物补签":
            return self._submit_physical_resign(entry)
        if action == "补交归还证据":
            return self._supplement_evidence(entry)

        return None, f"动作「{action}」不属于{self.MODULE}可执行范围"

    # ── 内部辅助 ──
    @staticmethod
    def _operator() -> str:
        return str(action_context.get().get("operator") or "")

    @staticmethod
    def _evidence() -> str:
        return str(action_context.get().get("evidence") or "").strip()

    @staticmethod
    def _ensure_return_state(entry: dict[str, Any]) -> dict[str, Any]:
        state = entry.get("归还凭据")
        if not isinstance(state, dict):
            state = {
                "凭据状态": CRED_NONE,
                "原领用人": entry.get("保管人", ""),
                "实际保管责任": entry.get("保管人", ""),
                "库房实收": False,
                "待核申请": [],
                "接管回执": None,
                "有效凭据": None,
                "处理记录": [],
            }
            entry["归还凭据"] = state
        return state

    def _log(self, state: dict[str, Any], text: str) -> None:
        state.setdefault("处理记录", []).append(text)

    def _find_valid_credential(self, equip_name: str) -> dict[str, Any] | None:
        """同一装备的有效归还凭据全局只有一份：跨记录检索是否已存在。"""
        for row in store.rows(self.MODULE):
            if str(row.get("装备名称", "")) != equip_name:
                continue
            state = row.get("归还凭据")
            if isinstance(state, dict) and state.get("有效凭据"):
                return row
        return None

    # ── 1. 夜班原领用人：从原领用单申请待核补签 ──
    def _apply_night_claim(self, entry: dict[str, Any]):
        operator = self._operator()
        if operator != ROLE_NIGHT:
            return None, "只有夜班原领用人可从原领用单申请待核补签"
        state = self._ensure_return_state(entry)

        valid_owner = self._find_valid_credential(str(entry.get("装备名称", "")))
        if valid_owner is not None:
            return None, (
                f"该装备已存在有效归还凭据（记录#{valid_owner['id']}），"
                "M4 的有效归还凭据只有一份，不能再从原领用单补签"
            )

        evidence = self._evidence()
        if not evidence:
            return None, "请随补签申请提交归还证据（交接说明/凭据编号）"

        if state.get("库房实收"):
            # 库房已经收件：夜班未同步的原领用单不能把自己记成实物已交
            self._log(state, f"夜班补签被驳回：库房已实收，实际保管责任在库岗，下一处理人=库岗")
            return None, "库房已经收件，夜班不能从尚未同步的原领用单把补签记成实物已交，请由库岗凭接管回执处理"

        claims: list[dict[str, Any]] = state.setdefault("待核申请", [])
        duplicate = next((c for c in claims if c.get("申请人") == ROLE_NIGHT), None)
        if duplicate is not None:
            duplicate["证据"] = evidence
            duplicate["受理状态"] = "待核"
            self._log(state, f"夜班重复提交同一归还证据，受理状态维持：待核，下一处理人=库岗")
        else:
            claims.append({
                "申请人": ROLE_NIGHT,
                "证据": evidence,
                "受理状态": "待核",
                "下一处理人": ROLE_STORE,
            })
            self._log(state, f"夜班从原领用单提交待核补签（证据：{evidence}），下一处理人=库岗")

        state["凭据状态"] = CRED_PENDING
        # 库房尚未实收：实物保管责任仍在夜班，库岗页面不得显示已接管
        state["实际保管责任"] = ROLE_NIGHT
        entry["status"] = S_PENDING
        entry["pending"] = True
        entry["abnormal"] = False
        return entry, "夜班补签申请已进入待核，等待库岗当面点收并登记接管回执"

    # ── 2. 库岗：申请待核接管（主管已允许双方都可发起） ──
    def _apply_store_claim(self, entry: dict[str, Any]):
        operator = self._operator()
        if operator != ROLE_STORE:
            return None, "只有库岗可发起待核接管"
        state = self._ensure_return_state(entry)

        valid_owner = self._find_valid_credential(str(entry.get("装备名称", "")))
        if valid_owner is not None:
            return None, f"该装备已存在有效归还凭据（记录#{valid_owner['id']}），无需重复接管"

        claims: list[dict[str, Any]] = state.setdefault("待核申请", [])
        existing = next((c for c in claims if c.get("申请人") == ROLE_STORE), None)
        if existing is None:
            claims.append({
                "申请人": ROLE_STORE,
                "证据": self._evidence() or "当面交接待核",
                "受理状态": "待核",
                "下一处理人": ROLE_STORE,
            })
            self._log(state, "库岗发起待核接管申请，等待登记当面实物签收回执")
        else:
            self._log(state, "库岗重复发起待核接管，受理状态维持：待核")

        state["凭据状态"] = CRED_PENDING
        # 仅发起待核不等于已接管：未登记回执前，实际保管责任不转移给库岗
        if not state.get("接管回执"):
            state["实际保管责任"] = state.get("实际保管责任") or ROLE_NIGHT
        entry["status"] = S_PENDING
        entry["pending"] = True
        return entry, "库岗待核接管已登记，实际保管责任以接管回执为准"

    # ── 3. 库岗：当面点收实物后登记接管回执（交接回执补录进工作台） ──
    def _register_takeover_receipt(self, entry: dict[str, Any]):
        operator = self._operator()
        if operator != ROLE_STORE:
            return None, "只有库岗可登记当面交接的接管回执"
        state = self._ensure_return_state(entry)

        valid_owner = self._find_valid_credential(str(entry.get("装备名称", "")))
        if valid_owner is not None:
            return None, f"该装备已存在有效归还凭据（记录#{valid_owner['id']}），接管回执不能重复登记"

        receipt = self._evidence()
        if not receipt:
            return None, "请填写当面实物签收的交接回执编号后再登记"

        state["接管回执"] = {
            "回执编号": receipt,
            "签收人": ROLE_STORE,
            "受理状态": "已受理",
        }
        state["库房实收"] = True
        # 回执一旦成立，实际保管责任确定转移到库岗
        state["实际保管责任"] = ROLE_STORE
        state["凭据状态"] = CRED_PENDING
        for claim in state.get("待核申请", []):
            if claim.get("申请人") == ROLE_STORE:
                claim["受理状态"] = "已受理"
                claim["下一处理人"] = ROLE_STORE
        self._log(state, f"库岗登记当面实物签收回执（{receipt}），实际保管责任=库岗，下一处理人=库岗")
        entry["status"] = S_PENDING
        entry["pending"] = True
        entry["存放位置"] = entry.get("存放位置") or "装备柜台"
        return entry, "接管回执已受理，当前由库岗实际保管，可继续从待核完善归还"

    # ── 4. 最终实物补签：只有实际持有当前保管责任的角色可提交 ──
    def _submit_physical_resign(self, entry: dict[str, Any]):
        operator = self._operator()
        if operator not in CLAIM_ROLES:
            return None, "只有夜班原领用人或库岗可提交实物补签"
        state = self._ensure_return_state(entry)

        valid_owner = self._find_valid_credential(str(entry.get("装备名称", "")))
        if valid_owner is not None:
            return None, (
                f"该装备有效归还凭据已存在（记录#{valid_owner['id']}），"
                "有效归还凭据只有一份，不能重复补签"
            )

        if not entry.get("上次维护"):
            return None, "请先填写上次维护日期再完成实物补签"

        if not state.get("库房实收") or not state.get("接管回执"):
            # 库房未实收：只有夜班（仍实际保管）可补交，库岗不能伪造接管
            if operator == ROLE_STORE:
                self._log(state, "库岗实物补签被驳回：装备仅暂放、库房未实收，不能伪造接管")
                return None, "装备只是暂放还未由库房实收，库岗不能在库岗页面伪造已经接管，请由夜班继续补交证据"
            if not self._evidence():
                return None, "请夜班随实物补签补交归还证据"
            self._log(state, f"夜班补交归还证据（{self._evidence()}），装备维持暂放，等待库房实收")
            entry["status"] = S_TEMP
            entry["pending"] = True
            state["凭据状态"] = CRED_PENDING
            state["实际保管责任"] = ROLE_NIGHT
            return entry, "库房尚未实收，夜班证据已补交，装备保持暂放待核"

        # 库房已实收：实际保管责任以接管回执为准
        if state.get("实际保管责任") != operator:
            self._log(
                state,
                f"{operator}实物补签被驳回：当前实际保管责任={state.get('实际保管责任')}",
            )
            return None, (
                f"当前实际保管责任在{state.get('实际保管责任')}，"
                f"{operator}不能提交最终实物补签"
            )

        receipt = state["接管回执"]["回执编号"]
        state["有效凭据"] = {
            "凭据编号": self._evidence() or receipt,
            "依据回执": receipt,
            "提交人": operator,
        }
        state["凭据状态"] = CRED_VALID
        for claim in state.get("待核申请", []):
            claim["受理状态"] = "已受理"
            claim["下一处理人"] = "—"
        self._log(state, f"{operator}凭接管回执完成实物补签，生成唯一有效归还凭据，装备回到在库")
        entry["status"] = S_IN_STOCK
        entry["pending"] = False
        entry["abnormal"] = False
        entry["保管人"] = ROLE_STORE
        return entry, "实物补签完成，有效归还凭据已生成，装备恢复在库可领"

    # ── 5. 暂放未实收：夜班继续补交证据 ──
    def _supplement_evidence(self, entry: dict[str, Any]):
        operator = self._operator()
        if operator != ROLE_NIGHT:
            return None, "装备仅暂放未实收时，只能由夜班原领用人继续补交证据"
        state = self._ensure_return_state(entry)
        if state.get("库房实收"):
            return None, "库房已实收并登记接管回执，应由库岗从待核继续完善归还，夜班无需再补交"
        evidence = self._evidence()
        if not evidence:
            return None, "请填写补交的归还证据内容"
        state.setdefault("待核申请", []).append({
            "申请人": ROLE_NIGHT,
            "证据": evidence,
            "受理状态": "待核",
            "下一处理人": ROLE_STORE,
        })
        state["凭据状态"] = CRED_PENDING
        state["实际保管责任"] = ROLE_NIGHT
        self._log(state, f"夜班补交归还证据（{evidence}），库房未实收，装备保持暂放")
        entry["status"] = S_TEMP
        entry["pending"] = True
        return entry, "夜班证据已补交，装备仍为暂放，等待库岗当面点收"

    # ── 归还详情页：核对当前谁能完成补签 ──
    def return_detail(self, entry_id: int) -> dict[str, Any] | None:
        entry = self.get_entry(entry_id)
        if entry is None:
            return None
        state = self._ensure_return_state(entry)
        valid_owner = self._find_valid_credential(str(entry.get("装备名称", "")))
        custodian = state.get("实际保管责任") or entry.get("保管人", "")
        claimants = {c.get("申请人") for c in state.get("待核申请", [])}
        # 双方都能发起待核；最终实物补签仅实际保管责任人可提交
        can_claim = [] if valid_owner is not None else [r for r in CLAIM_ROLES]
        can_supplement = [ROLE_NIGHT] if (valid_owner is None and not state.get("库房实收")) else []
        if valid_owner is not None:
            can_final = []
        elif state.get("库房实收") and state.get("接管回执"):
            can_final = [custodian]
        else:
            # 库房未实收：不存在可完成最终补签的角色，夜班只能先补交证据
            can_final = []
        return {
            "装备": entry.get("装备名称"),
            "装备状态": entry.get("status"),
            "凭据状态": state.get("凭据状态", CRED_NONE),
            "原领用人": state.get("原领用人"),
            "库房实收": bool(state.get("库房实收")),
            "接管回执": state.get("接管回执"),
            "实际保管责任": custodian,
            "可发起待核角色": can_claim,
            "已发起待核": sorted(r for r in claimants if r in CLAIM_ROLES),
            "可补交证据角色": can_supplement,
            "可完成补签角色": can_final,
            "待核申请": state.get("待核申请", []),
            "有效凭据": state.get("有效凭据"),
            "下一处理人": self._next_handler(state, valid_owner),
            "处理记录": state.get("处理记录", []),
        }

    @staticmethod
    def _next_handler(state: dict[str, Any], valid_owner: dict[str, Any] | None) -> str:
        if valid_owner is not None:
            return "流程结束"
        if state.get("库房实收"):
            return ROLE_STORE
        return f"{ROLE_NIGHT}/{ROLE_STORE}"

    def _create_entry(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
        missing = [f for f in self.REQUIRED_FIELDS if not str(values.get(f, "")).strip()]
        if missing:
            return None, missing
        rows = store.rows(self.MODULE)
        entry = {"id": max((int(row.get("id", 0)) for row in rows), default=0) + 1}
        entry.update({field: values.get(field) for field in self.LIST_FIELDS})
        entry["status"] = self.STATUS_ORDER[0]
        entry["pending"] = True
        entry["abnormal"] = False
        entry["归还凭据"] = {
            "凭据状态": CRED_NONE,
            "原领用人": values.get("保管人", ""),
            "实际保管责任": values.get("保管人", ""),
            "库房实收": False,
            "待核申请": [],
            "接管回执": None,
            "有效凭据": None,
            "处理记录": [],
        }
        rows.append(entry)
        return entry, []
