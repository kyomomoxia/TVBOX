#!/usr/bin/env python3
"""
TVBox 源私有化加工厂 (input.txt -> assets/ + out.txt + status.md)
用法：把网上找到的新源（单条、多条、或整个 sites 数组）直接粘贴进 input.txt 保存，
GitHub Actions 会自动把里面的第三方 .py/.js/.jar/.json/.png 下载存进本仓库 assets/，
并把替换成国内 CDN 链接的成品输出到 out.txt，直接复制粘进你的 kyomomo.top JSON 即可。
"""
import copy
import hashlib
import json
import os
import re
import time
import urllib.parse
import urllib.request
from datetime import datetime, timezone, timedelta

REPO = os.environ.get("GITHUB_REPOSITORY", "kyomomoxia/TVBOX")
BRANCH = os.environ.get("GITHUB_REF_NAME", "main")
CDN_PREFIX = f"https://cdn.jsdmirror.com/gh/{REPO}@{BRANCH}/"

INPUT_FILE = "input.txt"
OUTPUT_FILE = "out.txt"
STATUS_FILE = "status.md"
ASSETS_DIR = "assets"
TIMEOUT = 15

HEADERS = {
    "User-Agent": "okhttp/4.12.0",
    "Accept": "*/*",
}


def strip_comments(text: str) -> str:
    """去掉行首或空白后的 // 注释，不误伤 http:// 和 https://"""
    lines = []
    for line in text.splitlines():
        cleaned = re.sub(r'(^|\s)//.*$', '', line)
        lines.append(cleaned)
    return "\n".join(lines)


def parse_input_sites(raw_text: str):
    """兼容粘贴单条 {...}、多条 {...},{...},、带 "sites": [...] 或完整 JSON"""
    text = strip_comments(raw_text).strip()
    if not text:
        return []

    # 去掉末尾多余逗号
    text = re.sub(r',\s*$', '', text)
    # 去掉对象或数组内部的尾逗号
    text = re.sub(r',\s*([\]}])', r'\1', text)

    # 情况 1: 直接粘贴了 "sites": [ ... ]
    if re.match(r'^"sites"\s*:', text):
        obj = json.loads("{" + text + "}")
        return obj.get("sites", [])

    # 情况 2: 完整 JSON 对象（含 "sites"）或单个站点对象
    try:
        obj = json.loads(text)
        if isinstance(obj, dict):
            if "sites" in obj and isinstance(obj["sites"], list):
                return obj["sites"]
            return [obj]
        if isinstance(obj, list):
            return obj
    except json.JSONDecodeError:
        pass

    # 情况 3: 粘贴了多条用逗号分隔的 {...}, {...}（没有外层中括号）
    wrapped = "[" + text + "]"
    wrapped = re.sub(r',\s*([\]}])', r'\1', wrapped)
    obj = json.loads(wrapped)
    if isinstance(obj, list):
        return obj
    raise ValueError("无法识别 input.txt 中的 JSON 格式，请检查括号或引号是否成对。")


def safe_url(url: str) -> str:
    parts = urllib.parse.urlsplit(url)
    path = urllib.parse.quote(urllib.parse.unquote(parts.path), safe="/:@!$&'*+,;=-._~")
    query = urllib.parse.quote(urllib.parse.unquote(parts.query), safe="=&/:?@!$'()*+,;=-._~")
    return urllib.parse.urlunsplit((parts.scheme, parts.netloc, path, query, parts.fragment))


def fetch_bytes(url: str, timeout: int = TIMEOUT):
    req = urllib.request.Request(safe_url(url), headers=HEADERS)
    t0 = time.time()
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        data = resp.read()
        ms = int((time.time() - t0) * 1000)
        return resp.status, data, ms


def is_valid_script(data: bytes, ext: str) -> bool:
    if not data or len(data) < 30:
        return False
    head = data[:300].lstrip().lower()
    if ext in (".py", ".js", ".json"):
        if head.startswith(b"<!doctype html") or head.startswith(b"<html"):
            return False
    return True


def guess_ext(url: str, subdir: str) -> str:
    path = urllib.parse.urlsplit(url).path.lower()
    for e in (".py", ".js", ".json", ".jar", ".png", ".jpg", ".txt"):
        if path.endswith(e):
            return e
    return {"jar": ".jar", "py": ".py", "js": ".js"}.get(subdir, ".bin")


def should_localize_url(url: str) -> bool:
    if not isinstance(url, str) or not url.startswith(("http://", "https://")):
        return False
    # 已经是自己仓库的就不再重复抓
    if REPO.lower() in url.lower() and "/assets/" in url.lower():
        return False
    low = urllib.parse.urlsplit(url).path.lower()
    if any(k in url.lower() for k in ("provide/vod", ".php?", "api.php/app", "appdomain.txt", "myqcloud.com", "aliyuncs.com", "123clouddisk.com")):
        return False
    return low.endswith((".py", ".js", ".json", ".jar", ".png", ".jpg"))


