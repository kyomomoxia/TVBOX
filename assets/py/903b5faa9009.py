      
# -*- coding: utf-8 -*-
# 影探4K：由 影探4k.js 移植到鱼壳 webhtv 站点注入使用的 Python Spider。
# 用法：把本文件放到手机 /sdcard/py/影探4K.py，站点配置 api 填 file:///sdcard/py/影探4K.py
#
# ★★★ 版本水印 v7-fastfail（2026-12-04）★★★
# v7 = v6 基础上修正解析口×pid 候选顺序（fys13→yjy9 活口优先，跳过实测死口组合）。
# v6 修复（真机四片实测：欢迎来龙餐馆/多喜一家人/风生水起/四渡）：
#   ① 解析口的确定性失败（WAF 防火墙页 / System Error / {"code":0,"msg":"解析失败"}）
#     之前仍按瞬时抖动重试 3 轮×2口×5pid，一条死链白等 15 秒；现在立即放弃该 (口,pid)
#     并写入 _dead_pids 负缓存（v5 里此机制定义了但从未接线，本版修复），5 分钟内不再试。
#   ② 同一集链接解析失败 2 分钟内点播秒回空（_fail_cache），不再重复烧预算；
#     直连路由探测不受影响。
#   ③ 两个解析口混用同一 pid 候选的问题修正：fys/yjy 都按 PARSE_FALLBACK_* 顺序
#     组合成 (口,pid) 候选对（fys13→yjy9→fys7→yjy7→…），不再拿 yjy 硬试 pid13。
#   ④ 4K 直连路由补 /d/ty/<数字id>/<name>（天翼路由，2026-12-04 新形态），
#     候选 /d/4/ty/<id>/v.mp4 等三种；file 路由不变。
#   站方现状（2026-12-04）：CMS 正常；网页线路解析链（69mzf 完整正片）可用；
#           4K/云盘线路的网盘后端仍死（全部返回 code404/解析出错），客户端无法救。
# 验证方法：打开文件搜索 "v6-fastfail"，搜得到才是本版。
#
# v3（2026-12-03）：站方迁移到一半，本版把"站方挂了"和"脚本坏了"彻底分开
#   站方现状：CMS(cms.lyyytv.cn) 正常；主域迁到 lyyytw.cn 但 DNS 没发布
#             （权威 NS tabitha/seventh.dnspod.net 对 lyyytw.cn 返回 NXDOMAIN）；
#             *.lyyytw.cn 在所有候选 IP 上都回 503「DNS resolution failure」
#             （nginx 上游指向自己都解析不了的域名，属站方部署死锁）；
#             老站 ym4kjx.lyyytv.cn 应用活着，但库里没有新片的 md5（回「404 页面不存在」）；
#             解析口 fys.lyyytv.cn 连接超时、fys.lyyytw.cn NXDOMAIN，双死。
#   本版新增：① 解析口整体不可用时进入冷却，不再每次播放白等 15 秒；
#             ② 网页线路（优酷/B站/腾讯）原生换直链兜底，不依赖站方解析口；
#             ③ 直链探活按平台带请求头（B站 upos 必须桌面 UA + Referer，否则 403）；
#             ④ 探活同时判死站方应用层 JSON 错误页（{"code":404,...}）。
#   铁律不变：宁可返回空，也不把错误页当 url 交给播放器（那正是"有速度无画面"的成因）。
#
# v4（2026-12-04）：站方 Web 层大面积回血，只剩"网盘后端"这一环
#   已恢复：CMS 改回下发 .v 域（id 变成 4<32位md5>）；解析口 fys.lyyytv.cn 活了
#           （带参回 JSON，不再是超时），pid=16 是新活口（code 200/202 + baidu.con 载荷）；
#           4K 下载路由打通：/d/4/file/<32位md5>/<name> 返回 {"code":404,"msg":"下载文件解析
#           失败，请检查网盘内文件是否存在","url":""} —— url 字段就是网盘直链。
#   仍缺：网盘后端查不到文件（42 个 id 全扫，0 命中），故 4K 线仍无直链。
#   本版新增：4K 线优先走"直连路由"（_4k_direct_link），完全绕过解析口；
#             候选顺序按实测排（只有 /d/4/file/<32位md5>/<ASCII名> 能进网盘换链处理器，
#             中文名无论百分号编码还是原始 UTF-8 都会被 nginx 拦或走错分支）。
import base64
import json
import re
import socket
import threading
import time
import urllib.parse

import requests
from Crypto.Cipher import AES
from Crypto.Util.Padding import unpad

try:
    from base.spider import Spider
except ImportError:
    import sys
    sys.path.append('..')
    from base.spider import Spider

KEY = 'yingtan4k'
HOST = 'http://cms.lyyytv.cn'
CMS_KEY = 'wP5bvxoc3yv7FoBQENFZuAF0EUYr4LTy'

# 解析接口（fys + yjy 双口）
#   fys.lyyytv.cn  pid13 = 网页活口（qq/爱奇艺/B站/优酷 → api.69mzf.cn 完整正片）
#   yjy.lyyytv.cn  pid9  = 网页活口（4 平台全解出，稳定 ~1s）
# 两个口逐个试，任一解出即用；不同时间可能只有一个口活着，双口互为备份。
PARSE_API = 'http://fys.lyyytv.cn/api/index?appid=10001&videoUrl='
PARSE_APIS = (
    'http://fys.lyyytv.cn/api/index?appid=10001&videoUrl=',
    'http://yjy.lyyytv.cn/api/index?appid=10001&videoUrl=',
)
# 单次播放的解析总预算（秒）：解析口故障时，别把一次播放拖成几分钟
PARSE_BUDGET = 15
# pid 级负缓存：某口某 pid 返回**确定性失败**（WAF 防火墙页 / System Error /
# {"code":0,"msg":"解析失败"}）后，短期内不再试——这类响应不是瞬时抖动，
# 重试纯属白等。v6 之前 _dead_pids 定义了但从未接线，此处修复。
_dead_pids = {}
_DEAD_TTL = 300
# 级联备援：pid 优先级（两个解析口都按这个顺序试，pid 编号两口通用）
# 网页：13=fys活口、9=yjy活口 优先；7/5/8 远期轮换兜底。
# 4K：网盘文件已被站方删除（源地址/网盘路由全 404），任何 pid 都救不回，
#     保留级联 + 冷却避免每次白等。
PARSE_FALLBACK_WEB = (13, 9, 7, 5, 8)
PARSE_FALLBACK_4K = (8, 6, 7, 16)

