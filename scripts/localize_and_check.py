#!/usr/bin/env python3
"""
TVBox 源私有化加工厂 + 一键测速双份导出（兼容 TVBox / 苹果CMS / MoonTV / KVideo / TTTTV 格式）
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
PICKED_RAW_FILE = "picked_raw.txt"
PICKED_LOCAL_FILE = "picked_local.txt"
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

ADULT_GROUPS = {"r18", "adult", "18+", "av", "成人", "福利", "伦理", "色情"}


def strip_comments(text: str) -> str:
    """去掉行首或空白后的 // 注释，不误伤 http:// 和 https://"""
    lines = []
    for line in text.splitlines():
        cleaned = re.sub(r'(^|\s)//.*$', '', line)
        lines.append(cleaned)
    return "\n".join(lines)


def is_adult_entry(item: dict) -> bool:
    if item.get("r18") is True or item.get("is_adult") is True or item.get("adult") is True:
        return True
    grp = str(item.get("group", "") or "").strip().lower()
    if grp in ADULT_GROUPS:
        return True
    return False


def convert_to_tvbox_site(item: dict, fallback_key: str = ""):
    """把 TVBox / TTTTV / KVideo / MoonTV / LibreTV 单条对象统一成 TVBox 站点对象"""
    if not isinstance(item, dict):
        return None
    if item.get("enabled") is False or is_adult_entry(item):
        return None

    # 已经是标准 TVBox 站点（含 type 和 api）
    if "type" in item and "api" in item:
        return item

    # 苹果CMS / KVideo / TTTTV / MoonTV / LibreTV 格式
    api_url = item.get("api") or item.get("baseUrl") or item.get("url")
    if isinstance(api_url, str) and api_url.startswith(("http://", "https://")):
        name = str(item.get("name") or fallback_key or "苹果CMS源").strip()
        raw_key = str(item.get("key") or item.get("id") or fallback_key or name).strip()
        key = re.sub(r'[^a-zA-Z0-9_\-\u4e00-\u9fff]+', '_', raw_key).strip("_") or "cms_site"
        return {
            "key": key,
            "name": name,
            "type": 1,
            "api": api_url.strip(),
            "searchable": 1,
            "quickSearch": 1,
            "filterable": 1,
        }
    return None


def normalize_entries(raw_items):
    """把列表或字典映射批量转成标准 TVBox sites 列表"""
    result = []
    if isinstance(raw_items, list):
        for idx, it in enumerate(raw_items):
            converted = convert_to_tvbox_site(it, fallback_key=f"cms_{idx+1}")
            if converted:
                result.append(converted)
    elif isinstance(raw_items, dict):
        for k, v in raw_items.items():
            if isinstance(v, dict):
                converted = convert_to_tvbox_site(v, fallback_key=str(k))
                if converted:
                    result.append(converted)
    return result


def parse_input_data(raw_text: str):
    """兼容 TVBox、TTTTV、KVideo、MoonTV、LibreTV 等多种 JSON 格式，返回 (sites_list, top_spider)"""
    text = strip_comments(raw_text).strip()
    if not text:
        return [], ""

    text = re.sub(r',\s*$', '', text)
    text = re.sub(r',\s*([\]}])', r'\1', text)

    if re.match(r'^"sites"\s*:', text):
        obj = json.loads("{" + text + "}")
        return normalize_entries(obj.get("sites", [])), ""

    try:
        obj = json.loads(text)
        if isinstance(obj, dict):
            if "sites" in obj and isinstance(obj["sites"], list):
                return normalize_entries(obj["sites"]), str(obj.get("spider", "") or "")
            if "sources" in obj and isinstance(obj["sources"], (list, dict)):
                return normalize_entries(obj["sources"]), ""
            if "api_site" in obj and isinstance(obj["api_site"], (dict, list)):
                return normalize_entries(obj["api_site"]), ""
            single = convert_to_tvbox_site(obj)
            if single:
                return [single], ""
            dict_sites = normalize_entries(obj)
            if dict_sites:
                return dict_sites, ""
        if isinstance(obj, list):
            return normalize_entries(obj), ""
    except json.JSONDecodeError:
        pass

    wrapped = "[" + text + "]"
    wrapped = re.sub(r',\s*([\]}])', r'\1', wrapped)
    obj = json.loads(wrapped)
    if isinstance(obj, list):
        return normalize_entries(obj), ""
    raise ValueError("无法识别 JSON 格式，请检查括号或引号是否成对。")