def localize_asset(raw_url: str, subdir: str, is_jar: bool = False):
    if not raw_url or not isinstance(raw_url, str) or not raw_url.startswith(("http://", "https://")):
        return None, "skip"
    if REPO.lower() in raw_url.lower() and "/assets/" in raw_url.lower():
        return None, "已本地化"

    md5_suffix = ""
    url = raw_url
    if is_jar and ";md5;" in raw_url:
        url, md5_part = raw_url.split(";md5;", 1)
        md5_suffix = f";md5;{md5_part}"

    ext = guess_ext(url, subdir)
    url_hash = hashlib.md5(url.encode("utf-8")).hexdigest()[:12]
    rel_path = f"{ASSETS_DIR}/{subdir}/{url_hash}{ext}"
    os.makedirs(os.path.dirname(rel_path), exist_ok=True)

    try:
        status, data, ms = fetch_bytes(url)
        if status == 200 and is_valid_script(data, ext):
            with open(rel_path, "wb") as f:
                f.write(data)
            if is_jar:
                md5_suffix = f";md5;{hashlib.md5(data).hexdigest()}"
            return f"{CDN_PREFIX}{rel_path}{md5_suffix}", f"OK ({ms}ms，已存入本仓)"
        raise ValueError(f"HTTP {status} 或内容无效")
    except Exception as e:
        if os.path.exists(rel_path) and os.path.getsize(rel_path) > 30:
            if is_jar and not md5_suffix:
                with open(rel_path, "rb") as f:
                    md5_suffix = f";md5;{hashlib.md5(f.read()).hexdigest()}"
            return f"{CDN_PREFIX}{rel_path}{md5_suffix}", f"CACHED (外链失效，已沿用本仓备份)"
        return None, f"FAIL ({type(e).__name__}: {e})"


def main():
    if not os.path.exists(INPUT_FILE):
        print(f"未找到 {INPUT_FILE}，跳过。")
        return

    with open(INPUT_FILE, "r", encoding="utf-8") as f:
        raw_text = f.read()

    sites = parse_input_sites(raw_text)
    if not sites:
        with open(OUTPUT_FILE, "w", encoding="utf-8") as f:
            f.write("")
        print("input.txt 为空，已清空 out.txt。")
        return

    tz = timezone(timedelta(hours=8))
    now_str = datetime.now(tz).strftime("%Y-%m-%d %H:%M:%S (北京时间)")
    report = [
        "# 源加工结果报告 (input.txt -> out.txt)\n",
        f"- **处理时间**：{now_str}",
        f"- **处理条数**：{len(sites)} 条",
        f"- **CDN 加速前缀**：`{CDN_PREFIX}`\n",
        "| 站点名称 | 类型 | 本地化处理状态 |",
        "| :--- | :--- | :--- |",
    ]

    url_map = {}
    out_sites = []

    for orig in sites:
        site = copy.deepcopy(orig)
        name = site.get("name", site.get("key", "未知"))
        stype = site.get("type")
        api = site.get("api", "")
        statuses = []

        if "jar" in site and site["jar"]:
            orig_jar = site["jar"]
            if orig_jar in url_map:
                site["jar"] = url_map[orig_jar]
                statuses.append("JAR复用")
            else:
                new_url, st = localize_asset(orig_jar, "jar", is_jar=True)
                if new_url:
                    url_map[orig_jar] = new_url
                    site["jar"] = new_url
                statuses.append(f"JAR:{st}")

        if stype == 3 and should_localize_url(api):
            sub = "py" if api.lower().endswith(".py") else "js"
            if api in url_map:
                site["api"] = url_map[api]
                statuses.append(f"{sub.upper()}复用")
            else:
                new_url, st = localize_asset(api, sub, is_jar=False)
                if new_url:
                    url_map[api] = new_url
                    site["api"] = new_url
                statuses.append(f"{sub.upper()}:{st}")

        ext = site.get("ext")
        if isinstance(ext, str) and should_localize_url(ext):
            if ext in url_map:
                site["ext"] = url_map[ext]
            else:
                new_url, st = localize_asset(ext, "ext", is_jar=False)
                if new_url:
                    url_map[ext] = new_url
                    site["ext"] = new_url
                statuses.append(f"EXT:{st}")

        out_sites.append(site)
        report.append(f"| {name} | type {stype} | {' / '.join(statuses) if statuses else '无需本地化（直连/内置）'} |")

    # 输出到 out.txt：每条紧凑一行 + 末尾逗号，直接全选复制粘贴进你的 kyomomo.top JSON 的 sites 数组即可
    out_lines = [
        "    " + json.dumps(s, ensure_ascii=False) + ","
        for s in out_sites
    ]
    with open(OUTPUT_FILE, "w", encoding="utf-8") as f:
        f.write("\n".join(out_lines) + "\n")

    with open(STATUS_FILE, "w", encoding="utf-8") as f:
        f.write("\n".join(report) + "\n")

    print(f"Processed {len(out_sites)} sites -> {OUTPUT_FILE} (cached {len(url_map)} assets).")


if __name__ == "__main__":
    main()