# v7：显式(口,pid)候选对，活口优先。实测(2026-12-04)只有 fys13 / yjy9 能解出完整正片，
# 其余组合一律 code:0 解析失败。按顺序试，命中最前面的活口即返回，避免拿死口做无谓尝试。
# 元组第二项 = PARSE_APIS 索引(0=fys, 1=yjy)。
PARSE_COMBOS_WEB = (
    (0, 13), (1, 9),            # 活口：fys13、yjy9
    (0, 7),  (1, 7),            # 远期轮换兜底
    (0, 5),  (1, 5),
    (0, 8),  (1, 8),
    (0, 9),  (1, 13),           # 交叉兜底（口换个 pid 再试）
)
PARSE_COMBOS_4K = (
    (0, 8),  (1, 8),
    (0, 6),  (1, 6),
    (0, 7),  (1, 7),
    (0, 16), (1, 16),
)
# 同一集链接解析失败的负缓存（秒）：失效链接 2 分钟内秒回空，
# 不再每次点播都烧满 15 秒预算；换一集/换线路互不影响。
FAIL_CACHE_TTL = 120
_fail_cache = {}
HEADERS = {'User-Agent': 'okhttp/4.12.0'}
# 解析请求/回源头：对齐 JS 的 PH，避免 gzip 花屏
PARSE_HEADERS = {'User-Agent': 'okhttp/4.12.0', 'Accept-Encoding': 'identity'}
# 交给 TVBox 播放器请求直链用的头：必须是正常浏览器 UA，且不带 Accept-Encoding。
# 之前直接把 PARSE_HEADERS（identity + okhttp）交给播放器，云盘/CDN 收到异常头
# 会返回错误内容或被限速 —— 表现正是"有速度但播不出来"。
PLAYER_HEADERS = {
    'User-Agent': 'Mozilla/5.0 (Linux; Android 13; SM-S918B) AppleWebKit/537.36 '
                  '(KHTML, like Gecko) Chrome/120.0.0.0 Mobile Safari/537.36',
    'Accept': '*/*',
}

# 移动端 UA：爱奇艺/优酷的移动页对桌面 UA 反爬，机房 IP 更容易被拦
MOBILE_UA = ('Mozilla/5.0 (iPhone; CPU iPhone OS 16_6 like Mac OS X) '
             'AppleWebKit/605.1.15 (KHTML, like Gecko) Version/16.6 Mobile/15E148 Safari/604.1')
# 桌面 UA：B站 upos 直链实测「移动端 UA + Referer」一律 403，桌面 UA + Referer 才 200
DESKTOP_UA = ('Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 '
              '(KHTML, like Gecko) Chrome/120.0 Safari/537.36')

# ---------------- 原生直链提取（不依赖站方解析口） ----------------
# 2026-12-03 实测：站方把主域迁到 lyyytw.cn，但 DNS 还没发布（权威 NS 返 NXDOMAIN）；
# 新服务器上 *.lyyytw.cn 一律 503「DNS resolution failure」（nginx 上游指向自己都解析不了的域名）；
# 2026-12-04 按用户要求禁用原生提取：腾讯 preview=180、优酷等平台原生链
# 只有 3-6 分钟试看段，不是完整正片，留着会让人误以为片子坏了。
# 网页线路现在只走解析口（完整正片），拿不到就明确返回空。
NATIVE_ENABLE = 0
# 2026-12-04 修复：冷却按线路类型分开，互不误伤。
#   网页线路：不冷却（0）—— 站方网盘无关，qq/B站/优酷走活口随时能解，
#             绝不能因为 4K 失败被连累跳过（那正是之前"时好时坏"的根因）。
#   4K 线路：60 秒冷却 —— 网盘文件被删(code404)，短时不会恢复，
#             失败后一段时间内直接秒回空，不用每次白等 15 秒解析预算。
# 失败原因若哪天恢复，网页线路立即生效，4K 最多等 60 秒也会重试。
PARSE_DOWN_TTL = {'web': 0, '4k': 60}
_parse_down_until = {'web': 0.0, '4k': 0.0}

# baidu.con 前缀加密常量（对齐 yt4k.js）
DEC_PREFIX = 'https://baidu.con/'
# 瞬时抖动的单次小退避（秒）；确定性失败不再做多轮重试
PARSE_BACKOFF = 0.35
# 同一原始地址解析结果缓存窗口（秒）
PLAY_CACHE_TTL = 120

PAGE_LIMIT = 20
FILTER_NAMES = {
    'class': '类型', 'area': '地区', 'lang': '语言', 'year': '年份',
    'letter': '字母', 'by': '排序', 'sort': '顺序',
}
HOME_CACHE_TTL = 6 * 3600

_BASE64_RE = re.compile(r'(?:[A-Za-z0-9+/]{4})*(?:[A-Za-z0-9+/]{2}==|[A-Za-z0-9+/]{3}=)?')
_LDMAX_RE = re.compile(r'^https?://ldmax\.cooom/', re.I)
_MEDIA_RE = re.compile(r'\.(?:mp4|m3u8?|flv|avi|mkv|ts|mov|wmv|webm|m4v|mpd)$', re.I)
# HLS/DASH 直链：本身就能播，不需要走解析
_STREAM_RE = re.compile(r'\.(?:m3u8?|mpd)$', re.I)
# 4K 片源主机（ym4kjx 是主站，其余子域为历史/备用）
# 站方在 lyyytv.cn / lyyytw.cn 两个主域间迁移，两者都认
_4K_HOST_RE = re.compile(r'(?:^|\.)(?:ym4kjx|hd4kjx|sd4kjx|mm4kjx|mv4kjx|vk4kjx)\.lyyyt(?:v|w)\.cn$', re.I)

# 新/旧主域互兜：新域 lyyytw.cn 未生效时自动换回旧域 lyyytv.cn（反之亦然）
_DOMAIN_SWAP = (('lyyytw.cn', 'lyyytv.cn'), ('lyyytv.cn', 'lyyytw.cn'))
_dns_cache = {}

_home_cache = {}
_play_cache = {}


def _dns_ok(host):
    """轻量 DNS 探活：域名能否解析，带短缓存，避免每次播放都查 DNS。"""
    now = time.time()
    hit = _dns_cache.get(host)
    if hit and hit[1] > now:
        return hit[0]
    ok = False
    try:
        socket.getaddrinfo(host, 80)
        ok = True
    except Exception:
        pass
    _dns_cache[host] = (ok, now + 300)
    return ok


