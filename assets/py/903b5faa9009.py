# -*- coding: utf-8 -*-
# 影探4K：鱼壳 webhtv 站点注入用 Python Spider（多源框架保留，可插新源）。
# 用法：把本文件放到手机 /sdcard/py/影探4K.py，站点配置 api 填 file:///sdcard/py/影探4K.py
import base64
import json
import re
import threading
import time
import urllib.parse
from concurrent.futures import ThreadPoolExecutor, as_completed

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
# 同族 CMS 源（同一作者、同一套 AppYs 接口 + lvdou 加密）。
# 2026-11-27 云端实测 4ksj/dytt 两站暂时不可达；不可达的源自动跳过，不拖垮主站。
# 若某站用了独立密钥，在 SOURCE_KEYS 里按域名覆盖即可。
SOURCES = (
    ('影探', 'http://cms.lyyytv.cn'),
)  # 臻彩世界4K(cms4ksj)/电影天堂(cmsdytt) 已实测下线（2026-11-27 用户端验证），移除
SOURCE_KEYS = {}

# 解析接口（fys.lyyytv.cn 放映室）
# 2026-11 实测：老的 parsesId=3 记录已删除，接口直接 500
# （ErrorException in Parses.php line 63: Trying to get property 'url' of non-object）。
# 2026-11-26 复测：5/6 两条也死了（一律 {"code":0,"msg":"解析失败"}），
# 全量扫描 pid1~12 后确认新的活口：
#   7 = 网页线路（腾讯/爱奇艺/芒果/优酷/B站 等页面地址 → m3u8）
#   8 = 4K 直链（ym4kjx.lyyytv.cn 下的 mp4/mkv，源站本体已 404，
#       靠它换成联通云盘 tjdownload.pan.wo.cn / 天翼云 cloudcube.telecomjs.com 直链）
# 4K 兄弟子域（hd4kjx/sd4kjx/mm4kjx/mv4kjx/vk4kjx）全部 403，直连无门。
# 服务商隔段时间就换 pid（3→5/6→7/8），备援级联按序降级试。
PARSE_API = 'http://fys.lyyytv.cn/api/index?appid=10001&videoUrl='
PARSE_ID_WEB = 7
PARSE_ID_4K = 8
# 级联备援：主 pid 失败后依次降级（失败响应很快，代价小）
PARSE_FALLBACK_WEB = (7, 5, 8)
# 2026-12-01 实测当前 4K 活口为 16；只调整首选顺序，其余候选与自动扩口全部保留。
PARSE_FALLBACK_4K = (16, 8, 6, 7)
# 解析口自适应（2026-11-27 起）：不用再人工扫描换号。
# 每次解析给每个 parsesId 记成功/失败并动态排序级联；首选口挂了会自动
# 扫描生成新候选：从 1 往上逐个探测，活口自动入库，编号不设上限
# （超过 20 也能长到），连续 PARSE_SCAN_STOP 个"记录不存在"才收工。
#
# 2026-12-01 封 IP 事故修正：全量扫描（200 个 pid + 300 个 appid）本身就是
# 请求风暴，容易把自家出口 IP 打到对方风控上，越扫越封。因此：
#   * 扫描上限收紧（pid 60 / appid 60），且只有「级联全败」时才启动；
#   * 扫描结果负缓存（_dead_pids / _dead_appids），同一口不再反复试；
#   * 冷却从 600s 提到 1800s，避免连续触发；
#   * 失败时先退避再扫，不做无脑高频重试。
PARSE_PID_MIN = 1
PARSE_PID_MAX = 20          # 仅初始候选池大小，不是扫描上限
PARSE_SCAN_STOP = 5         # 越过已知最高编号后，连续空口几个就停止本轮扫描
# 扫描范围保持原来的 200：pid 会轮换（3→5/6→7/8→16…），砍范围会永远找不到活口。
# 防请求风暴靠「15 秒解析预算 + 负缓存」，不靠缩小搜索空间。
PARSE_SCAN_HARD_CAP = 200   # 保险丝，防止异常情况下无限扫
SCAN_COOLDOWN = 1800        # 全量扫描冷却（秒），只在级联全败时触发
# appid 换号自愈（10001→10002 之类）：全败时自动向上逐个试，编号无上限。
# 初始基线 = 当前 appid + APPID_SCAN_BASE；每发现一个有效 appid 基线就抬高，
# 越过基线后连续 PARSE_SCAN_STOP 个无效才收工，一轮最多扫 APPID_SCAN_CAP 个。
APPID_SCAN_BASE = 20
APPID_SCAN_STOP = 50   # appid 通常稀疏，连空容忍度给大些
APPID_SCAN_CAP = 300   # 同理：appid 也会换号，范围保持，交给预算收敛
# 单次播放最多尝试的解析口个数（失败响应都是秒回，代价小）
PARSE_MAX_TRIES = 6
# 单次播放的解析总时间预算（秒）。解析口实测会间歇 503，
# 没有预算的话级联能把一次播放拖到 1~2 分钟。
PARSE_BUDGET = 15
# 解析预算按线程隔离：后台巡检线程和前台播放线程各算各的，互不干扰
_tls = threading.local()
# 单次解析请求的超时上限（由 parse_with_fallback 按剩余预算和并发波数动态压低）
_timeout_cap = 30.0


def _set_deadline(seconds):
    _tls.deadline = (time.time() + seconds) if seconds else 0.0


def _budget_left():
    """本次解析还剩多少预算（秒）；<=0 表示预算耗尽。"""
    deadline = getattr(_tls, 'deadline', 0.0)
    if not deadline:
        return 999.0
    return deadline - time.time()
# 轮替并发只减少等待，不减少候选：已知口、PID 扩口、appid 换号仍走原完整流程。
PARSE_WORKERS = 8
# 解析口成绩的记忆窗口（秒）
_PID_STATS_TTL = 2 * 3600
_pid_stats = {}
HEADERS = {'User-Agent': 'okhttp/4.12.0'}
# 解析请求/回源头：对齐 JS 的 PH，避免 gzip 花屏
PARSE_HEADERS = {'User-Agent': 'okhttp/4.12.0', 'Accept-Encoding': 'identity'}

# baidu.con 前缀加密常量（对齐 yt4k.js）
DEC_PREFIX = 'https://baidu.con/'
# 解析重试轮数与退避基数（秒）
PARSE_ROUNDS = 3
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
_4K_HOST_RE = re.compile(r'(?:^|\.)(?:ym4kjx|hd4kjx|sd4kjx|mm4kjx|mv4kjx|vk4kjx)\.lyyytv\.cn$', re.I)

_home_cache = {}
_play_cache = {}


