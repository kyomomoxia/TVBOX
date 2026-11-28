#!/usr/bin/env python3
"""
TVBox 源私有化加工厂 + 一键测速体检 (input.txt -> assets/ + out.txt + status.md)
功能：
1. 日常加工：修改 input.txt 提交后，自动下载第三方 .py/.js/.jar/静态规则到本仓 assets/，
   输出纯英文 CDN 链接到 out.txt，并同步测速生成 status.md。
2. 一键测速：在 GitHub Actions 点击 Run workflow：
   - 留空 test_url：对当前 input.txt 里的源做测速和本地化。
   - 填入你的线上订阅链接（如 https://kyomomo.top/xxx.json）：直接对线上所有源做全量测速体检，
     只更新 status.md 体检报告，不覆盖 out.txt。
"""
import concurrent.futures
import copy
import hashlib
import json
import os
import re
import ssl
import time
import urllib.parse
import urllib.request
from datetime import datetime, timezone, timedelta

REPO = os.environ.get("GITHUB_REPOSITORY", "kyomomoxia/TVBOX")
BRANCH = os.environ.get("GITHUB_REF_NAME", "main")
TEST_URL = os.environ.get("TEST_URL", "").strip()
CDN_PREFIX = f"https://cdn.jsdmirror.com/gh/{REPO}@{BRANCH}/"

INPUT_FILE = "input.txt"
OUTPUT_FILE = "out.txt"
STATUS_FILE = "status.md"
ASSETS_DIR = "assets"
TIMEOUT = 12
MAX_WORKERS = 12

HEADERS = {
    "User-Agent": "okhttp/4.12.0",
    "Accept": "*/*",
}

SSL_CTX = ssl.create_default_context()
SSL_CTX.check_hostname = False
SSL_CTX.verify_mode = ssl.CERT_NONE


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

    text = re.sub(r',\s*$', '', text)
    text = re.sub(r',\s*([\]}])', r'\1', text)

    if re.match(r'^"sites"\s*:', text):
        obj = json.loads("{" + text + "}")
        return obj.get("sites", [])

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

    wrapped = "[" + text + "]"
    wrapped = re.sub(r',\s*([\]}])', r'\1', wrapped)
    obj = json.loads(wrapped)
    if isinstance(obj, list):
        return obj
    raise ValueError("无法识别 JSON 格式，请检查括号或引号是否成对。")


def safe_url(url: str) -> str:
    parts = urllib.parse.urlsplit(url)
    path = urllib.parse.quote(urllib.parse.unquote(parts.path), safe="/:@!$&'*+,;=-._~")
    query = urllib.parse.quote(urllib.parse.unquote(parts.query), safe="=&/:?@!$'()*+,;=-._~")
    return urllib.parse.urlunsplit((parts.scheme, parts.netloc, path, query, parts.fragment))


def fetch_bytes(url: str, timeout: int = TIMEOUT):
    req = urllib.request.Request(safe_url(url), headers=HEADERS)
    t0 = time.time()
    with urllib.request.urlopen(req, timeout=timeout, context=SSL_CTX) as resp:
        data = resp.read()
        ms = int((time.time() - t0) * 1000)
        return resp.status, data, ms


def probe_url(url: str, timeout: int = 10):
    """测速探测单个 HTTP/HTTPS 接口，返回 (ok, ms, detail)"""
    t0 = time.time()
    try:
        req = urllib.request.Request(safe_url(url), headers=HEADERS)
        with urllib.request.urlopen(req, timeout=timeout, context=SSL_CTX) as resp:
            status = resp.status
            chunk = resp.read(2048)
            ms = int((time.time() - t0) * 1000)
            if 200 <= status < 400 and len(chunk) > 0:
                return True, ms, f"HTTP {status}"
            return False, ms, f"HTTP {status} 空响应"
    except urllib.error.HTTPError as e:
        ms = int((time.time() - t0) * 1000)
        # 403/405 往往说明站点活着只是拦了默认 UA 或 GET
        if e.code in (403, 405):
            return True, ms, f"HTTP {e.code} (站活/有防爬)"
        return False, ms, f"HTTP {e.code}"
    except Exception as e:
        ms = int((time.time() - t0) * 1000)
        return False, ms, f"{type(e).__name__}"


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
    if REPO.lower() in url.lower() and "/assets/" in url.lower():
        return False
    low = urllib.parse.urlsplit(url).path.lower()
    if any(k in url.lower() for k in ("provide/vod", ".php?", "api.php/app", "appdomain.txt", "myqcloud.com", "aliyuncs.com", "123clouddisk.com")):
        return False
    return low.endswith((".py", ".js", ".json", ".jar", ".png", ".jpg"))


