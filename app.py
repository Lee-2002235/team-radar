#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""私人资讯雷达 · Python 后端（Flask）

对外提供 4 个接口：
    GET /api/news        今日热点新闻（5~10 条）
    GET /api/night_read  夜读推荐（跳转搜狗微信搜索）
    GET /api/bilibili    B 站 UP 主最新视频
    GET /api/all         一次性返回以上全部数据

运行方式：
    pip install -r requirements.txt
    python app.py

所有接口都返回 JSON，并且带有 ok 字段；即使上游抓取失败也不会抛 500，
前端可以按 ok 判断是否使用兜底数据。
"""

from __future__ import annotations

import hashlib
import html
import json
import os
import random
import re
import sys
import threading
import time
import urllib.parse
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

import requests
from flask import Flask, jsonify, request, send_from_directory

# ---------------------------------------------------------------------------
# 基础配置
# ---------------------------------------------------------------------------

BASE_DIR = Path(__file__).resolve().parent
CONFIG_PATH = BASE_DIR / "config.json"
LOCAL_CONFIG_PATH = BASE_DIR / "config.local.json"  # 本机私密配置，已被 .gitignore 忽略
NIGHT_POOL_PATH = BASE_DIR / "night_read.json"
TEAM_PATH = BASE_DIR / "team_members.json"

CST = timezone(timedelta(hours=8))  # 北京时间
UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
)

DEFAULT_CONFIG = {
    "host": "127.0.0.1",
    "port": 5000,
    "cache_ttl": 600,
    "bilibili_cookie": "",
    "ups": [
        {"name": "小潮院长", "uid": 5970160},
        {"name": "高斯Goh", "uid": 3913194},
        {"name": "杜海皇", "uid": 178029850},
    ],
}


def now_cst() -> datetime:
    return datetime.now(CST)


def now_str() -> str:
    return now_cst().strftime("%Y-%m-%d %H:%M:%S")


def today_str() -> str:
    return now_cst().strftime("%Y-%m-%d")


def mmdd() -> str:
    return now_cst().strftime("%m-%d")


def load_config() -> dict:
    cfg = json.loads(json.dumps(DEFAULT_CONFIG))
    for path in (CONFIG_PATH, LOCAL_CONFIG_PATH):
        if not path.exists():
            continue
        try:
            data = json.loads(path.read_text(encoding="utf-8-sig"))
            if isinstance(data, dict):
                cfg.update(data)
        except Exception as exc:  # 配置写错不应该阻止服务启动
            print(f"[warn] {path.name} 读取失败，跳过：{exc}")

    if os.getenv("RADAR_PORT"):
        cfg["port"] = os.getenv("RADAR_PORT")
    if os.getenv("BILI_COOKIE"):
        cfg["bilibili_cookie"] = os.getenv("BILI_COOKIE")

    ups = [x for x in cfg.get("ups") or [] if isinstance(x, dict) and x.get("uid")]
    cfg["ups"] = ups or DEFAULT_CONFIG["ups"]
    try:
        cfg["cache_ttl"] = max(0, int(cfg.get("cache_ttl", 600)))
    except (TypeError, ValueError):
        cfg["cache_ttl"] = 600
    try:
        cfg["port"] = int(cfg.get("port", 5000))
    except (TypeError, ValueError):
        cfg["port"] = 5000
    return cfg


CONFIG = load_config()

# 小潮Team 七位成员（mid 是 B 站 UID，room 是直播间号）
DEFAULT_TEAM = [
    {"key": "xiaochao", "name": "小潮院长", "mid": 5970160, "room": 941330},
    {"key": "gaosi", "name": "高斯Goh", "mid": 3913194, "room": 8559766},
    {"key": "haihuang", "name": "杜海皇", "mid": 178029850, "room": 9090802},
    {"key": "xiaoao", "name": "小傲想睡觉", "mid": 446430908, "room": 1987062407},
    {"key": "xiaoyang", "name": "小杨Johnson", "mid": 3178005, "room": 5422028},
    {"key": "xiaokan", "name": "小砍丶", "mid": 3946987, "room": 126637},
    {"key": "pangdi", "name": "Q胖迪Q", "mid": 244235700, "room": 7297301},
]


def load_team() -> list[dict]:
    if TEAM_PATH.exists():
        try:
            data = json.loads(TEAM_PATH.read_text(encoding="utf-8-sig"))
            team = [x for x in data if isinstance(x, dict) and x.get("mid")]
            if team:
                return team
        except Exception as exc:
            print(f"[warn] team_members.json 读取失败：{exc}")
    return [dict(item) for item in DEFAULT_TEAM]


# ---------------------------------------------------------------------------
# 简易 TTL 缓存（带过期兜底：上游挂了还能返回上一次的数据）
# ---------------------------------------------------------------------------

class TTLCache:
    def __init__(self) -> None:
        self._rows: dict[str, tuple[float, dict]] = {}
        self._lock = threading.Lock()

    def get(self, key: str, ttl: float, allow_stale: bool = False):
        now = time.time()
        with self._lock:
            row = self._rows.get(key)
            if not row:
                return None
            created, value = row
            age = now - created
            if age <= ttl:
                return value
            if allow_stale and age <= 86400:  # 最多兜底 24 小时前的数据
                stale = dict(value)
                stale["stale"] = True
                stale["cached_age"] = int(age)
                return stale
        return None

    def set(self, key: str, value: dict) -> None:
        with self._lock:
            self._rows[key] = (time.time(), value)


CACHE = TTLCache()


def cached(key: str, builder, force: bool = False, ttl: float | None = None) -> dict:
    """先读缓存，失败时回退到旧缓存；无论怎样都不抛异常给 Flask。"""
    ttl = CONFIG.get("cache_ttl", 600) if ttl is None else ttl
    if not force:
        hit = CACHE.get(key, ttl)
        if hit is not None:
            return hit
    try:
        value = builder()
    except Exception as exc:
        stale = CACHE.get(key, 0, allow_stale=True)
        if stale is not None:
            return stale
        return {"ok": False, "items": [], "error": str(exc), "updated_at": now_str()}

    if value.get("ok"):
        CACHE.set(key, value)
        return value

    stale = CACHE.get(key, 0, allow_stale=True)
    return stale if stale is not None else value


# ---------------------------------------------------------------------------
# 通用小工具
# ---------------------------------------------------------------------------

def clean_text(value) -> str:
    text = html.unescape(str(value or ""))
    text = re.sub(r"<[^>]+>", "", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text


def http_get(url: str, timeout: int = 12, **kwargs) -> requests.Response:
    headers = {
        "User-Agent": UA,
        "Accept": "application/json, text/plain, */*",
        "Accept-Language": "zh-CN,zh;q=0.9",
        "Referer": "https://www.bilibili.com/",
    }
    headers.update(kwargs.pop("headers", {}))
    resp = requests.get(url, headers=headers, timeout=timeout, **kwargs)
    resp.raise_for_status()
    return resp


def human_count(value) -> str:
    try:
        number = int(value)
    except (TypeError, ValueError):
        return ""
    if number >= 100_000_000:
        return f"{number / 100_000_000:.1f}亿"
    if number >= 10_000:
        return f"{number / 10_000:.1f}万"
    return str(number)


def fix_url(url: str) -> str:
    url = str(url or "").strip()
    if url.startswith("//"):
        return "https:" + url
    if url.startswith("http://"):
        return "https://" + url[len("http://"):]
    return url


# ---------------------------------------------------------------------------
# 一、今日要闻：60s API 优先，百度新闻首页兜底
# ---------------------------------------------------------------------------

def _news_item(title: str, source: str, url: str, desc: str | None = None) -> dict:
    return {
        "t": title,
        "s": source,
        "u": url,
        "time": mmdd(),
        "d": desc or f"来源：{source} · {mmdd()} 更新 · 点击标题查看相关报道",
    }


def _search_url(title: str) -> str:
    return "https://www.baidu.com/s?wd=" + urllib.parse.quote(title, safe="")


def _news_from_60s() -> list[dict]:
    """60s API：每天 15 条左右的简报，纯文本，稳定且无需鉴权。"""
    resp = http_get("https://60s.viki.moe/v2/60s", timeout=10)
    payload = resp.json()
    if payload.get("code") not in (0, 200):
        raise RuntimeError(f"60s 接口返回 code={payload.get('code')}")

    news = (payload.get("data") or {}).get("news") or []
    items: list[dict] = []
    seen: set[str] = set()
    for raw in news:
        title = re.sub(r"^\s*\d+[\.、．\)）]\s*", "", clean_text(raw))
        if len(title) < 6 or title in seen:
            continue
        seen.add(title)
        items.append(_news_item(title, "今日热点", _search_url(title)))
        if len(items) >= 10:
            break
    if not items:
        raise RuntimeError("60s 接口没有解析到新闻")
    return items


SKIP_WORDS = (
    "辟谣", "举报", "侵权", "关于百度", "帮助中心", "登录", "返回顶部",
    "百度新闻", "意见反馈", "下载客户端", "广告", "更多", "首页", "新闻",
)


def _news_from_baidu() -> list[dict]:
    """百度新闻首页直链抓取，作为备用源，能拿到真实文章 URL。"""
    resp = http_get("https://news.baidu.com", timeout=10)
    resp.encoding = resp.apparent_encoding or "utf-8"
    page = resp.text

    links = re.findall(r'<a[^>]+href="(https?://[^"]+)"[^>]*>(.*?)</a>', page, re.S)
    items: list[dict] = []
    seen: set[str] = set()
    for url, raw in links:
        title = clean_text(raw)
        if not (8 <= len(title) <= 70):
            continue
        if any(word in title for word in SKIP_WORDS):
            continue
        if title in seen:
            continue
        seen.add(title)

        source = "今日热点"
        if "people.com" in url or "peopleapp" in url:
            source = "人民日报"
        elif "cctv" in url or "news.cn" in url or "xinhuanet" in url:
            source = "央视/新华社"
        elif "baijiahao" in url:
            source = "百度资讯"
        elif "mp.weixin.qq.com" in url:
            source = "微信公众号"

        items.append(_news_item(title, source, url))
        if len(items) >= 10:
            break

    if len(items) < 5:
        raise RuntimeError(f"百度新闻只解析到 {len(items)} 条")
    return items


def build_news() -> dict:
    problems: list[str] = []
    for name, fetcher in (("60s", _news_from_60s), ("baidu", _news_from_baidu)):
        try:
            items = fetcher()
        except Exception as exc:
            problems.append(f"{name}: {exc}")
            continue
        if len(items) >= 5:
            return {
                "ok": True,
                "source": name,
                "date": today_str(),
                "updated_at": now_str(),
                "items": items[:10],
            }
        problems.append(f"{name}: 只拿到 {len(items)} 条")

    return {
        "ok": False,
        "source": None,
        "date": today_str(),
        "updated_at": now_str(),
        "items": [],
        "error": " | ".join(problems) or "没有可用数据源",
    }


def get_news(force: bool = False) -> dict:
    return cached("news", build_news, force)


# ---------------------------------------------------------------------------
# 二、夜读推荐：本地精选池按日期轮换，统一跳转搜狗微信搜索
# ---------------------------------------------------------------------------

FALLBACK_NIGHT_POOL = [
    {"title": "你的自律，终将美好", "tag": "自律"},
    {"title": "把日子过成自己喜欢的样子", "tag": "生活"},
    {"title": "沉淀自己，是最好的升华", "tag": "成长"},
]


def load_night_pool() -> list[dict]:
    if NIGHT_POOL_PATH.exists():
        try:
            data = json.loads(NIGHT_POOL_PATH.read_text(encoding="utf-8-sig"))
            pool = [
                {"title": clean_text(x.get("title")), "tag": clean_text(x.get("tag") or "夜读")}
                for x in data
                if isinstance(x, dict) and x.get("title")
            ]
            if pool:
                return pool
        except Exception as exc:
            print(f"[warn] night_read.json 读取失败：{exc}")
    return FALLBACK_NIGHT_POOL


def build_night_read(count: int = 3) -> dict:
    pool = load_night_pool()
    rnd = random.Random(int(now_cst().strftime("%Y%m%d")))  # 同一天结果固定
    picked = rnd.sample(pool, min(count, len(pool)))

    items = []
    for entry in picked:
        title = entry["title"]
        tag = entry.get("tag") or "夜读"
        items.append({
            "t": title,
            "s": "夜读",
            "u": "https://weixin.sogou.com/weixin?type=2&query=" + urllib.parse.quote(title, safe=""),
            "time": mmdd(),
            "d": f"{tag} · 点击跳转搜狗微信搜索，阅读「{title}」相关文章",
        })

    return {
        "ok": True,
        "date": today_str(),
        "updated_at": now_str(),
        "items": items,
    }


# ---------------------------------------------------------------------------
# 三、B 站最新视频：WBI 签名 + buvid 指纹，动态接口兜底
# ---------------------------------------------------------------------------

# B 站 WBI 混淆表（公开算法）
MIXIN_KEY_ENC_TAB = [
    46, 47, 18, 2, 53, 8, 23, 32, 15, 50, 10, 31, 58, 3, 45, 35, 27, 43, 5, 49,
    33, 9, 42, 19, 29, 28, 14, 39, 12, 38, 41, 13, 37, 48, 7, 16, 24, 55, 40,
    61, 26, 17, 0, 1, 60, 51, 30, 4, 22, 25, 54, 21, 56, 59, 6, 63, 57, 62, 11,
    36, 20, 34, 44, 52,
]

SPI_URL = "https://api.bilibili.com/x/frontend/finger/spi"
NAV_URL = "https://api.bilibili.com/x/web-interface/nav"

# B 站 Android 客户端公开 appkey（社区通用），用于 app 端投稿列表接口
APP_KEY = "1d8b6e7d45233436"
APP_SECRET = "560c52ccd288fed045859ed18bffd973"
APP_UA = (
    "Mozilla/5.0 BiliDroid/7.38.0 (bbcallen@gmail.com) os/android "
    "model/M2012K11AC mobi_app/android build/7380300 channel/master "
    "innerVer/7380300 osVer/12 network/2"
)


class BilibiliClient:
    """负责拿 buvid3/buvid4、刷新 WBI 密钥、签名请求、解析视频。"""

    def __init__(self, cookie: str = "") -> None:
        self.user_cookie = (cookie or "").strip()
        self.base_cookie = ""
        self.wbi_key = ""
        self.wbi_at = 0.0
        self.session = requests.Session()
        self.session.headers.update({
            "User-Agent": UA,
            "Accept": "application/json, text/plain, */*",
            "Accept-Language": "zh-CN,zh;q=0.9",
            "Origin": "https://space.bilibili.com",
            "Referer": "https://www.bilibili.com/",
        })

    # -- cookie / 密钥 ---------------------------------------------------
    def _ensure_cookie(self) -> None:
        if self.base_cookie:
            return
        parts = [self.user_cookie] if self.user_cookie else []
        try:
            data = self.session.get(SPI_URL, timeout=10).json().get("data") or {}
            if data.get("b_3"):
                parts.append(f"buvid3={data['b_3']}")
            if data.get("b_4"):
                parts.append(f"buvid4={data['b_4']}")
        except Exception as exc:
            print(f"[bili] 获取 buvid 失败：{exc}")
        parts.append(f"b_nut={int(time.time())}")
        parts.append(f"_uuid={str(uuid.uuid4()).upper()}infoc")
        self.base_cookie = "; ".join(part for part in parts if part)
        if self.base_cookie:
            self.session.headers["Cookie"] = self.base_cookie

    def _refresh_wbi(self) -> None:
        resp = self.session.get(NAV_URL, headers={"Referer": "https://www.bilibili.com/"}, timeout=10)
        payload = resp.json()
        wbi = (payload.get("data") or {}).get("wbi_img") or {}
        img = (wbi.get("img_url") or "").rsplit("/", 1)[-1].split(".")[0]
        sub = (wbi.get("sub_url") or "").rsplit("/", 1)[-1].split(".")[0]
        if not img or not sub:
            raise RuntimeError(f"获取 WBI 密钥失败（nav code={payload.get('code')}）")
        raw = img + sub
        self.wbi_key = "".join(raw[i] for i in MIXIN_KEY_ENC_TAB)[:32]
        self.wbi_at = time.time()

    def _signed_query(self, params: dict) -> str:
        data = {
            key: "".join(ch for ch in str(value) if ch not in "!'()*")
            for key, value in params.items()
        }
        data["wts"] = str(int(time.time()))
        query = urllib.parse.urlencode(sorted(data.items()))
        data["w_rid"] = hashlib.md5((query + self.wbi_key).encode()).hexdigest()
        return urllib.parse.urlencode(sorted(data.items()))

    def _app_signed_query(self, params: dict) -> str:
        data = {key: str(value) for key, value in params.items()}
        data["appkey"] = APP_KEY
        data["ts"] = str(int(time.time()))
        query = urllib.parse.urlencode(sorted(data.items()))
        data["sign"] = hashlib.md5((query + APP_SECRET).encode()).hexdigest()
        return urllib.parse.urlencode(sorted(data.items()))

    # -- 主路径：Android 客户端投稿接口（无需 WBI，风控最松） --------------
    def _app_items(self, uid: int, limit: int = 1) -> list[dict]:
        params = {
            "vmid": str(uid),
            "ps": str(max(1, min(limit, 20))),
            "pn": "1",
            "order": "pubdate",
            "mobi_app": "android",
            "platform": "android",
            "build": "7380300",
        }
        url = "https://app.bilibili.com/x/v2/space/archive?" + self._app_signed_query(params)
        resp = self.session.get(
            url,
            headers={"User-Agent": APP_UA, "Referer": "https://app.bilibili.com/"},
            timeout=12,
        )
        resp.raise_for_status()
        payload = resp.json()
        if payload.get("code") != 0:
            raise RuntimeError(f"app 接口 code={payload.get('code')} {payload.get('message', '')}")
        items = (payload.get("data") or {}).get("item") or []
        if not items:
            raise RuntimeError("app 接口没有返回视频")
        return items

    def app_videos(self, uid: int, limit: int = 4) -> list[dict]:
        """给前端视频 Tab 用：返回最近 limit 条投稿的轻量字段。"""
        videos: list[dict] = []
        for video in self._app_items(uid, limit):
            bvid = video.get("bvid")
            if not bvid:
                continue
            try:
                duration = int(video.get("duration") or 0)
            except (TypeError, ValueError):
                duration = 0
            try:
                pubdate = int(video.get("ctime") or video.get("pubdate") or 0)
            except (TypeError, ValueError):
                pubdate = 0

            videos.append({
                "bvid": bvid,
                "title": clean_text(video.get("title")),
                "cover": fix_url(video.get("cover")),
                "pubdate": pubdate,
                "play": int(video.get("play") or 0),
                "duration": f"{duration // 60}:{duration % 60:02d}" if duration > 0 else "",
            })

        if not videos:
            raise RuntimeError("app 接口没有解析到视频")
        return videos

    def _latest_from_app(self, uid: int, name: str) -> dict:
        video = self.app_videos(uid, 1)[0]
        timestamp = video["pubdate"]
        time_text = (
            datetime.fromtimestamp(timestamp, CST).strftime("%m-%d %H:%M")
            if timestamp > 0 else mmdd()
        )

        desc_bits = []
        if video["play"] is not None:
            desc_bits.append("播放 " + human_count(video["play"]))
        if video["duration"]:
            desc_bits.append("时长 " + video["duration"])
        desc_bits.append(time_text + " 发布")

        return {
            "name": name,
            "uid": uid,
            "title": video["title"],
            "url": f"https://www.bilibili.com/video/{video['bvid']}",
            "cover": video["cover"],
            "time": time_text,
            "d": " · ".join(desc_bits),
            "play": video["play"],
            "source": "app",
        }

    # -- 主路径：空间投稿列表 ---------------------------------------------
    def _latest_from_space(self, uid: int, name: str) -> dict:
        self._ensure_cookie()
        if not self.wbi_key or time.time() - self.wbi_at > 3600:
            self._refresh_wbi()

        params = {
            "mid": str(uid),
            "ps": "1",
            "pn": "1",
            "order": "pubdate",
            "platform": "web",
            "web_location": "1550101",
            "order_avoided": "true",
            # 这三个参数是 B 站前端真实会带的，缺失时更容易触发 412
            "dm_img_list": "[]",
            "dm_img_str": "V2ViR0wgMS4wIChPcGVuR0wgRVMgMi4wIENocm9taXVtKQ",
            "dm_cover_img_str": (
                "QU5HTEUgKEludGVsLCBJbnRlbChSKSBVSEQgR3JhcGhpY3MgNjMwICgweDAwMDAzRTlCKSBEaXJl"
                "Y3QzRDExIHZzXzVfMCBwc181XzAsIEQzRDExKUdvb2dsZSBJbmMuIChJbnRlbC"
            ),
            "dm_img_inter": '{"ds":[],"wh":[0,0,0],"of":[0,0,0]}',
        }
        url = "https://api.bilibili.com/x/space/wbi/arc/search?" + self._signed_query(params)

        last_error = ""
        for attempt in range(2):
            try:
                resp = self.session.get(
                    url,
                    headers={"Referer": f"https://space.bilibili.com/{uid}/video"},
                    timeout=12,
                )
            except requests.RequestException as exc:
                last_error = f"网络异常：{exc}"
                time.sleep(1.2)
                continue

            if resp.status_code == 412:
                # 412 是 WAF 直接拦截，重试只会加重风控，直接走动态兜底
                last_error = "B站风控 412"
                break

            try:
                payload = resp.json()
            except ValueError:
                last_error = f"B站返回了非 JSON（HTTP {resp.status_code}）"
                continue

            code = payload.get("code")
            if code == 0:
                return self._parse_space(payload, uid, name)
            last_error = f"B站接口 code={code} {payload.get('message', '')}".strip()
            if code in (-352, -403, -799):
                self._refresh_wbi()
                time.sleep(2.0)
                continue
            break

        raise RuntimeError(last_error or "B站接口请求失败")

    def _parse_space(self, payload: dict, uid: int, name: str) -> dict:
        vlist = (((payload.get("data") or {}).get("list") or {}).get("vlist")) or []
        if not vlist:
            raise RuntimeError("该 UP 主暂无公开视频")
        video = vlist[0]
        bvid = video.get("bvid")
        if not bvid:
            raise RuntimeError("B站返回数据缺少 bvid")

        created = video.get("created") or video.get("pubdate")
        try:
            timestamp = int(created)
        except (TypeError, ValueError):
            timestamp = 0
        time_text = (
            datetime.fromtimestamp(timestamp, CST).strftime("%m-%d %H:%M")
            if timestamp > 0 else mmdd()
        )

        desc_bits = []
        if video.get("play") is not None:
            desc_bits.append("播放 " + human_count(video.get("play")))
        if video.get("length"):
            desc_bits.append("时长 " + clean_text(video.get("length")))
        desc_bits.append(time_text + " 发布")

        return {
            "name": name,
            "uid": uid,
            "title": clean_text(video.get("title")),
            "url": f"https://www.bilibili.com/video/{bvid}",
            "cover": fix_url(video.get("pic")),
            "time": time_text,
            "d": " · ".join(desc_bits),
            "play": video.get("play"),
            "source": "space",
        }

    # -- 兜底路径：动态列表 -----------------------------------------------
    def _latest_from_dynamic(self, uid: int, name: str) -> dict:
        url = f"https://api.bilibili.com/x/polymer/web-dynamic/v1/feed/space?host_mid={uid}"
        resp = self.session.get(
            url,
            headers={"Referer": f"https://space.bilibili.com/{uid}/dynamic"},
            timeout=12,
        )
        resp.raise_for_status()
        payload = resp.json()
        if payload.get("code") != 0:
            raise RuntimeError(f"动态接口 code={payload.get('code')} {payload.get('message', '')}")

        for item in ((payload.get("data") or {}).get("items") or []):
            if item.get("type") != "DYNAMIC_TYPE_AV":
                continue
            modules = item.get("modules") or {}
            major = (modules.get("module_dynamic") or {}).get("major") or {}
            archive = major.get("archive") or {}
            bvid = archive.get("bvid")
            if not bvid:
                continue

            author = modules.get("module_author") or {}
            pub_ts = author.get("pub_ts")
            try:
                pub_ts = int(pub_ts)
            except (TypeError, ValueError):
                pub_ts = 0
            time_text = (
                datetime.fromtimestamp(pub_ts, CST).strftime("%m-%d %H:%M")
                if pub_ts > 0 else (clean_text(author.get("pub_time")) or mmdd())
            )
            stat = archive.get("stat") or {}
            desc_bits = []
            if stat.get("play") is not None:
                desc_bits.append("播放 " + human_count(stat.get("play")))
            desc_bits.append(time_text + " 发布")

            return {
                "name": name,
                "uid": uid,
                "title": clean_text(archive.get("title")),
                "url": f"https://www.bilibili.com/video/{bvid}",
                "cover": fix_url(archive.get("cover")),
                "time": time_text,
                "d": " · ".join(desc_bits),
                "play": stat.get("play"),
                "source": "dynamic",
            }

        raise RuntimeError("动态列表中未找到视频动态")

    def latest_video(self, uid: int, name: str) -> dict:
        problems: list[str] = []
        for label, fetcher in (("app", self._latest_from_app), ("space", self._latest_from_space)):
            try:
                return fetcher(uid, name)
            except Exception as exc:
                problems.append(f"{label} 接口：{exc}")
        time.sleep(0.6)  # 给风控一点缓冲，再走动态兜底
        try:
            return self._latest_from_dynamic(uid, name)
        except Exception as exc:
            problems.append(f"动态接口：{exc}")
        raise RuntimeError("；".join(problems))


_bili_client: BilibiliClient | None = None
_bili_client_lock = threading.Lock()
_bili_fetch_lock = threading.Lock()
_bili_fail_cache: dict[int, tuple[float, str]] = {}


def get_bili_client() -> BilibiliClient:
    global _bili_client
    with _bili_client_lock:
        if _bili_client is None:
            _bili_client = BilibiliClient(CONFIG.get("bilibili_cookie", ""))
    return _bili_client


def build_bilibili(force: bool = False) -> dict:
    client = get_bili_client()
    items: list[dict] = []
    errors: dict[str, str] = {}
    ttl = CONFIG.get("cache_ttl", 600)

    with _bili_fetch_lock:  # 顺序请求，避免并发触发风控
        for up in CONFIG["ups"]:
            uid = int(up["uid"])
            name = str(up.get("name") or uid)
            key = f"bili:{uid}"

            # 成功的结果按 UP 主单独缓存：刷新时只重试失败的那一位
            if not force:
                cached_item = CACHE.get(key, ttl)
                if cached_item is not None:
                    items.append(cached_item)
                    continue

                failed = _bili_fail_cache.get(uid)
                if failed and time.time() - failed[0] < 90:
                    errors[name] = failed[1]
                    continue

            try:
                item = client.latest_video(uid, name)
            except Exception as exc:
                message = str(exc)
                errors[name] = message
                _bili_fail_cache[uid] = (time.time(), message)
                continue

            _bili_fail_cache.pop(uid, None)
            CACHE.set(key, item)
            items.append(item)
            time.sleep(0.8)

    payload = {
        "ok": bool(items),
        "updated_at": now_str(),
        "items": items,
        "errors": errors,
    }
    if not items:
        payload["hint"] = (
            "B站可能触发了风控。可以稍等几分钟再点一次刷新；"
            "或在 config.json 的 bilibili_cookie 中填入浏览器 Cookie（含 SESSDATA）后重启服务。"
        )
    return payload


def get_bilibili(force: bool = False) -> dict:
    return build_bilibili(force)


# ---------------------------------------------------------------------------
# 四、小潮Team：直播状态 + 最近投稿（手账雷达）
# ---------------------------------------------------------------------------

LIVE_BATCH_URL = "https://api.live.bilibili.com/room/v1/Room/get_status_info_by_uids"
LIVE_ROOM_URL = "https://api.live.bilibili.com/room/v1/Room/get_info"


def _live_row_for(member: dict) -> dict:
    room = member.get("room")
    if not room:
        return {}
    resp = http_get(
        LIVE_ROOM_URL,
        params={"room_id": room},
        headers={"Referer": "https://live.bilibili.com/"},
        timeout=10,
    )
    payload = resp.json()
    if payload.get("code") != 0:
        raise RuntimeError(f"直播间 {room} code={payload.get('code')} {payload.get('msg', '')}")
    return payload.get("data") or {}


def _live_item(member: dict, row: dict) -> dict:
    try:
        status = int(row.get("live_status") or 0)
    except (TypeError, ValueError):
        status = 0

    room = row.get("room_id") or member.get("room") or 0
    cover = row.get("cover_from_user") or row.get("user_cover") or row.get("keyframe") or ""
    return {
        "key": member.get("key") or str(member.get("mid")),
        "name": member.get("name") or row.get("uname") or "",
        "mid": int(member.get("mid") or 0),
        "room": int(room or 0),
        "live_status": status,
        "live": status == 1,
        "title": clean_text(row.get("title")),
        "online": int(row.get("online") or 0),
        "area": clean_text(row.get("area_v2_name") or row.get("area_name")),
        "cover": fix_url(cover),
        "face": fix_url(row.get("face")),
        "live_time": row.get("live_time") if status == 1 else "",
        "url": f"https://live.bilibili.com/{room}" if room else "",
    }


def build_live_status() -> dict:
    members = load_team()
    rows: dict = {}
    errors: dict[str, str] = {}

    # 一次请求查 7 个人，失败时逐个直播间兜底
    try:
        params = [("uids[]", str(member["mid"])) for member in members]
        resp = http_get(
            LIVE_BATCH_URL,
            params=params,
            headers={"Referer": "https://live.bilibili.com/"},
            timeout=12,
        )
        payload = resp.json()
        if payload.get("code") == 0:
            rows = payload.get("data") or {}
        else:
            errors["batch"] = f"批量接口 code={payload.get('code')} {payload.get('msg', '')}"
    except Exception as exc:
        errors["batch"] = str(exc)

    items = []
    for member in members:
        name = str(member.get("name") or member.get("mid"))
        row = rows.get(str(member["mid"])) or rows.get(member["mid"]) or {}
        if not row:
            try:
                row = _live_row_for(member)
            except Exception as exc:
                errors[name] = str(exc)

        item = _live_item(member, row)
        if not row:
            item["live_status"] = -1
            item["live"] = False
            item["error"] = errors.get(name, "没有返回该成员状态")
        items.append(item)

    live_count = sum(1 for item in items if item["live_status"] == 1)
    return {
        "ok": any(item["live_status"] >= 0 for item in items),
        "updated_at": now_str(),
        "live_count": live_count,
        "items": items,
        "errors": errors,
    }


def get_live_status(force: bool = False) -> dict:
    # 开播状态变化快，缓存只留 30 秒；前端 60 秒轮询一次
    return cached("live_status", build_live_status, force, ttl=30)


_video_fail_cache: dict[int, tuple[float, str]] = {}


def build_latest_videos(limit: int = 4, force: bool = False) -> dict:
    members = load_team()
    client = get_bili_client()
    items: list[dict] = []
    errors: dict[str, str] = {}
    ttl = CONFIG.get("cache_ttl", 600)

    for member in members:
        mid = int(member["mid"])
        name = str(member.get("name") or mid)
        key = f"videos:{mid}:{limit}"

        if not force:
            videos = CACHE.get(key, ttl)
            if videos is not None:
                items.append({"key": member.get("key"), "name": name, "mid": mid, "videos": videos})
                continue

            failed = _video_fail_cache.get(mid)
            if failed and time.time() - failed[0] < 90:
                errors[name] = failed[1]
                items.append({
                    "key": member.get("key"), "name": name, "mid": mid,
                    "videos": [], "error": failed[1],
                })
                continue

        try:
            videos = client.app_videos(mid, limit)
        except Exception as exc:
            message = str(exc)
            errors[name] = message
            _video_fail_cache[mid] = (time.time(), message)
            items.append({
                "key": member.get("key"), "name": name, "mid": mid,
                "videos": [], "error": message,
            })
            continue

        _video_fail_cache.pop(mid, None)
        CACHE.set(key, videos)
        items.append({"key": member.get("key"), "name": name, "mid": mid, "videos": videos})
        time.sleep(0.6)

    return {
        "ok": any(item["videos"] for item in items),
        "updated_at": now_str(),
        "limit": limit,
        "items": items,
        "errors": errors,
    }


def get_latest_videos(limit: int = 4, force: bool = False) -> dict:
    return build_latest_videos(limit, force)


# ---------------------------------------------------------------------------
# Flask 应用
# ---------------------------------------------------------------------------

app = Flask(__name__)
try:
    app.json.ensure_ascii = False  # Flask 3.x：返回中文而不是 \uXXXX
except Exception:
    app.config["JSON_AS_ASCII"] = False


@app.after_request
def add_cors_headers(resp):
    resp.headers["Access-Control-Allow-Origin"] = "*"
    resp.headers["Access-Control-Allow-Methods"] = "GET, OPTIONS"
    resp.headers["Access-Control-Allow-Headers"] = "Content-Type"
    return resp


def _force_refresh() -> bool:
    return request.args.get("refresh", "").lower() in ("1", "true", "yes")


def _int_arg(name: str, default: int, low: int, high: int) -> int:
    try:
        value = int(request.args.get(name, default))
    except (TypeError, ValueError):
        value = default
    return max(low, min(high, value))


@app.get("/")
def index():
    return send_from_directory(str(BASE_DIR), "team-radar.html")


@app.get("/team")
def team_page():
    return send_from_directory(str(BASE_DIR), "team-radar.html")


@app.get("/api")
def api_index():
    return jsonify({
        "name": "小潮Team 手账雷达 API",
        "ok": True,
        "time": now_str(),
        "endpoints": {
            "/api/live_status": "7 位成员的开播状态（批量），可选 ?refresh=1",
            "/api/latest_videos": "7 位成员的最新投稿，可选 ?limit=4&refresh=1",
            "/api/news": "今日热点新闻，可选 ?limit=10&refresh=1",
            "/api/night_read": "夜读推荐，可选 ?count=3",
            "/api/bilibili": "B站 UP 主最新视频，可选 ?refresh=1",
            "/api/all": "一次性返回新闻/夜读/B站数据",
            "/api/health": "健康检查",
            "/": "小潮Team 手账雷达页面",
            "/demo": "资讯雷达演示页",
        },
    })


@app.get("/demo")
def demo_page():
    return send_from_directory(str(BASE_DIR), "demo.html")


@app.get("/api/health")
def health():
    return jsonify({"ok": True, "time": now_str(), "python": sys.version.split()[0]})


@app.get("/api/news")
def api_news():
    payload = dict(get_news(_force_refresh()))
    payload["items"] = (payload.get("items") or [])[: _int_arg("limit", 10, 1, 20)]
    return jsonify(payload)


@app.get("/api/night_read")
def api_night_read():
    return jsonify(build_night_read(_int_arg("count", 3, 1, 6)))


@app.get("/api/bilibili")
def api_bilibili():
    return jsonify(get_bilibili(_force_refresh()))


@app.get("/api/live_status")
def api_live_status():
    return jsonify(get_live_status(_force_refresh()))


@app.get("/api/latest_videos")
def api_latest_videos():
    return jsonify(get_latest_videos(_int_arg("limit", 4, 1, 10), _force_refresh()))


@app.get("/api/all")
def api_all():
    force = _force_refresh()
    return jsonify({
        "ok": True,
        "updated_at": now_str(),
        "news": get_news(force),
        "night_read": build_night_read(),
        "bilibili": get_bilibili(force),
    })


if __name__ == "__main__":
    host = os.getenv("RADAR_HOST") or (
        "0.0.0.0" if os.getenv("PORT") else str(CONFIG.get("host") or "127.0.0.1")
    )
    port = int(os.getenv("PORT") or CONFIG.get("port") or 5000)
    print("=" * 56)
    print(" 小潮Team 手账雷达 · 后端服务")
    print(f" 页面地址：http://127.0.0.1:{port}/")
    print(f" 开播状态：http://127.0.0.1:{port}/api/live_status")
    print(f" 最新投稿：http://127.0.0.1:{port}/api/latest_videos")
    print(f" 接口清单：http://127.0.0.1:{port}/api")
    print(" 按 Ctrl+C 停止服务")
    print("=" * 56)
    app.run(host=host, port=port, debug=False, threaded=True, use_reloader=False)