# ---------------- IP 代理池（自动生成，不限数量） ----------------
# 实测：29 个中国代理 → CMS 29/29 全通，解析口 fys 0/29（全部 503）。
#   ⇒ 代理池能绕开「单个出口 IP 被风控」，但对「站方上游挂了」无效。
# 所以做成**按需**：直连出现连接失败/超时/403/429 时才拉池子换 IP 重建；
# 503 属于站方上游故障，换 IP 也没用，直接快速失败不浪费预算。
#
# 池子特点：
#   * 自动生成：从多个免费代理源分页抓取，**不设数量上限**
#   * 常驻补充：后台线程持续抓新代理 + 探活，随时可用
#   * 用坏即换：某个代理实际请求失败（403/超时）立刻踢掉换下一个
PROXY_POOL_ENABLE = 1         # 总开关
PROXY_POOL_SIZE = 0          # 0 = 不限（池子里有多少留多少）
PROXY_POOL_MAX = 0           # 0 = 不限候选（全量探测）
PROXY_CHECK_TIMEOUT = 6       # 探活超时
PROXY_TOPUP_INTERVAL = 60     # 后台补充间隔（秒）
PROXY_PAGES = 12             # 每个源一次最多翻几页
PROXY_SOURCES = (
    ('geonode', 'https://proxylist.geonode.com/api/proxy-list?country=CN&protocols=http%2Chttps'
                '&limit=200&page={page}&sort_by=lastChecked&sort_type=desc'),
    ('ip3366', 'https://proxy.ip3366.net/free/?action=china&page={page}'),
)


class _ProxyPool:
    """中国代理池：分页抓取 → 并发探活 → 轮换使用 → 后台持续补充。

    数量不设上限：抓到的活着代理全部收进池子，用一个少一个后台补一个。
    """

    def __init__(self):
        self.lock = threading.Lock()
        self.alive = []            # 可用代理 'ip:port'
        self.dead = set()          # 已确认不可用
        self.checked = set()       # 已探活过
        self.index = 0
        self.building = False
        self.topup = False

    # -- 抓取 ------------------------------------------------------------- #
    def _candidates(self):
        out = []
        for _name, tpl in PROXY_SOURCES:
            for page in range(1, PROXY_PAGES + 1):
                try:
                    # 注意：URL 里含 %2C 这类百分号编码，不能用 % 格式化
                    rsp = requests.get(tpl.replace('{page}', str(page)), timeout=12,
                                       headers={'User-Agent': 'Mozilla/5.0'})
                    if rsp.status_code != 200 or not rsp.text:
                        break
                except Exception:
                    break
                found = self._parse_proxies(rsp.text)
                out.extend(found)
                if not found:
                    break
        # 去重并保持顺序
        seen = set()
        uniq = []
        for p in out:
            if p not in seen:
                seen.add(p)
                uniq.append(p)
        return uniq

    @staticmethod
    def _parse_proxies(body):
        """从代理源响应里抽出 ip:port。

        geonode 是 JSON：{"data":[{"ip":"1.2.3.4","port":"8080",...}]}
        ip3366 是 HTML 表格：<td>1.2.3.4</td><td>8080</td> 或 "1.2.3.4:8080"
        """
        found = []
        # 1) JSON
        try:
            data = json.loads(body)
            if isinstance(data, dict) and isinstance(data.get('data'), list):
                for it in data['data']:
                    if not isinstance(it, dict):
                        continue
                    ip = str(it.get('ip') or '').strip()
                    port = str(it.get('port') or '').strip()
                    if ip and port:
                        found.append('%s:%s' % (ip, port))
        except Exception:
            pass
        # 2) 文本里的 ip:port / ip port
        if not found:
            for m in re.finditer(r'(\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3})[:|\s](\d{2,5})',
                                 body):
                found.append('%s:%s' % (m.group(1), m.group(2)))
        # 3) JSON 里的 ip 与 port 分处两处（兜底）
        if not found:
            ips = re.findall(r'"ip"\s*:\s*"(\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3})"', body)
            ports = re.findall(r'"port"\s*:\s*"?(\d{2,5})"?', body)
            for ip, port in zip(ips, ports):
                found.append('%s:%s' % (ip, port))
        return [p for p in found
                if not p.startswith('0.') and not p.startswith('127.')]

    def _probe(self, proxy, url):
        try:
            pr = {'http': 'http://' + proxy, 'https': 'http://' + proxy}
            rsp = requests.get(url, proxies=pr, timeout=PROXY_CHECK_TIMEOUT,
                               headers={'User-Agent': 'okhttp/4.12.0',
                                        'Range': 'bytes=0-511'},
                               stream=True, allow_redirects=True)
            try:
                return rsp.status_code in (200, 206)
            finally:
                rsp.close()
        except Exception:
            return False

    # -- 建池 / 补池 ------------------------------------------------------ #
    def build(self, probe_url):
        """抓候选并探活，补充到池子（不设上限）。"""
        with self.lock:
            if self.building:
                return list(self.alive)
            self.building = True
        try:
            cands = self._candidates()
            if PROXY_POOL_MAX:
                cands = cands[:PROXY_POOL_MAX]
            fresh = []
            for c in cands:
                if c in self.checked or c in self.dead:
                    continue
                self.checked.add(c)
                fresh.append(c)
            alive = []
            if fresh:
                workers = min(32, len(fresh))
                with ThreadPoolExecutor(max_workers=workers) as pool:
                    for p, ok in zip(fresh, pool.map(lambda c: self._probe(c, probe_url), fresh)):
                        if ok:
                            alive.append(p)
                        else:
                            self.dead.add(p)
            with self.lock:
                for p in alive:
                    if p not in self.alive:
                        self.alive.append(p)
                if PROXY_POOL_SIZE and len(self.alive) > PROXY_POOL_SIZE:
                    self.alive = self.alive[-PROXY_POOL_SIZE:]
                return list(self.alive)
        finally:
            with self.lock:
                self.building = False

    def acquire(self, probe_url):
        """取一个可用代理；池空则现建；返回空串表示没有可用代理。"""
        if not PROXY_POOL_ENABLE:
            return ''
        with self.lock:
            if self.alive:
                self.index = (self.index + 1) % len(self.alive)
                return self.alive[self.index]
        alive = self.build(probe_url)
        if not alive:
            return ''
        with self.lock:
            self.index = 1 % len(alive)
            return alive[self.index]

    def drop(self, proxy):
        """某个代理实际用失败了：踢掉。"""
        if not proxy:
            return
        with self.lock:
            self.dead.add(proxy)
            if proxy in self.alive:
                self.alive.remove(proxy)

    # -- 后台常驻补充 ------------------------------------------------------ #
    def start_topup(self, probe_url):
        """后台线程：持续抓新代理补池，数量不设上限。"""
        if self.topup:
            return
        self.topup = True

        def loop():
            while True:
                time.sleep(PROXY_TOPUP_INTERVAL)
                try:
                    self.build(probe_url)
                except Exception:
                    pass
        threading.Thread(target=loop, daemon=True).start()


_proxy_pool = _ProxyPool()


PROXY_CHECK_URL = 'http://cms.lyyytv.cn/api.php/app/nav?token='   # 探活目标（便宜、稳定）
PROXY_ROUND_TRY = 0           # 0 = 不限次换 IP（一直重试到预算耗尽）


def _is_ip_block(status, err=None):
    """判断这次失败像不像「出口 IP 被风控」。"""
    if status in (403, 405, 429):
        return True
    if err and ('ConnectionError' in err or 'Timeout' in err
                or 'ProxyError' in err or 'reset by peer' in err):
        return True
    return False