def extract_host_from_script(rel_path: str):
    """尝试从已下载的 .py/.js 脚本中提取主站域名，用于判断背后影视站是否存活"""
    if not rel_path or not os.path.exists(rel_path):
        return None
    try:
        with open(rel_path, "r", encoding="utf-8", errors="ignore") as f:
            code = f.read(12000)
        patterns = [
            r'(?:host|xurl|url|site|api_url|base_url)\s*[:=]\s*["\'](https?://[^"\'\s]+)["\']',
            r'["\'](https?://[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}[^"\'\s]{0,60})["\']',
        ]
        skip_domains = (
            "w3.org", "github.com", "githubusercontent.com", "jsdmirror.com",
            "mozilla.org", "google.com", "apple.com", "example.com", "douban.com",
            "cdn.jsdelivr.net", "unpkg.com", "cdnjs.cloudflare.com",
        )
        for pat in patterns:
            for m in re.finditer(pat, code, re.IGNORECASE):
                candidate = m.group(1).strip()
                dom = urllib.parse.urlsplit(candidate).netloc.lower()
                if dom and not any(s in dom for s in skip_domains):
                    return candidate
    except Exception:
        pass
    return None


def localize_asset(raw_url: str, subdir: str, is_jar: bool = False):
    if not raw_url or not isinstance(raw_url, str) or not raw_url.startswith(("http://", "https://")):
        return None, None, "skip"
    if REPO.lower() in raw_url.lower() and "/assets/" in raw_url.lower():
        idx = raw_url.lower().find("/assets/")
        local_rel = raw_url[idx + 1:].split(";md5;")[0]
        return raw_url, local_rel if os.path.exists(local_rel) else None, "已本地化"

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
            return f"{CDN_PREFIX}{rel_path}{md5_suffix}", rel_path, f"已存入本仓 ({ms}ms)"
        raise ValueError(f"HTTP {status} 或内容无效")
    except Exception as e:
        if os.path.exists(rel_path) and os.path.getsize(rel_path) > 30:
            if is_jar and not md5_suffix:
                with open(rel_path, "rb") as f:
                    md5_suffix = f";md5;{hashlib.md5(f.read()).hexdigest()}"
            return f"{CDN_PREFIX}{rel_path}{md5_suffix}", rel_path, "外链失效，已沿用本仓备份"
        return None, None, f"拉取失败 ({type(e).__name__})"