def fix_4k_host(url):
    """4K 直链域名互兜：当前主域 DNS 不通就换另一个主域，路径不变。"""
    if not is_http_url(url):
        return url
    parsed = urllib.parse.urlparse(text(url))
    host = (parsed.hostname or '').lower()
    if not _4K_HOST_RE.search(host):
        return url
    for bad, good in _DOMAIN_SWAP:
        if host.endswith('.' + bad) or host == bad:
            if not _dns_ok(host) and _dns_ok(host[:-len(bad)] + good):
                return url.replace(host, host[:-len(bad)] + good, 1)
    return url


def text(value):
    return '' if value is None else str(value).strip()


def page_of(value):
    m = re.match(r'\s*[+-]?\d+', '' if value is None else str(value))
    n = int(m.group(0)) if m else 0
    return max(1, n) if n else 1


def list_of(value):
    return value if isinstance(value, list) else []


def object_of(value):
    if isinstance(value, dict):
        return value
    if isinstance(value, str):
        try:
            parsed = json.loads(value)
        except Exception:
            return {}
        return parsed if isinstance(parsed, dict) else {}
    return {}


def get_json(url, headers=None, timeout=15):
    headers = HEADERS if headers is None else headers
    rsp = _get_with_pool(url, headers=headers, timeout=timeout, allow_redirects=True)
    try:
        data = object_of(rsp.json())
    except Exception:
        data = {}
    if not data:
        raise Exception('影探4K：接口未返回有效 JSON')
    return data


def cms(path, params=None):
    params = params or {}
    query = urllib.parse.urlencode(params)
    data = get_json('%s/api.php/app/%s?%s' % (HOST, path, query))
    code = data.get('code')
    if code is not None:
        try:
            ok = int(code) in (1, 200)
        except (TypeError, ValueError):
            ok = False
        if not ok:
            raise Exception('影探4K：CMS 请求失败')
    return data


def decode_base64(value):
    clean = re.sub(r'\s+', '', text(value))
    if not clean or not _BASE64_RE.fullmatch(clean):
        return None
    try:
        return base64.b64decode(clean)
    except Exception:
        return None


def decrypt_lvdou(value):
    """对齐 JS decUrlOne：lvdou+ → 前16 key/后16 iv AES/CBC/PKCS7"""
    original = text(value)
    if not original.startswith('lvdou+'):
        return original
    if not CMS_KEY:
        return original
    try:
        encrypted = decode_base64(original[6:])
        if not encrypted:
            return original
        key = CMS_KEY[:16].encode('utf-8')
        iv = CMS_KEY[16:32].encode('utf-8') if len(CMS_KEY) >= 32 else key
        cipher = AES.new(key, AES.MODE_CBC, iv)
        plain = unpad(cipher.decrypt(encrypted), AES.block_size)
        result = plain.decode('utf-8', errors='replace').strip()
        if result.startswith('http'):
            return result
    except Exception:
        pass
    return original


def is_http_url(value):
    try:
        parsed = urllib.parse.urlparse(text(value))
        return parsed.scheme in ('http', 'https') and bool(parsed.netloc)
    except Exception:
        return False


def is_site_url(value):
    if not is_http_url(value):
        return False
    host = (urllib.parse.urlparse(text(value)).hostname or '').lower()
    return host == 'lyyytv.cn' or host.endswith('.lyyytv.cn')


def is_ldmax_url(value):
    return bool(_LDMAX_RE.match(text(value)))


def decrypt_ldmax(value, depth=0):
    """兼容老加密：ldmax.cooom 前缀"""
    if depth > 5:
        return ''
    url = text(value)
    decoded = decode_base64(url)
    if decoded:
        url = re.sub(r'\s+', '', decoded.decode('utf-8', errors='replace'))
    if not is_ldmax_url(url):
        return url
    path = _LDMAX_RE.sub('', url)
    if len(path) <= 16:
        return ''
    try:
        key = path[:16][::-1].encode('utf-8')
        encrypted = decode_base64(path[16:])
        if not encrypted or len(encrypted) % 16:
            return ''
        cipher = AES.new(key, AES.MODE_CBC, key)
        plain = bytearray(cipher.decrypt(encrypted))
        pad = plain[-1]
        if 0 < pad <= 16:
            del plain[-pad:]
        result = bytes(plain).decode('utf-8', errors='replace').strip()
        return decrypt_ldmax(result, depth + 1) if is_ldmax_url(result) else result
    except Exception:
        return ''


def find_url(value):
    """对齐 JS findUrl：从解析响应 JSON 中挑出 url/playUrl/link/data.url"""
    if not isinstance(value, dict):
        return ''
    for key in ('url', 'playUrl', 'link'):
        v = value.get(key)
        if v:
            return text(v)
    return find_url(value.get('data'))


def resolve_parse(body):
    """
    对齐 JS resolveParse：
      1) JSON 包裹 → 取出 url
      2) https://baidu.con/ 前缀 → 前16位 key=iv，余下 base64 密文 AES/CBC/PKCS7
      3) 明文 URL
    """
    body = text(body)
    if not body:
        return ''

    candidate = body
    if body.startswith('{'):
        try:
            parsed = json.loads(body)
            found = find_url(parsed)
            if found:
                candidate = found
        except Exception:
            pass

    if candidate.startswith(DEC_PREFIX):
        rest = candidate[len(DEC_PREFIX):]
        if len(rest) <= 16:
            return ''
        key = rest[:16].encode('utf-8')
        cipher_b64 = rest[16:]
        # 优先按 base64 密文解密
        try:
            encrypted = base64.b64decode(cipher_b64, validate=False)
            cipher = AES.new(key, AES.MODE_CBC, key)
            plain = unpad(cipher.decrypt(encrypted), AES.block_size)
            result = plain.decode('utf-8', errors='replace').strip()
            if result.startswith('http'):
                return result
        except Exception:
            pass
        # 兜底：密文本身是 raw bytes
        try:
            raw = cipher_b64.encode('latin-1', errors='ignore')
            if raw and len(raw) % 16 == 0:
                cipher = AES.new(key, AES.MODE_CBC, key)
                plain = unpad(cipher.decrypt(raw), AES.block_size)
                result = plain.decode('utf-8', errors='replace').strip()
                if result.startswith('http'):
                    return result
        except Exception:
            pass
        return ''

    return candidate


def _bust(raw, salt=None):
    """给待解析地址加缓存穿透参数。

    实测：解析口按「源地址」缓存，缓存里的签名链过期后仍照发，
    于是续签拿到的还是那条死链。加一个无用参数即可让它重新签发，
    片子本身不变（路径 md5 不变，字节偏移不受影响）。
    """
    sep = '&' if '?' in raw else '?'
    return '%s%sv=%s' % (raw, sep, salt if salt is not None else int(time.time() * 1000))