def _http_get(url, headers=None, timeout=15, expect=(200,), max_proxy_try=0, **kw):
    """带代理池回落的 GET —— 拿不到期望状态就换 IP 一直重试。

    * 直连优先（平时零开销，不建池）
    * 状态码不在 expect（403/503/206 拿不到…）或连接失败 → 从自动生成的
      代理池里换 IP 重试，**不限次数**（max_proxy_try=0 时不限，受解析预算约束）
    * 池子空了会自动重建；后台线程持续补充新代理
    """
    headers = headers if headers is not None else HEADERS
    expect = tuple(expect or ())
    rsp = None
    try:
        rsp = requests.get(url, headers=headers, timeout=timeout, **kw)
        if not expect or rsp.status_code in expect:
            return rsp
    except Exception as e:
        if not _is_ip_block(None, type(e).__name__ + str(e)):
            raise
        rsp = None
    # ---- 没拿到期望状态：换 IP 重试（不限次，受预算约束） ----
    _proxy_pool.start_topup(PROXY_CHECK_URL)
    # 403/405/429 或连接失败 = 这个出口 IP 被风控 → 换 IP 一直重试（满 timeout）
    # 5xx = 站方上游故障 → 换 IP 也一直重试，但用短超时，让预算内能多试几个 IP
    hard = rsp is None or rsp.status_code in (403, 405, 429)
    tries = 0
    while True:
        proxy = _proxy_pool.acquire(PROXY_CHECK_URL)
        if not proxy:
            break
        tries += 1
        try:
            pr = {'http': 'http://' + proxy, 'https': 'http://' + proxy}
            tmo = timeout if hard else max(3, min(timeout, 6))
            rsp2 = requests.get(url, headers=headers, timeout=tmo,
                                proxies=pr, **kw)
            if not expect or rsp2.status_code in expect:
                return rsp2
            _proxy_pool.drop(proxy)      # 这个 IP 也不行，换下一个
        except Exception:
            _proxy_pool.drop(proxy)
        if max_proxy_try and tries >= max_proxy_try:
            break
        if PROXY_ROUND_TRY and tries >= PROXY_ROUND_TRY:
            break
        if _budget_left() <= 0:
            break
    if rsp is not None:
        return rsp
    raise RuntimeError('请求失败且无可用代理')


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
    rsp = _http_get(url, headers=headers, timeout=timeout, expect=(200,), allow_redirects=True)
    try:
        data = object_of(rsp.json())
    except Exception:
        data = {}
    if not data:
        raise Exception('影探4K：接口未返回有效 JSON')
    return data


def cms(path, params=None, src=0, timeout=15):
    params = params or {}
    query = urllib.parse.urlencode(params)
    host = SOURCES[src][1] if 0 <= src < len(SOURCES) else HOST
    data = get_json('%s/api.php/app/%s?%s' % (host, path, query), timeout=timeout)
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


def parse_url_once(raw, parse_id=PARSE_ID_WEB, api_base=None):
    """单轮解析（不重试、不退避），用于续签/探活这种要求快回的场景。"""
    if not raw:
        return ''
    target = '%s%s&parsesId=%d' % (api_base or PARSE_API, urllib.parse.quote(raw, safe="!'()*"), parse_id)
    try:
        rsp = _http_get(target, headers=PARSE_HEADERS, expect=(200,),
                       timeout=max(3, min(20, _budget_left() or 20)))
        if rsp.status_code == 200 and rsp.text:
            resolved = resolve_parse(rsp.text)
            if resolved and resolved.startswith('http'):
                return resolved
    except Exception:
        pass
    return ''


def parse_url(raw, parse_id=PARSE_ID_WEB, api_base=None):
    """把原始地址拼到解析基址后请求，解出真实 URL；parse_id 选解析器编号。"""
    if not raw:
        return ''
    target = '%s%s&parsesId=%d' % (api_base or PARSE_API, urllib.parse.quote(raw, safe="!'()*"), parse_id)
    for rnd in range(PARSE_ROUNDS):
        if rnd > 0:
            time.sleep(rnd * PARSE_BACKOFF)
        left = _budget_left()
        if left <= 0:
            return ''
        try:
            rsp = _http_get(target, headers=PARSE_HEADERS, expect=(200,),
                       timeout=max(3, min(30, left, _timeout_cap)))
            if rsp.status_code == 200 and rsp.text:
                resolved = resolve_parse(rsp.text)
                if resolved and resolved.startswith('http'):
                    return resolved
        except Exception:
            pass
    return ''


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


def split_src(value):
    """vod_id / type_id 的源前缀：'1:23' → (1, '23')；无前缀默认影探主站。"""
    v = text(value)
    if len(v) > 2 and v[0].isdigit() and v[1] == ':':
        src = int(v[0])
        if 0 <= src < len(SOURCES):
            return src, v[2:]
    return 0, v


def tag_vods(items, src):
    """副源条目：vod_id 加源前缀，备注标来源，主源原样。"""
    out = []
    for item in items:
        if not isinstance(item, dict):
            continue
        item = dict(item)
        if src and item.get('vod_id') is not None:
            item['vod_id'] = '%d:%s' % (src, text(item['vod_id']))
            item['vod_remarks'] = ('%s %s' % (SOURCES[src][0], text(item.get('vod_remarks')))).strip()
        out.append(item)
    return out


def _home_classes(src):
    """拉一个源的分类与筛选；失败抛异常由上层跳过。"""
    data = cms('nav', {'token': ''}, src=src, timeout=8)
    classes = []
    filters = {}
    for item in list_of(data.get('list')):
        if not isinstance(item, dict):
            continue
        if item.get('type_id') is None or not text(item.get('type_name')):
            continue
        tid = '%d:%s' % (src, text(item['type_id']))
        name = text(item['type_name'])
        if src:
            name = '%s·%s' % (SOURCES[src][0], name)
        classes.append({'type_id': tid, 'type_name': name})
        ext = object_of(item.get('type_extend'))
        groups = []
        for key, label in FILTER_NAMES.items():
            values = [v for v in (text(x) for x in text(ext.get(key)).split(',')) if v]
            values = list(dict.fromkeys(values))
            if values:
                groups.append({
                    'key': key, 'name': label, 'init': '',
                    'value': [{'n': '全部', 'v': ''}] + [{'n': v, 'v': v} for v in values],
                })
        if groups:
            filters[tid] = groups
    return classes, filters


def home(extend=''):
    cache_key = '%s_home_%s' % (KEY, text(extend))
    cached = _home_cache.get(cache_key)
    if cached and cached[0] > time.time():
        return cached[1]
    classes, filters = [], {}
    for src in range(len(SOURCES)):
        try:
            cls, flt = _home_classes(src)
        except Exception:
            continue  # 死源跳过
        classes.extend(cls)
        filters.update(flt)
    result = {'class': classes, 'filters': filters}
    if classes:
        _home_cache[cache_key] = (time.time() + HOME_CACHE_TTL, result)
    return result


