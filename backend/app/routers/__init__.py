"""业务路由汇总：所有模块共用一套资源路由，由领域服务完成分派。"""
from __future__ import annotations

from app.routers import resource, cross_module

# cross_module 含固定前缀 /api/cross，必须先于 resource 的 /api/{module}/{entry_id}
# 注册，否则 /api/cross/xxx 会被动态路径抢先匹配并在 entry_id 整数解析处报错。
ROUTERS = [cross_module, resource]