def _parse_rsp_kind(body):
    """对解析口响应分类：
      ('ok', text)        —— 可进一步 resolve 的响应
      ('dead', reason)    —— 确定性失败（reason='html' 是口级死亡；'json' 是链接级失败）
      ('transient', '')   —— 瞬时抖动（网络异常/空响应），可小退避重试
    """
    t = text(body)
    if not t:
        return 'transient', ''
    s = t.lstrip()
    if s[:1] == '<':
        # WAF「网站防火墙」页 / ThinkPHP System Error 页 —— 对本请求是定死的
        return 'dead', 'html'
    if s[:1] == '{':
        try:
            data = json.loads(s)
        except Exception:
            return 'transient', ''
        url = find_url(data)
        if url and url.startswith('http'):
            return 'ok', t
        try:
            code = int(data.get('code'))
        except (TypeError, ValueError):
            code = -1
        # {"code":0,"msg":"解析失败"} / {"code":1001,...} 都是确定性失败
        if code not in (1, 200):
            return 'dead', 'json'
        return 'transient', ''
    return 'ok', t


def parse_url(raw, kind='web', deadline=None):
    """把原始地址拼到解析基址后请求，解出真实 URL。

    v6 重写：
    * pid 优先级按 kind 取 PARSE_FALLBACK_*，两个解析口 × 各 pid 组合成候选
      （fys13 → yjy9 → fys7 → yjy7 → ...），pid 编号两口通用；
    * 确定性失败（防火墙页 / System Error / {"code":0}）立即放弃该 (口,pid)
      并写入 _dead_pids 短期负缓存，不再做无谓的多轮重试；
    * 仅瞬时抖动（超时/空响应）做一次小退避重试；
    * 受总预算约束，超时快速失败。
    """
    if not raw:
        return ''
    if deadline is None:
        deadline = time.time() + PARSE_BUDGET
    now = time.time()
    bases = list(PARSE_APIS) or [PARSE_API]
    combos_cfg = PARSE_COMBOS_4K if kind == '4k' else PARSE_COMBOS_WEB
    # 口索引越界时跳过，保证配置里写死的索引永远安全
    combos = [(bases[bi], pid) for bi, pid in combos_cfg if bi < len(bases)]
    for base, pid in combos:
        if time.time() >= deadline:
            return ''
        host = urllib.parse.urlparse(base).hostname or base
        dead_until = _dead_pids.get((host, pid), 0)
        if dead_until > now:
            continue
        for attempt in (0, 1):
            left = deadline - time.time()
            if left <= 0:
                return ''
            if attempt:
                time.sleep(min(PARSE_BACKOFF, max(0.1, left)))
            src = _bust(raw) if (base, pid) == combos[-1] else raw
            target = '%s%s&parsesId=%d' % (base, urllib.parse.quote(src, safe="!'()*"), pid)
            try:
                rsp = requests.get(target, headers=PARSE_HEADERS,
                                   timeout=max(3, min(15, left)))
                if rsp.status_code != 200 or not rsp.text:
                    continue
                kind_rsp, body_reason = _parse_rsp_kind(rsp.text)
            except Exception:
                continue
            if kind_rsp == 'dead':
                # HTML 错误页（WAF 防火墙 / System Error）= 该口该 pid 整体不可用，
                # 短期负缓存；{"code":0,"msg":"解析失败"} 是**链接级**失败
                # （同一 pid 对别的链接能解出，实测），不能标死 pid，换下一候选即可。
                if body_reason == 'html':
                    _dead_pids[(host, pid)] = time.time() + _DEAD_TTL
                    if len(_dead_pids) > 64:
                        for key in list(_dead_pids)[:32]:
                            _dead_pids.pop(key, None)
                break
            if kind_rsp == 'ok':
                resolved = resolve_parse(body_reason)
                if resolved and resolved.startswith('http'):
                    return resolved
                break



# ---------------- IP 代理池（出口 IP 被风控时兜底） ----------------
# 实测：CMS 走 29 个不同中国 IP 代理 → 29/29 全通；代理池本身是有效的。
# 只在直连疑似被封（连接失败/超时/403/429）时才动用，平时零开销。
PROXY_POOL_ENABLE = 1
PROXY_POOL_SIZE = 20
PROXY_SOURCES = (
    'https://proxylist.geonode.com/api/proxy-list?country=CN&protocols=http%2Chttps'
    '&limit=200&page=1&sort_by=lastChecked&sort_type=desc',
)
_proxy_pool = []
_proxy_pool_lock = threading.Lock()
_proxy_checked = set()


def _proxy_candidates():
    out = []
    for src in PROXY_SOURCES:
        try:
            rsp = requests.get(src, timeout=12, headers={'User-Agent': 'Mozilla/5.0'})
            if rsp.status_code != 200:
                continue
            try:
                data = rsp.json()
            except Exception:
                continue
            for it in (data.get('data') or []):
                ip, port = it.get('ip'), it.get('port')
                if ip and port:
                    out.append('%s:%s' % (ip, port))
        except Exception:
            continue
    return out


def _acquire_proxy():
    """取一个探活过的代理；没有就返回 ''。"""
    if not PROXY_POOL_ENABLE:
        return ''
    with _proxy_pool_lock:
        if _proxy_pool:
            return _proxy_pool.pop(0)
    probe_url = 'http://cms.lyyytv.cn/api.php/app/nav?token='
    for p in _proxy_candidates():
        if p in _proxy_checked:
            continue
        _proxy_checked.add(p)
        try:
            pr = {'http': 'http://' + p, 'https': 'http://' + p}
            rsp = requests.get(probe_url, proxies=pr, timeout=8,
                               headers={'User-Agent': 'okhttp/4.12.0'})
            if rsp.status_code == 200:
                with _proxy_pool_lock:
                    _proxy_pool.append(p)
                    if len(_proxy_pool) >= PROXY_POOL_SIZE:
                        return _proxy_pool.pop(0)
        except Exception:
            continue
    with _proxy_pool_lock:
        return _proxy_pool.pop(0) if _proxy_pool else ''


def _get_with_pool(url, headers=None, timeout=15, **kw):
    """GET：直连优先；疑似被封 IP（连接失败/超时/403/429）时换代理重试。"""
    headers = headers if headers is not None else HEADERS
    try:
        rsp = requests.get(url, headers=headers, timeout=timeout, **kw)
        if rsp.status_code not in (403, 429):
            return rsp
    except Exception as e:
        last = e
        rsp = None
    for _ in range(3):
        proxy = _acquire_proxy()
        if not proxy:
            break
        try:
            pr = {'http': 'http://' + proxy, 'https': 'http://' + proxy}
            return requests.get(url, headers=headers, timeout=timeout, proxies=pr, **kw)
        except Exception:
            continue
    if rsp is not None:
        return rsp
    raise last