def speedtest_site(site: dict, local_script_path: str = None, localize_note: str = ""):
    """对单条站点执行速度与存活探测"""
    name = str(site.get("name", site.get("key", "未知"))).replace("|", "｜")
    stype = site.get("type")
    api = site.get("api", "")
    ext = site.get("ext")

    probe_target = None
    target_kind = ""

    # 1. type 0/1 资源站直接测 ?ac=list
    if stype in (0, 1) and isinstance(api, str) and api.startswith(("http://", "https://")):
        sep = "&" if "?" in api else "?"
        probe_target = f"{api}{sep}ac=list"
        target_kind = "资源接口"
    # 2. ext 是字典且带 site/host 动态配置链接（如 AppDrama、看客）
    elif isinstance(ext, dict):
        for k in ("site", "host", "url"):
            v = ext.get(k)
            if isinstance(v, str) and v.startswith(("http://", "https://")):
                probe_target = v
                target_kind = f"动态配置({k})"
                break
    # 3. ext 是字符串 URL（如 CMS API 或外部规则）
    elif isinstance(ext, str) and ext.startswith(("http://", "https://")):
        probe_target = ext
        target_kind = "扩展接口"
    # 4. 本地化后的 .py/.js 脚本，尝试提取里面的目标站点域名测速
    if not probe_target and local_script_path:
        extracted = extract_host_from_script(local_script_path)
        if extracted:
            probe_target = extracted
            target_kind = "脚本内目标站"
    # 5. 如果 api 本身是外链（还没测目标站），至少测一下脚本链接本身
    if not probe_target and isinstance(api, str) and api.startswith(("http://", "https://")):
        probe_target = api
        target_kind = "脚本直链"

    if not probe_target:
        return {
            "name": name,
            "type": stype,
            "state": "builtin",
            "ms": 999999,
            "speed_label": "⚪ 内置爬虫",
            "detail": "需在影视仓内实测",
            "localize": localize_note or "内置/无需本地化",
        }

    ok, ms, detail = probe_url(probe_target)
    if not ok:
        return {
            "name": name,
            "type": stype,
            "state": "fail",
            "ms": ms,
            "speed_label": "🔴 失效/超时",
            "detail": f"{target_kind} {detail} ({ms}ms)",
            "localize": localize_note or "直连",
        }

    if ms <= 600:
        label = "⚡ 极快"
        state = "ok"
    elif ms <= 2000:
        label = "🟢 流畅"
        state = "ok"
    else:
        label = "🟡 较慢"
        state = "slow"

    return {
        "name": name,
        "type": stype,
        "state": state,
        "ms": ms,
        "speed_label": label,
        "detail": f"{target_kind} {detail}",
        "localize": localize_note or "直连",
    }