def home_vod():
    vlist = []
    for src in range(len(SOURCES)):
        try:
            data = cms('index_video', {'token': ''}, src=src, timeout=8)
        except Exception:
            continue
        items = []
        for item in list_of(data.get('list')):
            if isinstance(item, dict):
                items.extend(list_of(item.get('vlist')))
        vlist.extend(tag_vods(items[:10], src))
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
    src, real_tid = split_src(tid)
    if not real_tid:
        return paginated({'list': []}, page)
    extend = extend if isinstance(extend, dict) else {}
    params = {'tid': real_tid, 'pg': str(page), 'limit': '18'}
    for key in FILTER_NAMES:
        value = text(extend.get(key))
        if value and value != 'all':
            params[key] = value
    data = paginated(cms('video', params, src=src), page)
    data['list'] = tag_vods(data['list'], src)
    return data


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
        src, real_id = split_src(vid)
        if not real_id:
            continue
        try:
            data = cms('video_detail', {'id': real_id}, src=src).get('data')
        except Exception:
            continue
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
        raw_urls = []
        for index, source in enumerate(sources):
            if not isinstance(source, dict):
                continue
            # 官方字段：作者换解析基址时会在这里下发（平时为 null）
            adopt_parse_api(source.get('parse_api'))
            raw = playlist(source.get('url'))
            if not raw:
                continue
            name = text(source.get('name')) or text(source.get('code')) or '线路%d' % (index + 1)
            froms.append(re.sub(r'[$#]', ' ', name))
            urls.append(raw)
            raw_urls.extend(x.split('$', 1)[1] for x in raw.split('#')
                            if '$' in x and x.split('$', 1)[1])
        # 记录同一部片的全部线路：某条被封时自动换线
        for raw in raw_urls:
            _sibling_lines[raw] = list(raw_urls)
        # 预热：后台先把 4K 线解析好存进缓存。点播放时直接用，
        # 解析口临时 503（实测它会间歇性挂）也不至于开不了播。
        if raw_urls:
            threading.Thread(target=_warm_lines, args=(raw_urls,), daemon=True).start()
            _start_refresher()      # 后台巡检：站方恢复后自动补签
        vod['vod_play_from'] = '$$$'.join(froms)
        vod['vod_play_url'] = '$$$'.join(urls)
        vod['vod_id'] = '%d:%s' % (src, real_id)
        lst.append(vod)
    return {'list': lst}


def search(key, pg):
    wd = text(key)
    page = page_of(pg)
    if not wd:
        return paginated({'list': []}, page)
    merged = []
    pagecount = page
    total = 0
    for src in range(len(SOURCES)):
        try:
            data = paginated(cms('search', {'text': wd, 'pg': str(page)}, src=src, timeout=10), page)
        except Exception:
            continue  # 死源跳过
        items = [{k: v for k, v in it.items() if k != 'type'}
                 for it in data['list'] if isinstance(it, dict)]
        merged.extend(tag_vods(items, src))
        pagecount = max(pagecount, data.get('pagecount', page))
        total += data.get('total', 0)
    return {'list': merged, 'page': page, 'pagecount': pagecount,
            'limit': PAGE_LIMIT, 'total': total}


# 解析基址池：默认 fys；播放行里发现新解析前缀会自动加入，按成绩排序
_extra_parse_apis = []


def split_embedded_parse(raw):
    """识别播放行自带的解析前缀（…videoUrl= / ?url= / &url= 形式）。
    命中返回 (解析基址, 真实地址)；否则返回 (None, 原地址)。"""
    if not raw or not raw.startswith('http'):
        return None, raw
    for marker in ('videoUrl=', '?url=', '&url='):
        idx = raw.find(marker)
        if idx > 0:
            inner = raw[idx + len(marker):]
            if inner.startswith('http') or '%3a' in inner[:16].lower():
                return raw[:idx + len(marker)], urllib.parse.unquote(inner)
    return None, raw


def adopt_parse_api(base):
    base = text(base)
    if base.startswith('http') and base != PARSE_API and base not in _extra_parse_apis:
        _extra_parse_apis.append(base)


def _ranked_apis():
    now = time.time()
    apis = list(_extra_parse_apis) + [PARSE_API]
    return sorted(apis, key=lambda b: -_pid_score('api:' + b, now))


def _pid_score(pid, now):
    """成绩 = 窗口内 ok/(ok+bad)；未知或过期口给中性分 0.5，排中间。"""
    st = _pid_stats.get(pid)
    if not st:
        return 0.5
    if now - st.get('ts', 0) > _PID_STATS_TTL:
        return 0.5
    tries = st.get('ok', 0) + st.get('bad', 0)
    return st['ok'] / tries if tries else 0.5


_alive_pids = {}   # 自动扫描确认存在的口：pid -> 时间戳
_dead_pids = {}    # 确认不存在的口：pid -> 时间戳（负缓存，避免反复试）
_dead_appids = {}  # 同上，appid 维度
_DEAD_TTL = 1800   # 负缓存有效期：服务商会换号，过期后允许重试
_last_scan = 0.0


def probe_pid(raw, pid, api_base=None):
    """主动探测一个口：ok=解出链接；fail=口存在但没解出这条；missing=口不存在(500/异常)。"""
    target = '%s%s&parsesId=%d' % (api_base or PARSE_API,
                                   urllib.parse.quote(raw, safe="!'()*"), pid)
    try:
        rsp = _http_get(target, headers=PARSE_HEADERS, expect=(200,),
                       timeout=max(3, min(20, _budget_left() or 20)))
        if rsp.status_code != 200:
            return 'missing', ''
        resolved = resolve_parse(rsp.text or '')
        if resolved and resolved.startswith('http'):
            return 'ok', resolved
        return 'fail', ''   # 例如 {"code":0,"msg":"解析失败"}：口在，只是这条没解出来
    except Exception:
        return 'missing', ''


def auto_discover(raw, api_base=None):
    """原 PID 自动扩口规则不变，仅把每批探测并发执行。
    口存在仍抬高基线，越过基线后仍按连续空口数停止，扫描编号上限不缩减。"""
    global _last_scan
    now = time.time()
    if now - _last_scan < SCAN_COOLDOWN:
        return ''
    _last_scan = now
    baseline = max([PARSE_PID_MAX] + list(_alive_pids))
    misses = 0
    pid = 1
    while pid <= PARSE_SCAN_HARD_CAP:
        if _budget_left() <= 0:
            break
        if pid > baseline and misses >= PARSE_SCAN_STOP:
            break
        batch = []
        while pid <= PARSE_SCAN_HARD_CAP and len(batch) < PARSE_WORKERS:
            if pid > baseline and misses >= PARSE_SCAN_STOP:
                break
            if not (pid in _alive_pids and now - _alive_pids[pid] < _PID_STATS_TTL):
                batch.append(pid)
            pid += 1
        if not batch:
            continue
        with ThreadPoolExecutor(max_workers=len(batch)) as pool:
            futures = {pool.submit(probe_pid, raw, p, api_base): p for p in batch}
            results = [(futures[f], f.result()) for f in as_completed(futures)]
        for p, (status, resolved) in sorted(results):
            st = _pid_stats.setdefault(p, {'ok': 0, 'bad': 0, 'ts': now})
            st['ts'] = now
            if status == 'ok':
                st['ok'] += 1
                _alive_pids[p] = now
                baseline = max(baseline, p)
                misses = 0
                if resolved:
                    return resolved
            elif status == 'fail':
                st['bad'] += 1
                baseline = max(baseline, p)
                misses = 0
            else:
                st['bad'] += 1
                _dead_pids[p] = now      # 负缓存：这个口不存在，别再试
                if p > baseline:
                    misses += 1
    return ''


_last_appid_scan = 0.0
_alive_appids = {}   # 自动确认有效的 appid：appid -> 时间戳