def _link_ok(url, headers=None, timeout=8):
    """校验直链真能取到媒体数据，而不是站方的错误页/停放页。

    原版把解析口的错误内容当 http url 交给播放器 → 播放器"有速度无画面"。
    这里在交出去之前先探一下，通不过就返回空。
    """
    headers = dict(headers or PLAYER_HEADERS)
    try:
        rsp = requests.get(url, headers=headers, timeout=timeout, stream=True,
                           allow_redirects=True)
        try:
            if rsp.status_code not in (200, 206):
                return False
            head = next(rsp.iter_content(1024), b'')
        finally:
            rsp.close()
        if not head:
            return False
        low = head[:400].lower()
        if b'<html' in low or b'<!doctype' in low:
            return False
        # 站方应用层的错误也是 JSON（{"code":404,"msg":"解析出错"}），同样不能给播放器
        if head[:1].strip() == b'{' and b'"code"' in low:
            return False
        try:
            if '暂时无法访问' in head[:400].decode('utf-8', 'ignore'):
                return False
        except Exception:
            pass
        return True
    except Exception:
        return False


class _LocalProxy(object):
    """4K 云盘直链是 15 分钟签名，过期即播不了。

    这里在本地起一个 Range 重发服务：播放器从 127.0.0.1 取流，
    上游签名过期时自动重新解析换一条新链，播放不中断。
    """
    _inst = None
    _cls_lock = threading.Lock()

    @classmethod
    def instance(cls):
        if cls._inst is None:
            with cls._cls_lock:
                if cls._inst is None:
                    cls._inst = cls()
        return cls._inst

    def __init__(self):
        self._srv = None
        self._port = 0
        self._items = {}
        self._seq = 0
        self._lock = threading.Lock()

    def _ensure(self):
        with self._lock:
            if self._srv is not None:
                return True
            try:
                import http.server as hs
                import socketserver
                outer = self

                class H(hs.BaseHTTPRequestHandler):
                    protocol_version = 'HTTP/1.1'

                    def log_message(self, *a):
                        pass

                    def do_HEAD(self):
                        outer._handle(self)

                    def do_GET(self):
                        outer._handle(self)

                class S(socketserver.ThreadingMixIn, hs.HTTPServer):
                    daemon_threads = True
                    allow_reuse_address = True

                self._srv = S(('127.0.0.1', 0), H)
                self._port = self._srv.server_address[1]
                threading.Thread(target=self._srv.serve_forever,
                                 kwargs={'poll_interval': 0.3}, daemon=True).start()
                return True
            except Exception:
                self._srv = None
                return False

    def register(self, url, raw, four_k):
        if not self._ensure():
            return ''
        item = {'url': url, 'raw': raw, 'four_k': four_k}
        with self._lock:
            self._seq += 1
            sid = '%08x' % ((self._seq * 2654435761) & 0xffffffff)
            self._items[sid] = item
            if len(self._items) > 16:
                for old in list(self._items)[:8]:
                    self._items.pop(old, None)
        return 'http://127.0.0.1:%d/s/%s' % (self._port, sid)

    def _renew(self, item):
        # 续签频率低；不用全局 _dead_pids，
        # 避免 4K 续签失败把网页 pid 标死（跨类型污染）。
        kind = '4k' if item.get('four_k') else 'web'
        got = parse_url(item['raw'], kind)
        if got and _link_ok(got):
            item['url'] = got
            return True
        return False

    def _handle(self, handler):
        try:
            parts = handler.path.split('?')[0].strip('/').split('/')
            if len(parts) != 2 or parts[0] != 's':
                raise ValueError('bad path')
            with self._lock:
                item = self._items.get(parts[1])
            if not item:
                raise ValueError('expired')
            rng = handler.headers.get('Range') or ''
            headers = dict(PLAYER_HEADERS)
            headers['Accept-Encoding'] = 'identity'
            if rng:
                headers['Range'] = rng
            resp = requests.get(item['url'], headers=headers, timeout=(10, 30),
                                stream=True, allow_redirects=True)
            if resp.status_code not in (200, 206):
                resp.close()
                # 上游多半是签名过期 → 续签后重试
                if not self._renew(item):
                    raise ValueError('renew failed')
                resp = requests.get(item['url'], headers=headers, timeout=(10, 30),
                                    stream=True, allow_redirects=True)
                if resp.status_code not in (200, 206):
                    resp.close()
                    raise ValueError('upstream bad')
            total = resp.headers.get('Content-Length')
            handler.send_response(206 if rng else 200)
            handler.send_header('Content-Type', resp.headers.get('Content-Type', 'video/mp4'))
            handler.send_header('Accept-Ranges', 'bytes')
            if total:
                handler.send_header('Content-Length', total)
            if rng and resp.headers.get('Content-Range'):
                handler.send_header('Content-Range', resp.headers['Content-Range'])
            handler.end_headers()
            if handler.command != 'HEAD':
                for chunk in resp.iter_content(65536):
                    if chunk:
                        handler.wfile.write(chunk)
                        handler.wfile.flush()
            resp.close()
        except (BrokenPipeError, ConnectionResetError):
            return
        except Exception:
            try:
                handler.send_response(502)
                handler.send_header('Content-Length', '0')
                handler.end_headers()
            except Exception:
                pass


def is_media_url(url):
    if not is_http_url(url):
        return False
    return bool(_MEDIA_RE.search(urllib.parse.urlparse(text(url)).path))


def is_stream_url(url):
    """已经是 m3u8/mpd 的直链，播放器能直接拉，无需解析。"""
    if not is_http_url(url):
        return False
    return bool(_STREAM_RE.search(urllib.parse.urlparse(text(url)).path))


def is_4k_source(url):
    """4K 线路：ym4kjx 下的 mp4/mkv 直链（站点本身 404，要走 parsesId=6 换链）。"""
    if not is_http_url(url):
        return False
    host = (urllib.parse.urlparse(text(url)).hostname or '').lower()
    if host and _4K_HOST_RE.search(host):
        return True
    # 主机名变了也能认：非 HLS 的直链媒体文件一律当 4K 片源
    return is_media_url(url) and not is_stream_url(url)