def resolve_relative_url(val: str, base_url: str) -> str:
    if not isinstance(val, str) or not val or not base_url:
        return val
    if val.startswith(("http://", "https://", "clan://", "csp_")):
        return val
    if val.startswith(("./", "../", "/")):
        if ";md5;" in val:
            path_part, md5_part = val.split(";md5;", 1)
            return urllib.parse.urljoin(base_url, path_part) + ";md5;" + md5_part
        return urllib.parse.urljoin(base_url, val)
    return val


def normalize_remote_site(orig: dict, base_url: str, top_spider: str) -> dict:
    site = copy.deepcopy(orig)
    full_spider = resolve_relative_url(top_spider, base_url) if top_spider else ""

    if "api" in site and isinstance(site["api"], str):
        site["api"] = resolve_relative_url(site["api"], base_url)

    if "ext" in site and isinstance(site["ext"], str):
        site["ext"] = resolve_relative_url(site["ext"], base_url)

    if "jar" in site and isinstance(site["jar"], str) and site["jar"]:
        site["jar"] = resolve_relative_url(site["jar"], base_url)
    elif full_spider and isinstance(site.get("api"), str) and site["api"].startswith("csp_"):
        site["jar"] = full_spider

    return site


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


def speedtest_site(raw_site: dict, local_site: dict, local_script_path: str = None, localize_note: str = ""):
    name = str(local_site.get("name", local_site.get("key", "未知"))).replace("|", "｜")
    stype = local_site.get("type")
    api = local_site.get("api", "")
    ext = local_site.get("ext")

    probe_target = None
    target_kind = ""

    if stype in (0, 1) and isinstance(api, str) and api.startswith(("http://", "https://")):
        sep = "&" if "?" in api else "?"
        probe_target = f"{api}{sep}ac=list"
        target_kind = "资源接口"
    elif isinstance(ext, dict):
        for k in ("site", "host", "url"):
            v = ext.get(k)
            if isinstance(v, str) and v.startswith(("http://", "https://")):
                probe_target = v
                target_kind = f"动态配置({k})"
                break
    elif isinstance(ext, str) and ext.startswith(("http://", "https://")):
        probe_target = ext
        target_kind = "扩展接口"

    if not probe_target and local_script_path:
        extracted = extract_host_from_script(local_script_path)
        if extracted:
            probe_target = extracted
            target_kind = "脚本内目标站"

    if not probe_target and isinstance(api, str) and api.startswith(("http://", "https://")):
        probe_target = api
        target_kind = "脚本直链"

    if not probe_target:
        return {
            "raw_site": raw_site,
            "local_site": local_site,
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
            "raw_site": raw_site,
            "local_site": local_site,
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
        "raw_site": raw_site,
        "local_site": local_site,
        "name": name,
        "type": stype,
        "state": state,
        "ms": ms,
        "speed_label": label,
        "detail": f"{target_kind} {detail}",
        "localize": localize_note or "直连",
    }