def main():
    mode_online_only = bool(TEST_URL)

    if mode_online_only:
        print(f"Online speedtest mode: fetching {TEST_URL}")
        status, data, _ = fetch_bytes(TEST_URL, timeout=20)
        if status != 200:
            raise RuntimeError(f"拉取线上订阅失败: HTTP {status}")
        raw_text = data.decode("utf-8", errors="ignore")
        sites = parse_input_sites(raw_text)
    else:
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

    url_map = {}
    local_path_map = {}
    processed_items = []

    for orig in sites:
        site = copy.deepcopy(orig)
        stype = site.get("type")
        api = site.get("api", "")
        ext = site.get("ext")
        statuses = []
        local_script_path = None

        if not mode_online_only:
            if "jar" in site and site["jar"]:
                orig_jar = site["jar"]
                if orig_jar in url_map:
                    site["jar"] = url_map[orig_jar]
                    statuses.append("JAR复用")
                else:
                    new_url, _, st = localize_asset(orig_jar, "jar", is_jar=True)
                    if new_url:
                        url_map[orig_jar] = new_url
                        site["jar"] = new_url
                    statuses.append(f"JAR:{st}")

            if stype == 3 and should_localize_url(api):
                sub = "py" if api.lower().endswith(".py") else "js"
                if api in url_map:
                    site["api"] = url_map[api]
                    local_script_path = local_path_map.get(api)
                    statuses.append(f"{sub.upper()}复用")
                else:
                    new_url, rel_p, st = localize_asset(api, sub, is_jar=False)
                    if new_url:
                        url_map[api] = new_url
                        local_path_map[api] = rel_p
                        site["api"] = new_url
                        local_script_path = rel_p
                    statuses.append(f"{sub.upper()}:{st}")
            elif isinstance(api, str) and REPO.lower() in api.lower() and "/assets/" in api.lower():
                idx = api.lower().find("/assets/")
                rel_p = api[idx + 1:].split(";md5;")[0]
                if os.path.exists(rel_p):
                    local_script_path = rel_p
                statuses.append("已本地化")

            if isinstance(ext, str) and should_localize_url(ext):
                if ext in url_map:
                    site["ext"] = url_map[ext]
                else:
                    new_url, _, st = localize_asset(ext, "ext", is_jar=False)
                    if new_url:
                        url_map[ext] = new_url
                        site["ext"] = new_url
                    statuses.append(f"EXT:{st}")
        else:
            if isinstance(api, str) and REPO.lower() in api.lower() and "/assets/" in api.lower():
                idx = api.lower().find("/assets/")
                rel_p = api[idx + 1:].split(";md5;")[0]
                if os.path.exists(rel_p):
                    local_script_path = rel_p
                statuses.append("本仓资产")
            else:
                statuses.append("线上测速")

        processed_items.append((site, local_script_path, " / ".join(statuses)))

    # 12 线程并发测速
    results = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=MAX_WORKERS) as executor:
        futures = [
            executor.submit(speedtest_site, site, lp, note)
            for (site, lp, note) in processed_items
        ]
        for fut in concurrent.futures.as_completed(futures):
            results.append(fut.result())

    failed = sorted([r for r in results if r["state"] == "fail"], key=lambda x: x["ms"])
    ok_fast = sorted([r for r in results if r["state"] == "ok"], key=lambda x: x["ms"])
    slow = sorted([r for r in results if r["state"] == "slow"], key=lambda x: x["ms"])
    builtin = [r for r in results if r["state"] == "builtin"]

    tz = timezone(timedelta(hours=8))
    now_str = datetime.now(tz).strftime("%Y-%m-%d %H:%M:%S (北京时间)")
    mode_title = f"线上全量测速 (`{TEST_URL}`)" if mode_online_only else "加工厂本地化 + 测速 (`input.txt` -> `out.txt`)"

    report = [
        "# 🚦 TVBox 源测速与体检报告\n",
        f"- **运行模式**：{mode_title}",
        f"- **检测时间**：{now_str}",
        f"- **汇总统计**：总计 **{len(results)}** 条 ｜ ⚡🟢 正常 **{len(ok_fast)}** 条 ｜ 🟡 较慢 **{len(slow)}** 条 ｜ 🔴 失效/超时 **{len(failed)}** 条 ｜ ⚪ 内置爬虫 **{len(builtin)}** 条",
        "> 注：测速节点位于 GitHub 海外机房，延迟数值用于横向对比快慢和排查死链；国内客户走 jsdmirror CDN 实际加载通常会更快。\n",
    ]

    if failed:
        report.append("## 🔴 失效 / 超时源（建议排查或替换）\n")
        report.append("| 站点名称 | 状态 | 耗时 | 探测结果 | 本地化状态 |")
        report.append("| :--- | :--- | :--- | :--- | :--- |")
        for r in failed:
            report.append(f"| {r['name']} | {r['speed_label']} | {r['ms']}ms | {r['detail']} | {r['localize']} |")
        report.append("")

    if ok_fast or slow:
        report.append("## ⚡ 正常可用源（按速度从快到慢排序）\n")
        report.append("| 站点名称 | 评级 | 耗时 | 探测结果 | 本地化状态 |")
        report.append("| :--- | :--- | :--- | :--- | :--- |")
        for r in ok_fast + slow:
            report.append(f"| {r['name']} | {r['speed_label']} | {r['ms']}ms | {r['detail']} | {r['localize']} |")
        report.append("")

    if builtin:
        report.append("## ⚪ 内置爬虫源（需在影视仓 App 内实测）\n")
        report.append("| 站点名称 | 类型 | 说明 |")
        report.append("| :--- | :--- | :--- |")
        for r in builtin:
            report.append(f"| {r['name']} | type {r['type']} | {r['detail']} |")
        report.append("")

    with open(STATUS_FILE, "w", encoding="utf-8") as f:
        f.write("\n".join(report) + "\n")

    if not mode_online_only:
        out_lines = [
            "    " + json.dumps(site, ensure_ascii=False) + ","
            for (site, _, _) in processed_items
        ]
        with open(OUTPUT_FILE, "w", encoding="utf-8") as f:
            f.write("\n".join(out_lines) + "\n")

    print(f"Done: total={len(results)}, ok={len(ok_fast)}, slow={len(slow)}, fail={len(failed)}, builtin={len(builtin)}")


if __name__ == "__main__":
    main()