def auto_discover_appid(raw):
    """appid 自动换号自愈规则不变，仅分批并发探测。
    有效号仍接管基址并抬高基线，越过基线后的停止条件和扫描范围均不缩减。"""
    global _last_appid_scan
    now = time.time()
    m = re.search(r'appid=(\d+)', PARSE_API)
    if not m or now - _last_appid_scan < SCAN_COOLDOWN:
        return ''
    _last_appid_scan = now
    current = int(m.group(1))
    baseline = max([current + APPID_SCAN_BASE] + list(_alive_appids))
    pids = sorted(_alive_pids) or [PARSE_ID_WEB, PARSE_ID_4K]
    misses = 0
    appid = current

    def probe_appid(number):
        candidate = re.sub(r'appid=\d+', 'appid=%d' % number, PARSE_API)
        attempts = []
        for pid in pids[:3]:
            status, resolved = probe_pid(raw, pid, candidate)
            attempts.append((pid, status, resolved))
            if status in ('missing', 'ok'):
                break
        return number, candidate, attempts

    while appid - current <= APPID_SCAN_CAP:
        if _budget_left() <= 0:
            break
        if appid > baseline and misses >= APPID_SCAN_STOP:
            break
        batch = []
        while appid - current <= APPID_SCAN_CAP and len(batch) < PARSE_WORKERS:
            if appid > baseline and misses >= APPID_SCAN_STOP:
                break
            if not (appid == current or (appid in _alive_appids
                    and now - _alive_appids[appid] < _PID_STATS_TTL)):
                batch.append(appid)
            appid += 1
        if not batch:
            continue
        with ThreadPoolExecutor(max_workers=len(batch)) as pool:
            futures = [pool.submit(probe_appid, number) for number in batch]
            results = [f.result() for f in as_completed(futures)]
        for number, candidate, attempts in sorted(results):
            valid = False
            for pid, status, resolved in attempts:
                if status == 'missing':
                    break
                valid = True
                adopt_parse_api(candidate)
                _alive_appids[number] = now
                baseline = max(baseline, number)
                misses = 0
                st = _pid_stats.setdefault('api:' + candidate, {'ok': 0, 'bad': 0, 'ts': now})
                st['ts'] = now
                if status == 'ok':
                    st['ok'] += 1
                    _alive_pids[pid] = now
                    return resolved
                st['bad'] += 1
            if not valid:
                _dead_appids[number] = now
                if number > baseline:
                    misses += 1
    return ''


def _ranked_pids(primary):
    """原级联顺序打底 + 全量 1~N 候选，按最近成绩从高到低排序。"""
    now = time.time()
    seen = list(primary)
    extra = list(_alive_pids) + [k for k in _pid_stats if isinstance(k, int)]
    extra += list(range(PARSE_PID_MIN, PARSE_PID_MAX + 1))
    for pid in sorted(set(extra)):
        if pid not in seen:
            seen.append(pid)
    return sorted(seen, key=lambda p: -_pid_score(p, now))


def _try_pid(raw, pid, now, api_base=None):
    """试一个解析口并记成绩（pid 与基址分别记），成功返回链接。"""
    st = _pid_stats.setdefault(pid, {'ok': 0, 'bad': 0, 'ts': 0.0})
    ast = _pid_stats.setdefault('api:' + (api_base or PARSE_API),
                                {'ok': 0, 'bad': 0, 'ts': 0.0})
    resolved = parse_url(raw, pid, api_base)
    st['ts'] = ast['ts'] = now
    if resolved:
        st['ok'] += 1
        ast['ok'] += 1
        # 记下这次成功的口，续签时优先用同一个口换同一条云盘链路
        _good_pid[raw] = (pid, api_base or PARSE_API)
        return resolved
    st['bad'] += 1
    ast['bad'] += 1
    return ''