def write_picked_file(filepath: str, title: str, source_url: str, now_str: str, ok_fast, slow, builtin, site_key: str):
    lines = [
        f"// {title}",
        f"// 来源：{source_url}",
        f"// 提取时间：{now_str}",
        "",
    ]
    if ok_fast:
        lines.append("// ===== ⚡🟢 测速正常（按速度从快到慢） =====")
        for r in ok_fast:
            lines.append(f"// {r['speed_label']} {r['ms']}ms | {r['name']}")
            lines.append("    " + json.dumps(r[site_key], ensure_ascii=False) + ",")
        lines.append("")
    if slow:
        lines.append("// ===== 🟡 较慢（>2000ms） =====")
        for r in slow:
            lines.append(f"// {r['speed_label']} {r['ms']}ms | {r['name']}")
            lines.append("    " + json.dumps(r[site_key], ensure_ascii=False) + ",")
        lines.append("")
    if builtin:
        lines.append("// ===== ⚪ 内置爬虫（需在影视仓 App 内实测） =====")
        for r in builtin:
            lines.append("    " + json.dumps(r[site_key], ensure_ascii=False) + ",")
        lines.append("")
    with open(filepath, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")


def main():
    mode_online = bool(TEST_URL)
    top_spider = ""

    if mode_online:
        print(f"Online speedtest + dual-export mode: fetching {TEST_URL}")
        status, data, _ = fetch_bytes(TEST_URL, timeout=20)
        if status != 200:
            raise RuntimeError(f"拉取线上订阅失败: HTTP {status}")
        raw_text = data.decode("utf-8", errors="ignore")
        sites, top_spider = parse_input_data(raw_text)
    else:
        if not os.path.exists(INPUT_FILE):
            print(f"未找到 {INPUT_FILE}，跳过。")
            return
        with open(INPUT_FILE, "r", encoding="utf-8") as f:
            raw_text = f.read()
        sites, top_spider = parse_input_data(raw_text)
        if not sites:
            with open(OUTPUT_FILE, "w", encoding="utf-8") as f:
                f.write("")
            print("input.txt 为空，已清空 out.txt。")
            return

    url_map = {}
    local_path_map = {}
    processed_items = []

    for orig in sites:
        raw_site = normalize_remote_site(orig, TEST_URL, top_spider) if mode_online else copy.deepcopy(orig)
        local_site = copy.deepcopy(raw_site)
        stype = local_site.get("type")
        api = local_site.get("api", "")
        ext = local_site.get("ext")
        statuses = []
        local_script_path = None

        if "jar" in local_site and local_site["jar"]:
            orig_jar = local_site["jar"]
            if orig_jar in url_map:
                local_site["jar"] = url_map[orig_jar]
                statuses.append("JAR复用")
            else:
                new_url, _, st = localize_asset(orig_jar, "jar", is_jar=True)
                if new_url:
                    url_map[orig_jar] = new_url
                    local_site["jar"] = new_url
                statuses.append(f"JAR:{st}")

        if stype == 3 and should_localize_url(api):
            sub = "py" if api.lower().endswith(".py") else "js"
            if api in url_map:
                local_site["api"] = url_map[api]
                local_script_path = local_path_map.get(api)
                statuses.append(f"{sub.upper()}复用")
            else:
                new_url, rel_p, st = localize_asset(api, sub, is_jar=False)
                if new_url:
                    url_map[api] = new_url
                    local_path_map[api] = rel_p
                    local_site["api"] = new_url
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
                local_site["ext"] = url_map[ext]
            else:
                new_url, _, st = localize_asset(ext, "ext", is_jar=False)
                if new_url:
                    url_map[ext] = new_url
                    local_site["ext"] = new_url
                statuses.append(f"EXT:{st}")

        processed_items.append((raw_site, local_site, local_script_path, " / ".join(statuses)))

    results = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=MAX_WORKERS) as executor:
        futures = [
            executor.submit(speedtest_site, raw_s, loc_s, lp, note)
            for (raw_s, loc_s, lp, note) in processed_items
        ]
        for fut in concurrent.futures.as_completed(futures):
            results.append(fut.result())

    failed = sorted([r for r in results if r["state"] == "fail"], key=lambda x: x["ms"])
    ok_fast = sorted([r for r in results if r["state"] == "ok"], key=lambda x: x["ms"])
    slow = sorted([r for r in results if r["state"] == "slow"], key=lambda x: x["ms"])
    builtin = [r for r in results if r["state"] == "builtin"]

    tz = timezone(timedelta(hours=8))
    now_str = datetime.now(tz).strftime("%Y-%m-%d %H:%M:%S (北京时间)")
    mode_title = "线上测速 + 双份导出 (`picked_raw.txt` 原版 / `picked_local.txt` 加工版)" if mode_online else "加工厂本地化 + 测速 (`input.txt` -> `out.txt`)"

    report = [
        "# 🚦 TVBox 源测速与体检报告\n",
        f"- **运行模式**：{mode_title}",
        f"- **检测时间**：{now_str}",
        f"- **汇总统计**：总计 **{len(results)}** 条 ｜ ⚡🟢 正常 **{len(ok_fast)}** 条 ｜ 🟡 较慢 **{len(slow)}** 条 ｜ 🔴 失效/超时 **{len(failed)}** 条 ｜ ⚪ 内置爬虫 **{len(builtin)}** 条",
        "> 提示：已自动兼容 TVBox 与苹果 CMS（KVideo / TTTTV / MoonTV / LibreTV）源格式并过滤 R18 源；线上测速结果已写入 **`picked_local.txt`** 和 **`picked_raw.txt`**。\n",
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

    if mode_online:
        write_picked_file(
            PICKED_RAW_FILE,
            "原版源（保留原仓库完整链接，已过滤失效源与 R18）",
            TEST_URL, now_str, ok_fast, slow, builtin, "raw_site",
        )
        write_picked_file(
            PICKED_LOCAL_FILE,
            "加工后成品源（已转为标准 TVBox 格式并本地化，可直接复制粘进 kyomomo.top）",
            TEST_URL, now_str, ok_fast, slow, builtin, "local_site",
        )
    else:
        out_lines = [
            "    " + json.dumps(loc_s, ensure_ascii=False) + ","
            for (_, loc_s, _, _) in processed_items
        ]
        with open(OUTPUT_FILE, "w", encoding="utf-8") as f:
            f.write("\n".join(out_lines) + "\n")

    print(f"Done: total={len(results)}, ok={len(ok_fast)}, slow={len(slow)}, fail={len(failed)}, builtin={len(builtin)}")


if __name__ == "__main__":
    main()