def home(extend=''):
    cache_key = '%s_home_%s' % (KEY, text(extend))
    cached = _home_cache.get(cache_key)
    if cached and cached[0] > time.time():
        return cached[1]
    data = cms('nav', {'token': ''})
    classes = []
    filters = {}
    for item in list_of(data.get('list')):
        if not isinstance(item, dict):
            continue
        if item.get('type_id') is None or not text(item.get('type_name')):
            continue
        tid = text(item['type_id'])
        classes.append({'type_id': tid, 'type_name': text(item['type_name'])})
        ext = object_of(item.get('type_extend'))
        groups = []
        for key, name in FILTER_NAMES.items():
            values = [v for v in (text(x) for x in text(ext.get(key)).split(',')) if v]
            values = list(dict.fromkeys(values))
            if values:
                groups.append({
                    'key': key,
                    'name': name,
                    'init': '',
                    'value': [{'n': '全部', 'v': ''}] + [{'n': v, 'v': v} for v in values],
                })
        if groups:
            filters[tid] = groups
    result = {'class': classes, 'filters': filters}
    if classes:
        _home_cache[cache_key] = (time.time() + HOME_CACHE_TTL, result)
    return result


def home_vod():
    data = cms('index_video', {'token': ''})
    vlist = []
    for item in list_of(data.get('list')):
        if isinstance(item, dict):
            vlist.extend(list_of(item.get('vlist')))
    return {'list': vlist}


def paginated(data, requested_page):
    lst = list_of(data.get('list'))
    raw_page = data.get('page')
    page = page_of(raw_page if raw_page is not None else requested_page)
    try:
        limit = int(data.get('limit') or 0)
    except (TypeError, ValueError):
        limit = 0
    if limit <= 0:
        limit = PAGE_LIMIT
    try:
        raw_pagecount = int(data.get('pagecount') or 0)
    except (TypeError, ValueError):
        raw_pagecount = 0
    has_pagecount = raw_pagecount > 0
    pagecount = raw_pagecount if has_pagecount else page + (1 if len(lst) >= limit else 0)
    try:
        raw_total = data.get('total')
        has_total = raw_total is not None and int(raw_total) >= 0
    except (TypeError, ValueError):
        has_total = False
    if has_pagecount and has_total:
        total = int(data.get('total'))
    else:
        total = (page - 1) * limit + len(lst) + (1 if pagecount > page else 0)
    data['page'] = page
    data['pagecount'] = pagecount
    data['limit'] = limit
    data['total'] = total
    data['list'] = lst
    return data


def category(tid, pg, extend):
    page = page_of(pg)
    tid = text(tid)
    if not tid:
        return paginated({'list': []}, page)
    extend = extend if isinstance(extend, dict) else {}
    params = {'tid': tid, 'pg': str(page), 'limit': '18'}
    for key in FILTER_NAMES:
        value = text(extend.get(key))
        if value and value != 'all':
            params[key] = value
    return paginated(cms('video', params), page)


def playlist(value):
    parts = []
    for entry in text(value).split('#'):
        sep = entry.find('$')
        if sep <= 0 or not text(entry[sep + 1:]):
            continue
        parts.append('%s$%s' % (text(entry[:sep]), decrypt_lvdou(entry[sep + 1:])))
    return '#'.join(parts)


def detail(ids):
    if not isinstance(ids, (list, tuple)):
        ids = [ids]
    lst = []
    for vid in ids:
        vid = text(vid)
        if not vid:
            continue
        data = cms('video_detail', {'id': vid}).get('data')
        if not isinstance(data, dict):
            continue
        players = data.get('vod_url_with_player')
        vod = {k: v for k, v in data.items() if k != 'vod_url_with_player'}
        names = text(vod.get('vod_play_from')).split('$$$')
        if isinstance(players, list):
            sources = players
        else:
            sources = [
                {'name': names[i] if i < len(names) else '', 'url': u}
                for i, u in enumerate(text(vod.get('vod_play_url')).split('$$$'))
            ]
        froms = []
        urls = []
        for index, source in enumerate(sources):
            if not isinstance(source, dict):
                continue
            url = playlist(source.get('url'))
            if not url:
                continue
            name = text(source.get('name')) or text(source.get('code')) or '线路%d' % (index + 1)
            froms.append(re.sub(r'[$#]', ' ', name))
            urls.append(url)
        vod['vod_play_from'] = '$$$'.join(froms)
        vod['vod_play_url'] = '$$$'.join(urls)
        lst.append(vod)
    return {'list': lst}


def search(key, pg):
    wd = text(key)
    page = page_of(pg)
    if not wd:
        return paginated({'list': []}, page)
    data = cms('search', {'text': wd, 'pg': str(page)})
    lst = []
    for item in list_of(data.get('list')):
        if isinstance(item, dict):
            lst.append({k: v for k, v in item.items() if k != 'type'})
    data['list'] = lst
    return paginated(data, page)


def _is_cloud_link(url):
    """云盘直链（联通云/天翼云/火山EOS…）—— 这类链接是带有效期的签名 URL。"""
    host = (urllib.parse.urlparse(text(url)).hostname or '').lower()
    return any(k in host for k in ('pan.wo.cn', 'telecomjs.com', 'qnlycc.cn',
                                  'cmecloud.cn', 'myqcloud.com', 'aliyuncs.com'))


def _media_alive(url, headers=None, timeout=10):
    """验证直链真能取到媒体数据（只把实测可拉的链交给播放器）。"""
    hdrs = dict(headers or PLAYER_HEADERS)
    try:
        rsp = requests.get(url, headers=hdrs, timeout=timeout, stream=True,
                           allow_redirects=True)
        try:
            if rsp.status_code not in (200, 206):
                return False
            head = next(rsp.iter_content(1024), b'')
        finally:
            rsp.close()
        if not head:
            return False
        low = head[:400].lower()
        if b'<html' in low or b'<!doctype' in low:
            return False
        if head[:1].strip() == b'{' and b'"code"' in low:
            return False
        return True
    except Exception:
        return False