def parse_with_fallback(raw, primary):
    """基址 × parsesId 双层级联，已知候选并发轮替，先成功者直接返回。
    候选数量、成绩排序、自动扩 PID 和自动换 appid 均保持原规则，不砍自愈流程。"""
    global _timeout_cap
    now = time.time()
    ranked = _ranked_pids(primary)
    for ai, base in enumerate(_ranked_apis()):
        limit = len(ranked) if ai == 0 else PARSE_MAX_TRIES
        candidates = ranked[:limit]
        # 预算不够时只跑最靠前的候选，别把一次播放拖成几分钟
        if _budget_left() <= 0:
            break
        if len(candidates) > 12 and _budget_left() < 12:
            candidates = candidates[:12]
        if not candidates:
            continue
        # 单次请求超时按「剩余预算 ÷ (并发波数 × 轮数)」压低，保证整轮不超预算
        waves = max(1, (len(candidates) + PARSE_WORKERS - 1) // PARSE_WORKERS)
        _timeout_cap = max(2.0, min(30.0, _budget_left() / (waves * PARSE_ROUNDS)))
        pool = ThreadPoolExecutor(max_workers=min(PARSE_WORKERS, len(candidates)))
        futures = [pool.submit(_try_pid, raw, pid, now, base) for pid in candidates]
        try:
            for future in as_completed(futures):
                try:
                    resolved = future.result()
                except Exception:
                    resolved = ''
                if resolved:
                    for pending in futures:
                        pending.cancel()
                    return resolved
        finally:
            # 已成功时不等待其它失败口的慢重试；未完成任务仍在后台记录成绩。
            pool.shutdown(wait=False)
        if _budget_left() <= 0:
            break
    # 已知口全败：先自动扫 pid（编号无上限），再自动换 appid 试新基址
    if _budget_left() <= 0:
        return ''
    resolved = auto_discover(raw, _ranked_apis()[0])
    if resolved:
        return resolved
    if _budget_left() <= 0:
        return ''
    return auto_discover_appid(raw)


# 第二梯队：影探官方 yt.json 配置自带的公共 JSON 解析（网页线路兜底）。
# 这类解析生死很快，同样交给成绩排序自适应，不用人工维护。
PUBLIC_JSON_PARSES = (
    ('网络', 'https://jx.bhs6.com/api/?key=3b0f9783d81fb21a99db6bf161fac26d&url='),
    ('推荐', 'https://jxjson.icu/neibu.php?url='),
    ('臻享', 'https://jk.123zy.cool/jx/jx.php?url='),
    ('1080解析', 'https://zy.qiaoji8.com/gouzi.php?url='),
    ('反弹', 'http://110.40.85.39:81/jxxx/api.php?url='),
    ('优选', 'http://1.94.221.189:88/algorithm.php?url='),
    ('皮皮虾', 'http://jiexi.52ppx.top/lxjson.php?url='),
)


def parse_public_url(raw, base):
    """走一个公共 JSON 解析，解出真实 URL（m3u8/mp4），失败返回空。"""
    target = base + urllib.parse.quote(raw, safe="!'()*")
    for _ in range(2):
        try:
            r = requests.get(target, headers=HEADERS, timeout=20)
            body = r.text or ''
            resolved = resolve_parse(body)
            if resolved and is_http_url(resolved):
                return resolved
        except Exception:
            pass
    return ''


def parse_public(raw):
    """公共解析池级联，与 parsesId 共用成绩表，活的自动置顶。"""
    now = time.time()
    for name, base in sorted(PUBLIC_JSON_PARSES,
                             key=lambda kv: -_pid_score(kv[0], now)):
        st = _pid_stats.setdefault(name, {'ok': 0, 'bad': 0, 'ts': 0.0})
        resolved = parse_public_url(raw, base)
        st['ts'] = now
        if resolved:
            st['ok'] += 1
            return resolved
        st['bad'] += 1
    return ''


class YingtanMediaProxy:
    """4K 直链本地 Range 重发：复用网盘脚本的真实容器嗅探与伪装头偏移。
    只处理 MP4/MKV 等文件流，不改 HLS，也不带入网盘 Cookie、缓存或并发逻辑。"""
    _inst = None
    _inst_lock = threading.Lock()

    @classmethod
    def instance(cls):
        if cls._inst is None:
            with cls._inst_lock:
                if cls._inst is None:
                    cls._inst = cls()
        return cls._inst

    def __init__(self):
        self._srv = None
        self._port = 0
        self._items = {}
        self._seq = 0
        self._lock = threading.Lock()

    def _ensure_server(self):
        with self._lock:
            if self._srv is not None:
                return True
            try:
                import http.server as http_server
                import socketserver
                outer = self

                class Handler(http_server.BaseHTTPRequestHandler):
                    protocol_version = 'HTTP/1.1'

                    def log_message(self, *args):
                        pass

                    def do_HEAD(self):
                        outer._handle(self)

                    def do_GET(self):
                        outer._handle(self)

                class Server(socketserver.ThreadingMixIn, http_server.HTTPServer):
                    daemon_threads = True
                    allow_reuse_address = True

                self._srv = Server(('127.0.0.1', 0), Handler)
                self._port = self._srv.server_address[1]
                threading.Thread(target=self._srv.serve_forever,
                                 kwargs={'poll_interval': 0.3}, daemon=True).start()
                return True
            except Exception:
                self._srv = None
                return False

    @staticmethod
    def _ext_mime(url):
        path = urllib.parse.urlparse(url or '').path.lower()
        ext = path[path.rfind('.'):] if '.' in path else ''
        return {'.mp4': 'video/mp4', '.mkv': 'video/x-matroska',
                '.flv': 'video/x-flv', '.ts': 'video/mp2t',
                '.avi': 'video/x-msvideo', '.mov': 'video/quicktime'}.get(ext, 'video/mp4')

    SNIFF_WINDOW = 1024        # 嗅探窗口：伪装头可能远大于 48 字节

    @staticmethod
    def _sniff_head(head, url):
        """在头部样本里定位容器魔数，偏移即伪装头长度。

        旧版只扫前 48 字节，伪装头一旦超过 48 字节就识别不出（shift=0），
        代理会把伪装头当正文喂给播放器 → 花屏/播不了。
        这里把窗口放宽到 SNIFF_WINDOW，取样也同步加大。
        """
        shift, ctype = 0, ''
        win = YingtanMediaProxy.SNIFF_WINDOW
        if head:
            i = head.find(b'\x1a\x45\xdf\xa3', 0, win)
            j = head.find(b'ftyp', 0, win)
            if j >= 4 and not (8 <= int.from_bytes(head[j - 4:j], 'big') <= 64):
                j = -1
            if i >= 0 and (j < 4 or i <= j - 4):
                shift, ctype = i, 'video/x-matroska'
            elif j >= 4:
                shift = j - 4
                ctype = 'video/quicktime' if head[j + 4:j + 6] == b'qt' else 'video/mp4'
            elif head[:3] == b'FLV':
                ctype = 'video/x-flv'
            elif len(head) >= 377 and head[0] == 0x47 and head[188] == 0x47 and head[376] == 0x47:
                ctype = 'video/mp2t'
        return shift, ctype or YingtanMediaProxy._ext_mime(url)

    @staticmethod
    def _parse_range(header, total):
        start, end = 0, total - 1
        if header:
            match = re.search(r'bytes=(\d*)-(\d*)', header)
            if match:
                first, last = match.group(1), match.group(2)
                if first == '' and last:
                    start = max(0, total - int(last))
                else:
                    start = int(first or 0)
                    end = int(last) if last else total - 1
        end = min(end, total - 1)
        return start, max(start, end)

    def _fetch_once(self, item, start, end):
        """按播放器逻辑偏移读取；上游实际偏移要加上伪装头长度。"""
        shift = int(item.get('shift') or 0)
        expected = start + shift
        want = end - start + 1
        headers = dict(item.get('headers') or {})
        headers['Range'] = 'bytes=%d-%d' % (expected, end + shift)
        headers['Accept-Encoding'] = 'identity'
        response = None
        try:
            response = _http_get(item['url'], headers=headers, stream=True, expect=(206,), max_proxy_try=8,
                                timeout=(10, 30), allow_redirects=True)
            if response.status_code != 206:
                return b''
            content_range = response.headers.get('Content-Range') or ''
            match = re.match(r'bytes\s+(\d+)-(\d+)/(\d+|\*)', content_range, re.I)
            if not match or int(match.group(1)) != expected:
                return b''
            if match.group(3) != '*':
                item['size'] = int(match.group(3))
            chunks, got = [], 0
            for chunk in response.iter_content(65536):
                if not chunk:
                    continue
                chunks.append(chunk)
                got += len(chunk)
                if got >= want:
                    break
            return b''.join(chunks)[:want] if got >= want else b''
        except Exception:
            return b''
        finally:
            if response is not None:
                try:
                    response.close()
                except Exception:
                    pass

    def _renew(self, item):
        """签名直链过期后重新换一条同源新链。

        云盘直链是带有效期的签名 URL（实测火山引擎那批 X-Amz-Expires=900，
        只有 15 分钟），过期后上游直接 403，本地代理就再也拿不到数据，
        表现就是「播着播着速度掉到 0 然后卡死」。这里在取数失败时自动续签。
        """
        resolver = item.get('resolver')
        if not resolver:
            return ''
        try:
            fresh = resolver()
        except Exception:
            fresh = ''
        return fresh or ''

    def _fetch(self, item, start, end):
        data = self._fetch_once(item, start, end)
        if data:
            return data
        # 取不到 → 多半是签名过期 / 被风控 → 换一条新签名链接再试
        fresh = self._renew(item)
        if not fresh or fresh == item.get('url'):
            return b''
        old_size = int(item.get('size') or 0)
        item['url'] = fresh
        item['shift'] = 0
        item['size'] = 0
        head = self._fetch_once(item, 0, YingtanMediaProxy.SNIFF_WINDOW - 1)
        if head:
            item['shift'], item['ctype'] = self._sniff_head(head, item['url'])
        data = self._fetch_once(item, start, end)
        # 换链后文件长度必须一致，否则字节偏移对不上，宁可失败
        if old_size and int(item.get('size') or 0) != old_size:
            return b''
        return data

    def register(self, url, headers=None, resolver=None):
        """先验证 Range 和文件头；失败则回原直链，不让代理成为新的故障点。"""
        if not is_http_url(url):
            return url
        item = {'url': url, 'headers': dict(headers or PARSE_HEADERS), 'shift': 0, 'size': 0,
                'resolver': resolver}
        head = self._fetch(item, 0, YingtanMediaProxy.SNIFF_WINDOW - 1)
        if not head or not item.get('size'):
            return url
        # 续签路径在 _fetch 内已按上游原始字节嗅出 shift；这里不能对
        # 已剥掉伪装头的 head 重复嗅探，否则会把 shift 错误重置为 0。
        if not item.get('ctype'):
            item['shift'], item['ctype'] = self._sniff_head(head, item['url'])
        if item['size'] <= item['shift'] or not self._ensure_server():
            return url
        with self._lock:
            self._seq += 1
            sid = '%08x' % ((self._seq * 2654435761) & 0xffffffff)
            self._items[sid] = item
            if len(self._items) > 32:
                for old in list(self._items)[:16]:
                    self._items.pop(old, None)
        return 'http://127.0.0.1:%d/s/%s' % (self._port, sid)

    def _handle(self, handler):
        try:
            parts = handler.path.split('?')[0].strip('/').split('/')
            if len(parts) != 2 or parts[0] != 's':
                raise ValueError('bad path')
            with self._lock:
                item = self._items.get(parts[1])
            if not item:
                raise ValueError('expired')
            total = int(item.get('size') or 0) - int(item.get('shift') or 0)
            if total <= 0:
                raise ValueError('bad size')
            start, end = self._parse_range(handler.headers.get('Range'), total)
            has_range = bool(handler.headers.get('Range'))
            handler.send_response(206 if has_range else 200)
            handler.send_header('Content-Type', item.get('ctype') or self._ext_mime(item['url']))
            handler.send_header('Accept-Ranges', 'bytes')
            handler.send_header('Content-Length', str(end - start + 1))
            if has_range:
                handler.send_header('Content-Range', 'bytes %d-%d/%d' % (start, end, total))
            handler.end_headers()
            if handler.command == 'HEAD':
                return
            position = start
            while position <= end:
                # 16MB 一块：云盘直链有请求数风控，块越小请求越多越容易被盯上
                block_end = min(end, position + 16 * 1024 * 1024 - 1)
                data = self._fetch(item, position, block_end)
                if not data:
                    return
                handler.wfile.write(data)
                handler.wfile.flush()
                position += len(data)
        except (BrokenPipeError, ConnectionResetError):
            return
        except Exception:
            try:
                handler.send_response(502)
                handler.send_header('Content-Length', '0')
                handler.end_headers()
            except Exception:
                pass


def probe_media(url, timeout=8):
    """探活：这条直链在当前出口 IP 上还能不能取到数据。

    站点/云盘都可能按 IP 风控，解析成功不代表直链能放行。
    这里在把链接交给播放器之前先探一次，不通就换线，别让播放器去撞墙。
    """
    if not is_http_url(url):
        return False
    try:
        rsp = _http_get(url, headers=dict(PARSE_HEADERS, Range='bytes=0-1023'),
                        expect=(200, 206), timeout=timeout, stream=True, allow_redirects=True)
        try:
            if rsp.status_code not in (200, 206):
                return False
            head = next(rsp.iter_content(1024), b'')
            return bool(head)
        finally:
            rsp.close()
    except Exception:
        return False


def probe_stream(url, timeout=8):
    """网页线路探活：m3u8 能不能拉到。"""
    if not is_http_url(url):
        return False
    try:
        rsp = _http_get(url, headers=PARSE_HEADERS, expect=(200,), timeout=timeout,
                        stream=True, allow_redirects=True)
        try:
            if rsp.status_code != 200:
                return False
            head = next(rsp.iter_content(2048), b'')
            return b'#EXTM3U' in head
        finally:
            rsp.close()
    except Exception:
        return False


# 每个视频的所有线路（原始地址），用于某条线被封时自动换线
_sibling_lines = {}
# 解析成功的 (原始地址) -> (pid, 基址)，续签时用同一个口换同一条云
_good_pid = {}


def _bust(url, salt=None):
    """给源地址加缓存穿透参数。

    解析口（fys）对源地址做了缓存，缓存里的签名链过期后仍会照发，
    于是「续签」拿到的还是那条死链。源地址加一个无用参数即可让它重新签发，
    片子本身不变（同一路径 md5），字节偏移不受影响。
    """
    sep = '&' if '?' in url else '?'
    return '%s%sv=%s' % (url, sep, salt if salt is not None else int(time.time() * 1000))


def resolve_fresh(original, four_k):
    """解析一条线路，并保证拿到的是「当前还活着」的直链。"""
    pids = PARSE_FALLBACK_4K if four_k else PARSE_FALLBACK_WEB
    got = parse_with_fallback(original, pids)
    if got and _alive(got, four_k):
        return got
    # 命中解析口缓存里的旧链（可能已过期）→ 穿透缓存重新签发
    for pid in pids:
        if _budget_left() <= 0:
            break
        fresh = parse_url_once(_bust(original), pid, PARSE_API)
        if fresh and _alive(fresh, four_k):
            return fresh
    return got or ''


def _link_ttl(url):
    """按签名参数算直链剩余有效期（秒）；算不出就返回 0。

    云盘直链是带有效期的签名 URL（实测火山引擎那批 X-Amz-Expires=900，
    只有 15 分钟），拿它做缓存 TTL，缓存到期前链接就还活着，
    解析口临时 503 时也不至于开不了播。
    """
    try:
        query = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(url).query))
        if 'X-Amz-Date' in query and 'X-Amz-Expires' in query:
            stamp = time.mktime(time.strptime(query['X-Amz-Date'], '%Y%m%dT%H%M%SZ')) - time.timezone
            left = int(stamp + int(query['X-Amz-Expires']) - time.time())
            return max(0, left - 30)     # 留 30 秒余量
    except Exception:
        pass
    return 0


