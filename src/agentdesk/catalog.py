# -*- coding: utf-8 -*-
"""网页版 AI 站点目录（管理面真值）。

来源：pro5 `pro5_agent/adapters/catalog.py`（19 站点）——只搬**分类与地址**，
不 import pro5、不复制执行代码。`verified=True` 仅 DeepSeek：只有它有实测选择器；
其余站点是「已登记、通道未实测」，页面必须如实显示，不得当作可派发。

新增站点：在 SITES 里加一行；通道实现另立卡，不在此文件里写选择器。
"""
from __future__ import annotations

SITES = [
    {"id": "deepseek", "name": "DeepSeek", "url": "https://chat.deepseek.com",
     "verified": True, "note": "唯一实测站点：CDP 会话通道已接入"},
    {"id": "doubao", "name": "豆包", "url": "https://www.doubao.com",
     "verified": False, "note": "已登记；通用通道未实测"},
    {"id": "kimi", "name": "Kimi", "url": "https://www.kimi.com",
     "verified": False, "note": "已登记；旧域名 kimi.moonshot.cn 已 301"},
    {"id": "metaso", "name": "秘塔", "url": "https://metaso.cn",
     "verified": False, "note": "已登记；通用通道未实测"},
    {"id": "tongyi", "name": "通义千问", "url": "https://www.qianwen.com",
     "verified": False, "note": "已登记；qianwen.aliyun.com 是营销页，勿用"},
    {"id": "xinghuo", "name": "讯飞星火", "url": "https://xinghuo.xfyun.cn/desk",
     "verified": False, "note": "已登记；登录后工作区在 /desk"},
    {"id": "yiyan", "name": "文心一言", "url": "https://wenxin.baidu.com",
     "verified": False, "note": "已登记；yiyan.baidu.com 已跳转"},
    {"id": "yuanbao", "name": "腾讯元宝", "url": "https://yuanbao.tencent.com",
     "verified": False, "note": "已登记；答案在 .yb-layout__content 容器内"},
    {"id": "ai360", "name": "360 智脑", "url": "https://chat.360.com",
     "verified": False, "note": "已登记；ai.360.com 是门户"},
    {"id": "zhipu", "name": "智谱清言", "url": "https://chatglm.cn",
     "verified": False, "note": "已登记；实测落在 alltoolsdetail"},
    {"id": "hunyuan", "name": "腾讯混元", "url": "https://aistudio.tencent.com/chat",
     "verified": False, "note": "已登记；旧域名已迁 AI Studio"},
    {"id": "sensetime", "name": "商汤商量", "url": "https://chat.sensetime.com",
     "verified": False, "note": "已登记；通用通道未实测"},
    {"id": "minimax", "name": "MiniMax 海螺", "url": "https://hailuoai.com",
     "verified": False, "note": "已登记；落在海螺视频，通用对话入口待确认"},
    {"id": "stepfun", "name": "阶跃跃问", "url": "https://www.yuewen.cn",
     "verified": False, "note": "已登记；www 域名 + SSL 隐私错误，页面未加载"},
    {"id": "baichuan", "name": "百川智能", "url": "https://yi.baichuan-ai.com",
     "verified": False, "note": "已登记；落在百小医（医疗向），非通用对话"},
    {"id": "yi", "name": "零一万物", "url": "https://www.wanzhi01.com",
     "verified": False, "note": "已登记；对话产品是「万知」"},
    {"id": "tiangong", "name": "昆仑天工", "url": "https://www.tiangong.cn",
     "verified": False, "note": "已登记；落在官网首页，对话入口待确认"},
    {"id": "nami", "name": "纳米 AI", "url": "https://work.n.cn",
     "verified": False, "note": "已登记；与 360 智脑同源，仅作补充视角"},
    {"id": "webbuddy", "name": "WebBuddy", "url": "https://www.workbuddy.cn/app",
     "verified": False, "note": "WorkBuddy 官方网页版；2026-11-17 已真发 3 轮并归档（证据 verified），发送用 insertText+Enter，见 PAT-13。verified=False 沿用目录约定：仅 DeepSeek 标 True"},
    {"id": "custom", "name": "自定义站点", "url": "",
     "verified": False, "note": "URL 由用户在管理台填写"},
]

BY_ID = {s["id"]: s for s in SITES}


def get(site_id: str) -> dict:
    return BY_ID.get(str(site_id or ""), {})


def all_sites() -> list:
    return [dict(s) for s in SITES]


def verified_ids() -> list:
    return [s["id"] for s in SITES if s["verified"]]