def _native_bilibili(url):
    """B站：番剧 ep / BV 号 → 官方 playurl → mp4 直链（实测 206 可拉）。"""
    bv = ''
    try:
        headers = {'User-Agent': PLAYER_HEADERS['User-Agent'],
                   'Referer': 'https://www.bilibili.com/'}
        cid = ''
        ep_id = ''
        m_ep = re.search(r'/bangumi/play/ep(\d+)', url)
        m_ss = re.search(r'/bangumi/play/ss(\d+)', url)
        m_bv = re.search(r'(BV[0-9A-Za-z]{10})', url)
        if m_ep or m_ss:
            if m_ep:
                ep_id = m_ep.group(1)
                api = 'https://api.bilibili.com/pgc/view/web/season?ep_id=%s' % ep_id
            else:
                ep_id = ''
                api = ('https://api.bilibili.com/pgc/view/web/season?season_id=%s'
                       % m_ss.group(1))
            data = get_json(api)
            res = data.get('result') or data.get('data') or {}
            episodes = res.get('episodes') or []
            if not episodes:
                return ''
            cid = str(episodes[0].get('cid') or '')
            ep_id = str(episodes[0].get('id') or ep_id)
        elif m_bv:
            bv = m_bv.group(1)
            data = get_json('https://api.bilibili.com/x/web-interface/view?bvid=%s' % bv)
            info = data.get('data') or {}
            cid = str(info.get('cid') or '')
        else:
            return ''
        if not cid:
            return ''
        if ep_id:
            api = ('https://api.bilibili.com/pgc/player/web/playurl?ep_id=%s&cid=%s'
                   '&qn=80&fnval=4048&fourk=1&fnver=0' % (ep_id, cid))
        else:
            api = ('https://api.bilibili.com/x/player/playurl?bvid=%s&cid=%s'
                   '&qn=80&fnval=1&fnver=0' % (bv, cid))
        data = get_json(api, headers=headers)
        res = data.get('result') or data.get('data') or {}
        # CDN 节点随机且签名绑节点：逐个候选实测，取第一个真能拉的
        for item in (res.get('durl') or []):
            for candidate in [item.get('url')] + list(item.get('backup_url') or []):
                if not candidate or not candidate.startswith('http'):
                    continue
                if _media_alive(candidate, _play_headers(candidate)):
                    return candidate
    except Exception:
        return ''
    return ''


def _native_youku(url):
    """优酷：移动页内嵌 UPS 签名 mp4（实测 200 + ftypisom，expire=18000 秒）。"""
    try:
        m = re.search(r'id_([A-Za-z0-9=+/]+)', url)
        if not m:
            return ''
        vid = m.group(1)
        rsp = requests.get('https://m.youku.com/v_show/id_%s.html' % vid,
                           headers={'User-Agent': MOBILE_UA}, timeout=12)
        if rsp.status_code != 200:
            return ''
        page = urllib.parse.unquote(rsp.text or '')
        cands = []
        for cand in re.findall(r'https?://[^"\\\s<>,]+?\.mp4\?[^"\\\s<>,]+', page):
            if 'expire=' not in cand or cand in cands:
                continue
            cands.append(cand)
        # 按 duration 倒序（正片段最长），逐个实测
        def _dur(u):
            dm = re.search(r'duration=(\d+)', u)
            return int(dm.group(1)) if dm else 0
        cands.sort(key=_dur, reverse=True)
        for cand in cands[:4]:
            if _media_alive(cand, _play_headers(cand)):
                return cand
        return ''
    except Exception:
        return ''


def _native_tencent(url):
    """腾讯：getinfo → vi.ul.ui[].url + fn + ?vkey=fvkey 拼成真 mp4。

    2026-12-04 修复：ui.url 只是 CDN 域名模板（末尾是路径前缀），必须拼上
    vi.fn（文件名）和 ?vkey=vi.fvkey 才是可播直链。原版直接拿 ui.url 探活
    必然失败 → 腾讯线路返回空 → 播放器报"网络读取失败"。
    实测拼好后 4 个 CDN 全部 HTTP 200 拿到真 mp4（ftypmp42）。
    """
    try:
        m = re.search(r'/([0-9a-z]{8,})\.html', url)
        if not m:
            return ''
        vid = m.group(1)
        rsp = requests.get('https://vv.video.qq.com/getinfo?vids=%s&platform=11001&charge=0&otype=json' % vid,
                           headers={'User-Agent': PLAYER_HEADERS['User-Agent']}, timeout=12)
        body = rsp.text or ''
        idx = body.find('{')
        if idx < 0:
            return ''
        data = json.JSONDecoder().raw_decode(body[idx:])[0]
        vi = ((data.get('vl') or {}).get('vi') or [{}])[0]
        fn = text(vi.get('fn'))
        fvkey = text(vi.get('fvkey'))
        if not fn:
            return ''
        for item in ((vi.get('ul') or {}).get('ui') or []):
            base = text(item.get('url'))
            if not base.startswith('http'):
                continue
            # ui.url 末尾可能没有斜杠，拼 fn 前补齐
            full = base.rstrip('/') + '/' + fn
            if fvkey:
                full += '?vkey=' + fvkey
            if _media_alive(full, _play_headers(full)):
                return full
    except Exception:
        return ''
    return ''


def _play_headers(url):
    """按平台给播放器补请求头。

    实测：B站 upos 直链不带 Referer 直接 403（"Referer 根域"→206 可拉），
    优酷 UPS 链带不带都行。其余维持浏览器 UA + Accept。
    """
    headers = dict(PLAYER_HEADERS)
    host = (urllib.parse.urlparse(text(url)).hostname or '').lower()
    if 'bilivideo.com' in host or 'bilivideo.cn' in host or 'hdslb.com' in host:
        # 实测：移动端 UA 一律 403，必须桌面 UA + Referer
        headers['User-Agent'] = DESKTOP_UA
        headers['Referer'] = 'https://www.bilibili.com/'
    elif 'youku.com' in host or 'cibntv.net' in host:
        headers['Referer'] = 'https://v.youku.com/'
    return headers


# 4K 云盘直连路由（2026-12-04 实测）
# CMS 下发：/d/file/4<md5>/<name>        ← 把路由里的 4 拼进了 md5
# 真实下载：/d/<N>/file/<md5>/<name>     ← N=0..5 都进同一个处理器
# 响应形态：{"code":404,"msg":"下载文件解析失败，请检查网盘内文件是否存在","url":""}
#           网盘正常时 url 字段就是可播直链，可完全绕过解析口 fys。
# 另：nginx 对**百分号编码的中文文件名**直接 404，所以额外给一个 ASCII 名的候选。
_D4_RE = re.compile(r'^/d/file/(4?)([0-9a-f]{32})/(.+)$', re.I)
# 天翼路由：/d/ty/<数字id>/<name> —— 2026-12-04 新出现的形态，同样能进网盘换链处理器
_DTY_RE = re.compile(r'^/d/ty/(\d+)/(.+)$', re.I)