def renew_resolver(original, is4k):
    """生成续签回调：签名直链过期时换一条新的同源链接（同一片子）。

    解析口(fys)实测很脆，会间歇 503，所以续签要多试几轮、带退避，
    挺过它几分钟的抖动。
    """
    def _renew():
        hit = _good_pid.get(original)
        pid = hit[0] if hit else ((PARSE_FALLBACK_4K if is4k else PARSE_FALLBACK_WEB)[0])
        base = hit[1] if hit else PARSE_API
        for attempt in range(4):
            if _budget_left() <= 0:
                break
            fresh = parse_url_once(_bust(original, int(time.time() * 1000) + attempt), pid, base)
            if fresh and (probe_media(fresh) if is4k else probe_stream(fresh)):
                return fresh
            time.sleep(min(0.8 + attempt * 0.6, 2.0))
        if _budget_left() <= 0:
            return ''
        return parse_url_once(_bust(original), pid, base)
    return _renew


def proxy_4k_media(url, resolver=None):
    """M3U8/MPD 仍走原播放器；文件流才做真实格式识别和伪装头剥离。"""
    if not is_http_url(url) or is_stream_url(url):
        return url
    try:
        return YingtanMediaProxy.instance().register(url, PARSE_HEADERS, resolver)
    except Exception:
        return url


def _resolve_line(original, four_k):
    """解析一条线路，返回可用直链（不探活）。"""
    if four_k:
        return parse_with_fallback(original, PARSE_FALLBACK_4K)
    if is_stream_url(original):
        return original
    resolved = parse_with_fallback(original, PARSE_FALLBACK_WEB)
    if not resolved:
        resolved = parse_public(original)
    return resolved


def _alive(resolved, four_k):
    """探活：解析成功 ≠ 直链能放行（云盘/站点都可能按 IP 风控）。"""
    if not resolved:
        return False
    if four_k and not is_stream_url(resolved):
        return probe_media(resolved)
    if is_stream_url(resolved):
        return probe_stream(resolved)
    return True


