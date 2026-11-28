#!/usr/bin/env python3
"""
TVBox 私有化托管 + 多路加速生成 + 每日自动体检脚本
运行在 GitHub Actions 中：
1. 自动将 source.json 里所有第三方外链脚本 (.py / .js / .json / .jar) 抓回本仓库 assets/ 目录（纯英文/哈希文件名，杜绝中文路径报错）。
2. 若某个第三方网盘临时挂了，自动保留本仓库上次已缓存的副本，防止源连坐失效。
3. 自动生成 3 个国内高速订阅文件（自动适配你的 GitHub 仓库名）：
   - tvbox_jsd.json     (cdn.jsdmirror.com 国内极速主线)
   - tvbox_wget.json    (wget.la 高速备用线)
   - tvbox_ghproxy.json (gh-proxy.com 高速备用线)
4. 顺带检测 type: 1 采集站和动态域名 txt 的实时连通性，输出 status.md 体检报告。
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

REPO = os.environ.get("GITHUB_REPOSITORY", "YOUR_USER/YOUR_REPO")
BRANCH = os.environ.get("GITHUB_REF_NAME", "main")
SOURCE_FILE = "source.json"
ASSETS_DIR = "assets"
TIMEOUT = 15

HEADERS = {
    "User-Agent": "okhttp/4.12.0",
    "Accept": "*/*",
}

# 3 套国内加速前缀模板
MIRRORS = {
    "tvbox_jsd.json": f"https://cdn.jsdmirror.com/gh/{REPO}@{BRANCH}/",
    "tvbox_wget.json": f"https://wget.la/https://raw.githubusercontent.com/{REPO}/{BRANCH}/",
    "tvbox_ghproxy.json": f"https://gh-proxy.com/https://raw.githubusercontent.com/{REPO}/{BRANCH}/",
}

def safe_url(url: str) -> str:
    """对 URL 中的中文、空格、括号进行安全编码"""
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
    """防止把 404/403 的 HTML 报错页误存成 .py 或 .js"""
    if not data or len(data) < 30:
        return False
    head = data[:300].lstrip().lower()
    if ext in (".py", ".js", ".json"):
        if head.startswith(b"<!doctype html") or head.startswith(b"<html"):
            return False
    return True

def guess_ext(url: str, kind: str) -> str:
    path = urllib.parse.urlsplit(url).path.lower()
    for e in (".py", ".js", ".json", ".jar", ".png", ".jpg", ".txt"):
        if path.endswith(e):
            return e
    return {"jar": ".jar", "py": ".py", "js": ".js"}.get(kind, ".bin")

def localize_asset(raw_url: str, subdir: str, is_jar: bool = False):
    """
    下载外链资产到本地 assets/<subdir>/<hash><ext>。
    若拉取失败但本地已有历史缓存，保留本地缓存（防删盘）！
    返回 (rel_path_with_md5_or_None, status_str)
    """
    if not raw_url or not isinstance(raw_url, str) or not raw_url.startswith(("http://", "https://")):
        return None, "skip"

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
                real_md5 = hashlib.md5(data).hexdigest()
                md5_suffix = f";md5;{real_md5}"
            return rel_path + md5_suffix, f"OK ({ms}ms, 已更新缓存)"
        else:
            raise ValueError(f"HTTP {status} 或返回无效内容")
    except Exception as e:
        if os.path.exists(rel_path) and os.path.getsize(rel_path) > 30:
            if is_jar and not md5_suffix:
                with open(rel_path, "rb") as f:
                    md5_suffix = f";md5;{hashlib.md5(f.read()).hexdigest()}"
            return rel_path + md5_suffix, f"CACHED (外链异常: {e}，已启用本地备份)"
        return None, f"FAIL ({e})"

def should_localize_url(url: str) -> bool:
    if not isinstance(url, str) or not url.startswith(("http://", "https://")):
        return False
    low = urllib.parse.urlsplit(url).path.lower()
    # 跳过动态接口 (type 1 / type 4 / php / vod)
    if any(k in url.lower() for k in ("provide/vod", ".php?", "api.php/app", "appdomain.txt", "myqcloud.com", "aliyuncs.com", "123clouddisk.com")):
        return False
    return low.endswith((".py", ".js", ".json", ".jar", ".png", ".jpg"))

def check_endpoint(url: str, is_vod: bool = False) -> str:
    test_url = url
    if is_vod and "ac=" not in url:
        sep = "&" if "?" in url else "?"
        test_url = f"{url}{sep}ac=list"
    try:
        status, data, ms = fetch_bytes(test_url, timeout=10)
        if status == 200 and len(data) > 20:
            if is_vod:
                txt = data.decode("utf-8", errors="ignore")
                if '"list"' in txt or '"class"' in txt or "<list" in txt:
                    return f"OK ({ms}ms)"
                return f"WARN (无片单数据, {ms}ms)"
            return f"OK ({ms}ms)"
        return f"FAIL (HTTP {status})"
    except Exception as e:
        return f"FAIL ({type(e).__name__})"

def main():
    with open(SOURCE_FILE, "r", encoding="utf-8") as f:
        cfg = json.load(f)

    # 1. 本地化顶层 spider
    report_lines = []
    tz = timezone(timedelta(hours=8))
    now_str = datetime.now(tz).strftime("%Y-%m-%d %H:%M:%S (北京时间)")
    report_lines.append(f"# TVBox 私有仓自动体检与备份报告\n")
    report_lines.append(f"- **最后更新时间**：{now_str}")
    report_lines.append(f"- **仓库**：`{REPO}`\n")
    report_lines.append("## 订阅地址（三选一，国内直接填进影视仓/TVBox）\n")
    for fname, prefix in MIRRORS.items():
        report_lines.append(f"- **{fname}**：`{prefix}{fname}`")
    report_lines.append("\n## 站点本地化与连通性体检\n")
    report_lines.append("| 站点名称 | 类型 | 本地化/体检状态 |")
    report_lines.append("| :--- | :--- | :--- |")

    localized_cfg = copy.deepcopy(cfg)
    url_map = {}  # original -> relative_path

    if localized_cfg.get("spider"):
        rel, st = localize_asset(localized_cfg["spider"], "jar", is_jar=True)
        if rel:
            url_map[localized_cfg["spider"]] = rel
            localized_cfg["spider"] = f"__PREFIX__{rel}"
        report_lines.append(f"| 顶层 spider | JAR | {st} |")

    # 2. 遍历 sites 本地化 .py / .js / .jar / 静态 ext
    for site in localized_cfg.get("sites", []):
        name = site.get("name", site.get("key", "未知"))
        stype = site.get("type")
        api = site.get("api", "")
        statuses = []

        # 站点独立 jar
        if "jar" in site and site["jar"]:
            orig_jar = site["jar"]
            if orig_jar in url_map:
                site["jar"] = f"__PREFIX__{url_map[orig_jar]}"
                statuses.append("JAR复用缓存")
            else:
                rel, st = localize_asset(orig_jar, "jar", is_jar=True)
                if rel:
                    url_map[orig_jar] = rel
                    site["jar"] = f"__PREFIX__{rel}"
                statuses.append(f"JAR:{st}")

        # 站点 api (.py / .js)
        if stype == 3 and should_localize_url(api):
            sub = "py" if api.lower().endswith(".py") else "js"
            if api in url_map:
                site["api"] = f"__PREFIX__{url_map[api]}"
                statuses.append(f"{sub.upper()}复用缓存")
            else:
                rel, st = localize_asset(api, sub, is_jar=False)
                if rel:
                    url_map[api] = rel
                    site["api"] = f"__PREFIX__{rel}"
                statuses.append(f"{sub.upper()}:{st}")
        elif stype in (0, 1) and api.startswith(("http://", "https://")):
            statuses.append(f"采集探测:{check_endpoint(api, is_vod=True)}")

        # 站点 ext（如果是静态规则文件 URL 则本地化；如果是动态 App 域名 txt 则测活）
        ext = site.get("ext")
        if isinstance(ext, str) and should_localize_url(ext):
            if ext in url_map:
                site["ext"] = f"__PREFIX__{url_map[ext]}"
            else:
                rel, st = localize_asset(ext, "ext", is_jar=False)
                if rel:
                    url_map[ext] = rel
                    site["ext"] = f"__PREFIX__{rel}"
                statuses.append(f"EXT:{st}")
        elif isinstance(ext, dict):
            dyn = ext.get("site") or ext.get("host")
            if isinstance(dyn, str) and dyn.startswith(("http://", "https://")) and dyn.endswith(".txt"):
                statuses.append(f"动态域名:{check_endpoint(dyn, is_vod=False)}")

        status_text = " / ".join(statuses) if statuses else "内置CSP/直连"
        report_lines.append(f"| {name} | type {stype} | {status_text} |")

    # 3. 输出 3 套不同加速前缀的最终配置文件
    raw_json_template = json.dumps(localized_cfg, ensure_ascii=False, indent=2)
    for fname, prefix in MIRRORS.items():
        final_text = raw_json_template.replace("__PREFIX__", prefix)
        with open(fname, "w", encoding="utf-8") as f:
            f.write(final_text)

    with open("status.md", "w", encoding="utf-8") as f:
        f.write("\n".join(report_lines) + "\n")

    print(f"Done! Generated {len(MIRRORS)} configs and status.md. Cached {len(url_map)} unique assets.")

if __name__ == "__main__":
    main()