def _4k_direct_urls(url):
    """4K 云盘直连候选 URL 列表（纯直连，不经解析口）。"""
    parsed = urllib.parse.urlparse(text(url))
    path = parsed.path
    ascii_name = 'v.mp4'
    out = []
    scheme = parsed.scheme or 'http'
    host = parsed.netloc

    def _add(paths):
        for path in paths:
            cand = '%s://%s%s' % (scheme, host, path)
            if cand not in out:
                out.append(cand)

    m = _D4_RE.match(path)
    if m:
        prefix, md5, name = m.group(1), m.group(2), m.group(3)
        # 顺序有讲究：/d/4/file/<32位md5>/<ASCII名> 是唯一能进到"网盘换链"处理器的形态
        # （中文名无论百分号编码还是原始 UTF-8，前几种形态都会被 nginx 拦或走错分支）
        _add(('/d/4/file/%s/%s' % (md5, ascii_name),
              '/d/4/file/%s/%s' % (md5, name),
              '/d/file/%s%s/%s' % (prefix, md5, ascii_name),
              '/d/file/%s%s/%s' % (prefix, md5, name),
              '/d/file/%s/%s' % (md5, name)))
        return out
    m = _DTY_RE.match(path)
    if m:
        tid, name = m.group(1), m.group(2)
        _add(('/d/4/ty/%s/%s' % (tid, ascii_name),
              '/d/4/ty/%s/%s' % (tid, name),
              '/d/ty/%s/%s' % (tid, name)))
        return out
    return []


def _4k_direct_link(url):
    """4K 云盘直连：站点若在 JSON 的 url 字段给出网盘直链，直接取用（绕过解析口）。"""
    for cand in _4k_direct_urls(url):
        try:
            rsp = requests.get(cand, headers=dict(PLAYER_HEADERS), timeout=10)
            if rsp.status_code != 200:
                continue
            body = (rsp.text or '').strip()
            if not body.startswith('{'):
                continue
            data = json.loads(body)
            if not isinstance(data, dict):
                continue
            link = text(data.get('url')) or find_url(data.get('data')) or ''
            if link.startswith('http') and _link_ok(link, _play_headers(link)):
                return link
        except Exception:
            continue
    return ''


def _native_extract(url):
    """按站点分派原生提取；不认识或失败一律返回空。"""
    if not NATIVE_ENABLE or not url:
        return ''
    host = (urllib.parse.urlparse(text(url)).hostname or '').lower()
    try:
        if 'youku.com' in host:
            return _native_youku(url)
        if 'bilibili.com' in host:
            return _native_bilibili(url)
        if 'qq.com' in host:
            return _native_tencent(url)
    except Exception:
        return ''
    return ''


def play(play_id):
    """
    按线路类型分流解析：
      - 4K 直链（ym4kjx 的 mp4/mkv，源站本体 404/域名迁移）→ 解析口换链到
        联通云/天翼云/火山EOS 直链；这些是 15 分钟签名 URL，交给本地代理按需续签。
      - m3u8/mpd 直链 → 原样交给播放器，不解析。
      - 网页线路（腾讯/爱奇艺/芒果…）→ 解析口级联解析出 m3u8。

    铁律：**绝不把解析口的错误页当 url 交给播放器**（那正是"有速度无画面"的成因）。
    交出去之前先探活，通不过就返回空，让播放器明确报错而不是转圈。
    """
    global _parse_down_until
    original = decrypt_lvdou(play_id)
    if not original:
        return {'parse': 0, 'url': '', 'header': dict(PLAYER_HEADERS)}

    # 兼容老加密：ldmax 前缀先本地解密
    if is_ldmax_url(original):
        decrypted = decrypt_ldmax(original)
        if decrypted:
            original = decrypted

    deadline = time.time() + PARSE_BUDGET
    now = time.time()
    resolved = ''
    cached = _play_cache.get(original)
    if cached and cached[0] > now:
        resolved = cached[1]

    if not resolved:
        four_k = is_4k_source(original)
        if is_media_url(original) or is_stream_url(original):
            # 媒体直链：优先原样直出（线路里有时就是云盘直链）
            cand = fix_4k_host(original)
            if _link_ok(cand, _play_headers(cand)):
                resolved = cand
            elif not four_k and _link_ok(original, _play_headers(original)):
                resolved = original
        # 4K 云盘直连路由优先（绕过解析口，命中即走，代价最小）
        if not resolved and four_k:
            got = _4k_direct_link(original)
            if got:
                resolved = got
        # 站方解析口优先：解出的链（如 69mzf）通常是**完整正片**；其取流 CDN
        # 只对机房/被风控 IP 返回 403，真机干净 IP 可正常拉完整片。
        # 按线路类型分别冷却，互不误伤（4K 失败不能连累网页线路）。
        kind = '4k' if four_k else 'web'
        # 同一链接 2 分钟内解析失败过 → 跳过解析阶段秒回（直连路由仍会尝试）
        if (not resolved and time.time() >= _parse_down_until[kind]
                and _fail_cache.get(original, 0) <= now):
            got = parse_url(original, kind, deadline)
            if got and _link_ok(got, _play_headers(got)):
                resolved = got
            if not resolved:
                _parse_down_until[kind] = time.time() + PARSE_DOWN_TTL[kind]
                # 单链接负缓存：2 分钟内点同一集直接秒回，不重复白等
                _fail_cache[original] = time.time() + FAIL_CACHE_TTL
                if len(_fail_cache) > 64:
                    for key in list(_fail_cache)[:32]:
                        _fail_cache.pop(key, None)
        # 2026-12-04 按用户要求移除"原生提取试看兜底"：
        # 腾讯 preview=180、优酷等原生链只有 3-6 分钟试看段，不是完整正片，
        # 留着只会让人误以为片子坏了。现在网页线路只走解析口（完整正片），
        # 拿不到就明确返回空，让播放器报错而不是播个残缺试看。

    if not resolved:
        # 解析不出可播的直链 → 明确返回空，别拿错误页糊弄播放器
        return {'parse': 0, 'url': '', 'header': dict(PLAYER_HEADERS)}

    _play_cache[original] = (now + PLAY_CACHE_TTL, resolved)

    # 云盘签名链 15 分钟就过期 → 走本地代理，签名过期自动续签，播放不中断
    if _is_cloud_link(resolved):
        local = _LocalProxy.instance().register(resolved, original,
                                                is_4k_source(original))
        if local:
            return {'parse': 0, 'url': local, 'header': _play_headers(local)}
    return {'parse': 0, 'url': resolved, 'header': _play_headers(resolved)}


class Spider(Spider):
    def getName(self):
        return '🎬 影探4K'

    def init(self, extend=''):
        self.extend = extend or ''
        try:
            _LocalProxy.instance()._ensure()
        except Exception:
            pass

    def isVideoFormat(self, url):
        return is_media_url(url)

    def manualVideoCheck(self):
        return False

    def homeContent(self, filter):
        return home(self.extend)

    def homeVideoContent(self):
        return home_vod()

    def categoryContent(self, tid, pg, filter, extend):
        return category(tid, pg, extend)

    def detailContent(self, ids):
        return detail(ids)

    def searchContent(self, key, quick, pg='1'):
        return search(key, pg)

    def playerContent(self, flag, id, vipFlags):
        return play(id)

    def localProxy(self, param):
        return None

    def destroy(self):
        pass

    