def _warm_lines(raw_urls):
    """后台预解析 4K 线路并写入播放缓存（详情页阶段就跑）。"""
    for raw in raw_urls:
        if not is_4k_source(raw):
            continue
        now = time.time()
        cached = _play_cache.get(raw)
        if cached and cached[0] > now:
            continue
        _set_deadline(30)
        try:
            got = resolve_fresh(raw, True)
        except Exception:
            got = ''
        finally:
            _set_deadline(0)
        if got:
            ttl = _link_ttl(got) or PLAY_CACHE_TTL
            _play_cache[raw] = (now + min(max(ttl, 60), 1800), got)


# 解析口健康巡检：站方解析服务实测会间歇 503（连续几十分钟都见过）。
# 这里后台探活，一恢复就把最近看过的线路重新签好存进缓存，
# 让设备像「别人」那样手上一直握着有效直链，播放时不用现签。
REFRESH_INTERVAL = 180        # 巡检间隔（秒）
REFRESH_MAX_LINES = 4         # 一次最多补几条
_refresher_on = False


def _parse_healthy():
    """解析口健康检查：一次最便宜的口探一下即可。"""
    try:
        target = '%s%s&parsesId=%d' % (PARSE_API, urllib.parse.quote('http://v.qq.com/', safe="!'()*"),
                                      PARSE_ID_WEB)
        rsp = requests.get(target, headers=PARSE_HEADERS, timeout=10)
        return rsp.status_code == 200
    except Exception:
        return False


def _start_refresher():
    """启动后台巡检（只起一次）。"""
    global _refresher_on
    if _refresher_on:
        return
    _refresher_on = True

    def loop():
        while True:
            time.sleep(REFRESH_INTERVAL)
            try:
                if not _sibling_lines:
                    continue
                now = time.time()
                pending = [r for r in list(_sibling_lines)[:REFRESH_MAX_LINES]
                           if not (_play_cache.get(r) or (0,))[0] > now]
                if not pending:
                    continue
                if not _parse_healthy():
                    continue          # 站方还挂着，别去打扰
                for raw in pending:
                    _set_deadline(30)
                    try:
                        got = resolve_fresh(raw, is_4k_source(raw))
                    except Exception:
                        got = ''
                    finally:
                        _set_deadline(0)
                    if got:
                        ttl = _link_ttl(got) or PLAY_CACHE_TTL
                        _play_cache[raw] = (now + min(max(ttl, 60), 1800), got)
            except Exception:
                pass
    threading.Thread(target=loop, daemon=True).start()


def play(play_id):
    """
    按线路类型分流解析（2026-11-27 起自适应，pid 换号免维护）：
      - 4K 直链（ym4kjx 的 mp4/mkv，源站已 404）→ 按成绩动态级联换链到
        联通云盘/天翼云直链；全败退回原直链（兼容源站还活着的网络）。
      - m3u8/mpd 直链 → 原样交给播放器，不解析。
      - 网页线路（腾讯/爱奇艺/芒果…）→ 按成绩动态级联解析出 m3u8。

    2026-12-01 增加：解析后先探活，直链在当前出口 IP 上被封时自动换同一部剧的
    其它线路（不同云盘/不同平台）；签名直链中途过期由本地代理自动续签；
    解析口故障时按时间预算收敛，不会把一次播放拖成几分钟。
    """
    _set_deadline(PARSE_BUDGET)
    try:
        return _play(play_id)
    finally:
        _set_deadline(0)


def _play(play_id):
    """
    按线路类型分流解析（2026-11-27 起自适应，pid 换号免维护）：
      - 4K 直链（ym4kjx 的 mp4/mkv，源站已 404）→ 按成绩动态级联换链到
        联通云盘/天翼云直链；全败退回原直链（兼容源站还活着的网络）。
      - m3u8/mpd 直链 → 原样交给播放器，不解析。
      - 网页线路（腾讯/爱奇艺/芒果…）→ 按成绩动态级联解析出 m3u8。

    2026-12-01 增加：解析后先探活，直链在当前出口 IP 上被封时自动换同一部剧的
    其它线路（不同云盘/不同平台）；签名直链中途过期由本地代理自动续签。
    """
    original = decrypt_lvdou(play_id)
    if not original:
        return {'parse': 0, 'url': '', 'header': dict(PARSE_HEADERS)}

    # 兼容老加密：ldmax 前缀先本地解密
    if is_ldmax_url(original):
        decrypted = decrypt_ldmax(original)
        if decrypted:
            original = decrypted

    # 播放行自带解析前缀（作者换解析域名时的形态）→ 接管新基址
    new_base, original = split_embedded_parse(original)
    if new_base:
        adopt_parse_api(new_base)
    if not original:
        return {'parse': 0, 'url': '', 'header': dict(PARSE_HEADERS)}

    four_k = is_4k_source(original)
    now = time.time()

    # 解析结果缓存；缓存保存上游地址，每次播放重新建立本地重发入口。
    cached = _play_cache.get(original)
    if cached and cached[0] > now:
        hit = cached[1]
        if four_k and hit and not probe_media(hit):
            # 缓存里的签名链已过期 → 重新解析；解析口此刻正好挂着的话，
            # 宁可把旧链交出去（播放器可能还有余量），也别直接播不了
            fresh = resolve_fresh(original, four_k)
            hit = fresh or hit
        if hit:
            url = (proxy_4k_media(hit, renew_resolver(original, four_k))
                   if four_k else hit)
            return {'parse': 0, 'url': url, 'header': dict(PARSE_HEADERS)}

    resolved = resolve_fresh(original, four_k)
    if not resolved or not _alive(resolved, four_k):
        # 这条线在当前 IP 上不通（被封/风控）→ 换同一部剧的其它线路
        # 优先同类型（4K 换 4K、网页线换网页线），避免「选了爱奇艺却下到 4K 文件」
        sibs = [x for x in _sibling_lines.get(original, []) if x != original]
        sibs.sort(key=lambda x: 0 if is_4k_source(x) == four_k else 1)
        for alt in sibs[:2]:
            if _budget_left() <= 0:
                break
            alt4k = is_4k_source(alt)
            got = resolve_fresh(alt, alt4k)
            if got and _alive(got, alt4k):
                resolved, four_k = got, alt4k
                break

    if not resolved:
        if four_k:
            resolved = original            # 源站还活着的网络兜底
        elif is_media_url(original):
            resolved = original
    if resolved:
        # 缓存 TTL 按直链实际剩余有效期算：4K 签名链只有 15 分钟，
        # 解析口一挂（实测会间歇 503）缓存里的链仍能顶上
        ttl = _link_ttl(resolved) or PLAY_CACHE_TTL
        _play_cache[original] = (now + min(max(ttl, 60), 1800), resolved)

    if not resolved:
        return {'parse': 0, 'url': '', 'header': dict(PARSE_HEADERS)}

    url = (proxy_4k_media(resolved, renew_resolver(original, four_k))
           if four_k and not is_stream_url(resolved) else resolved)
    return {'parse': 0, 'url': url, 'header': dict(PARSE_HEADERS)}


class Spider(Spider):
    def getName(self):
        return '🎬 影探4K'

    def init(self, extend=''):
        self.extend = extend or ''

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