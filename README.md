# Pachong - Multi-Platform Chinese Websites Crawler

> 一个适用于微信公众号、小红书、抖音、快手、淘宝、京东、B站等国内主流平台的爬虫技能，使用 Scrapling StealthyFetcher 应对反爬机制。
>
> A web crawler for mainstream Chinese platforms including WeChat Public Accounts, Xiaohongshu, Douyin, Kuaishou, Taobao, JD, Bilibili, etc., using Scrapling StealthyFetcher to bypass anti-crawler mechanisms.

## ⚠️ 重要声明 / Important Notice

**中文 | Chinese:**
- 本项目仅用于学习和研究目的
- 使用本工具请遵守目标网站的 robots.txt 协议
- 爬取数据请遵守相关法律法规，爬取前请获得网站授权
- 使用者自行承担使用本工具的一切责任

**English | 英文:**
- This project is for learning and research purposes only
- Please comply with the target website's robots.txt protocol when using this tool
- Abide by relevant laws and regulations when crawling data; obtain website authorization before crawling
- Users assume all responsibilities for using this tool

## Features / 功能特性

- **默认全 StealthyFetcher**：最高强度反爬兜底，应对平台反爬升级
- **模块化架构**：10 个平台独立模块，易于维护和扩展
- **智能反爬**：31+ UA 池轮换、完整浏览器指纹、域名级限速
- **灵活配置**：支持代理列表/自定义获取，支持 Cookie 池轮询和域名级代理冷却
- **高性能**：批量 Excel 写入、Session 连接池、并发详情页抓取
- **友好输出**：默认 Excel 输出（小白友好），同时支持 JSONL 和 SQLite
- **合规默认**：默认保守限速，尊重 robots.txt
- **自动 Cookie 获取**：浏览器自动化引导登录，自动捕获 Cookie
- **数据清洗**：自动去重、文本清洗、价格/日期标准化
- **分布式支持**：基于 Redis 的任务队列，支持多节点并行爬取
- **监控告警**：实时统计、错误率监控、多渠道告警通知

- **Full StealthyFetcher by default**: Maximum strength anti-crawler protection
- **Modular architecture**: 10 independent platform modules, easy to maintain and extend
- **Smart anti-crawl**: 31+ UA pool rotation, full browser fingerprints, per-domain rate limiting
- **Flexible configuration**: Proxy list/custom getter, cookie pool rotation, per-domain proxy cooldown
- **High performance**: Batched Excel writes, Session connection pooling, concurrent detail fetching
- **User-friendly output**: Default Excel output (beginner-friendly), also supports JSONL and SQLite
- **Compliant defaults**: Conservative rate limiting by default, respects robots.txt
- **Auto cookie acquisition**: Browser automation for login, automatic cookie capture
- **Data cleaning**: Automatic deduplication, text cleaning, price/date normalization
- **Distributed support**: Redis-based task queue, multi-node parallel crawling
- **Monitoring & alerts**: Real-time stats, error rate monitoring, multi-channel notifications

## Supported Platforms / 支持平台

| Platform | Status | Notes |
|----------|--------|-------|
| Bilibili | ✅ Done | 搜索API可用 |
| WeChat Public Account | ✅ Done | 需要用户提供Cookie |
| Xiaohongshu | ✅ Done | 需要Cookie |
| Douyin | ✅ Done | 需要Cookie |
| Kuaishou | ✅ Done | 需要Cookie |
| Taobao | ✅ Done | 需要Cookie |
| JD | ✅ Done | 需要Cookie |
| Zhihu | ✅ Done | 建议Cookie |
| Weibo | ✅ Done | 需要Cookie |
| Baidu Tieba | ✅ Done | 不需要Cookie |

## Installation / 安装

```bash
git clone https://github.com/your-repo/pachong.git
cd pachong
pip install -r requirements.txt
patchright install chromium  # 安装浏览器，只需运行一次 / Install browser, run only once
```

如果你想使用系统已安装的 Chrome，可以在配置中指定 `chrome_path`。

If you want to use your system's existing Chrome installation, you can specify `chrome_path` in the configuration.

## Architecture / 项目架构

```
pachong/
  __init__.py          # 向后兼容入口 / Backward-compatible entry point
  __main__.py          # CLI 入口: python -m pachong --guide/--validate/--list
  crawler.py           # 编排器 / Orchestrator (~180 lines)
  config.py            # 常量、UA池(31+)、平台头模板 / Constants, UA pool, headers
  models.py            # 数据模型 / Data models (CrawlResult, VideoResult, etc.)
  fetcher.py           # 统一抓取器 / Unified fetcher (Session池 + 重试 + 限速)
  proxy.py             # 代理池(域名级冷却) / Proxy pool (domain-level cooldown)
  cookie.py            # Cookie池 + 验证 + 引导 / Cookie pool + validation + guides
  scroll.py            # 滚动提取逻辑 / Scroll-and-extract logic
  output.py            # 输出(批量Excel/JSONL/SQLite) / Output writers
  utils.py             # 指纹管理 + 工具函数 / Fingerprint manager + utilities
  auto_cookie.py       # 自动Cookie获取 / Automated cookie acquisition [NEW]
  cleaner.py           # 数据清洗 / Data cleaning and normalization [NEW]
  distributed.py       # 分布式支持 / Distributed crawling with Redis [NEW]
  monitor.py           # 监控告警 / Monitoring and alerting [NEW]
  platforms/
    __init__.py        # 平台注册表 / Platform registry
    base.py            # 基类模板方法 / Base class template method
    bilibili.py        # WBI签名API / WBI-signed API
    wechat.py          # 公众号文章 / WeChat articles
    xiaohongshu.py     # 多策略提取 / Multi-strategy extraction
    douyin.py          # 浏览器滚动 / Browser scrolling
    kuaishou.py        # XHR捕获 / XHR capture
    taobao.py          # 淘宝商品 / Taobao products
    jd.py              # 京东商品 / JD products
    tieba.py           # 贴吧(静态HTML) / Tieba (static HTML)
    zhihu.py           # 知乎 / Zhihu
    weibo.py           # 微博 / Weibo
```

向后兼容：`from pachong import PachongCrawler` 仍然可用。
Backward compatible: `from pachong import PachongCrawler` still works.

## Quick Start / 快速开始

```python
from pachong import PachongCrawler

# Basic configuration (default outputs to Excel)
config = {
    'min_delay': 5,
    'max_delay': 15,
    'output': {
        'formats': ['excel'],
        'output_dir': './output',
    },
    # Add your cookies:
    # 'cookie_pool': ['your-cookie-string-here'],
    # Add your proxies:
    # 'proxies': ['http://user:pass@host:port'],
}

crawler = PachongCrawler(config)

# Crawl Bilibili by keywords
# Note: crawler.run() is a synchronous wrapper for async crawler methods
results = crawler.run(crawler.crawl_bilibili, ["AI生成", "机器学习"])
print(f"Crawled {len(results)} results")

# Cleanup browser resources
import asyncio
asyncio.run(crawler.close())

# Check output directory for the Excel file
```

## Configuration / 配置

### Output Formats / 输出格式

- `excel`: 默认，Excel 文件，双击即可打开，适合小白
- `jsonl`: JSON Lines 格式，方便程序后续处理
- `sqlite`: SQLite 数据库，适合大数据分析

- `excel`: Default, Excel file, double-click to open, beginner-friendly
- `jsonl`: JSON Lines format, convenient for program post-processing
- `sqlite`: SQLite database, suitable for big data analysis

### Core Configuration Options / 核心配置选项

- **`min_delay` / `max_delay`**: Random delay range between requests (in seconds). The crawler will wait a random duration between `min_delay` and `max_delay` before each request to avoid rate limiting.
- **`respect_robots`**: Whether to respect robots.txt rules (default: `True`). When enabled, the crawler will not crawl pages disallowed by robots.txt.
- **`enable_deduplication`**: Whether to skip already crawled URLs (default: `True`). Prevents duplicate crawling of the same URL within a session.
- **`use_stealth`**: Whether to use full StealthyFetcher (default: `True`). Enables maximum anti-detection capabilities.
- **`chrome_path`**: Optional path to system Chrome executable. If not provided, Playwright's bundled Chromium will be used.
- **`max_results_per_keyword`**: Maximum number of results to collect per keyword (default: `200`).
- **`max_retries`**: Maximum number of retry attempts per request (default: `3`).
- **`ua_rotation`**: Whether to rotate User-Agent strings (default: `True`).
- **`max_scroll_passes`**: Number of scroll passes for infinite-scroll platforms (default: `30`).
- **`scroll_delay`**: Seconds to wait after each scroll (default: `3.0`).
- **`scroll_target_count`**: Target number of items to collect via scrolling (default: `1000`).
- **`max_concurrent`**: Maximum number of concurrent detail page requests (default: `5`).
- **`debug`**: Save rendered HTML for debugging when set to `True` (default: `False`).

### Proxies / 代理

Two options available, third coming soon:

1. **Static proxy list / 静态代理列表**:
```python
'proxies': [
    'http://user:pass@host1:port',
    'http://user:pass@host2:port',
]
```

2. **Custom proxy getter / 自定义代理获取器**:
```python
def get_my_proxy():
    # Your custom logic to get proxy from your pool
    return "http://..."

'custom_proxy_getter': get_my_proxy,
```

3. **Built-in provider support / 内置服务商支持** - coming soon.

### Cookies / Cookie

Two options available, third coming soon:

1. **Single cookie / 单个 Cookie**:
```python
'cookie_pool': ['your-full-cookie-string-here']
```

2. **Multiple cookies (pool rotation) / 多个 Cookie（池轮询）**:
```python
'cookie_pool': [
    'cookie-string-1',
    'cookie-string-2',
]
```

Automatically rotates and skips invalid cookies.

3. **Auto login with captcha / 自动登录带验证码** - coming soon.

## Getting Cookies / 获取 Cookie

### Which platforms require cookies? / 哪些平台需要 Cookie？

| Platform | Needs Cookie | Login URL |
|----------|-------------|-----------|
| Bilibili | No | - |
| WeChat Public Account / 微信公众号 | **Yes** | https://mp.weixin.qq.com/ |
| Xiaohongshu / 小红书 | **Yes** | https://www.xiaohongshu.com/ |
| Douyin / 抖音 | **Yes** | https://www.douyin.com/ |
| Kuaishou / 快手 | **Yes** | https://www.kuaishou.com/ |
| Taobao / 淘宝 | **Yes** | https://login.taobao.com/ |
| JD / 京东 | **Yes** | https://www.jd.com/ |
| Zhihu / 知乎 | Recommended | https://www.zhihu.com/ |
| Weibo / 微博 | **Yes** | https://weibo.com/ |
| Baidu Tieba / 百度贴吧 | No | - |

### Built-in Cookie Guide / 内置 Cookie 引导

The crawler provides built-in helpers to guide you through cookie acquisition:

```python
from pachong import PachongCrawler

# Show detailed steps for a specific platform
PachongCrawler.get_cookie_guide('xiaohongshu')

# Validate your cookie before using it
cookie = "your-cookie-string-here"
result = PachongCrawler.validate_cookie('taobao', cookie)
print(result['valid'])   # True / False
print(result['tips'])    # Human-readable feedback
```

### Step-by-step how to copy cookie from browser / 如何从浏览器复制 Cookie

**通用步骤：**
1. Open your browser and navigate to the target website
2. Log in to your account on the website
3. Press `F12` or `Ctrl+Shift+I` to open Developer Tools
4. Go to the **Network** tab
5. Refresh the page (F5) to capture network requests
6. Click on any request in the list (usually the first one)
7. In the **Headers** section, scroll down to **Request Headers**
8. Find the **Cookie** field and copy the entire value (it's a long string)

### Platform-Specific Notes / 各平台详细说明

#### WeChat Public Account / 微信公众号
- **Login URL**: https://mp.weixin.qq.com/
- **Key cookie fields**: `wxtokenkey`, `pass_ticket`, `appmsg_token`
- **Special steps**: After login, open any public article (e.g. `https://mp.weixin.qq.com/s/xxxxx`) before copying the cookie
- **Validity**: ~2-4 hours (refresh before each use)
- **Tip**: WeChat cookies expire very quickly; always get a fresh one

#### Xiaohongshu / 小红书
- **Login URL**: https://www.xiaohongshu.com/
- **Key cookie fields**: `web_session`, `webId`, `a1`, `xsecappid`
- **Special steps**: After login, perform a search with any keyword, then copy cookie from the search request
- **Validity**: ~1-3 days
- **Tip**: Use a cookie pool with multiple accounts for best results

#### Douyin / 抖音
- **Login URL**: https://www.douyin.com/
- **Key cookie fields**: `sessionid`, `msToken`, `ttwid`, `odin_tt`
- **Special steps**: Phone number login is the most stable method
- **Validity**: ~1-7 days
- **Tip**: Douyin has very strict anti-scraping; always use proxies with cookies

#### Kuaishou / 快手
- **Login URL**: https://www.kuaishou.com/
- **Key cookie fields**: `clientid`, `did`, `kuaishou.server.web_st`
- **Special steps**: Standard login + search, then copy cookie from search request
- **Validity**: ~3-7 days
- **Tip**: Kuaishou cookies are relatively durable

#### Taobao / 淘宝
- **Login URL**: https://login.taobao.com/
- **Key cookie fields**: `_tb_token_`, `cookie2`, `sg`, `cna`, `tk`
- **Special steps**: QR code login is the most stable; after login, search for a product before copying cookie
- **Validity**: ~1-3 days
- **Tip**: Taobao cookies expire very fast and anti-scraping is extreme; cookie pool + proxies strongly recommended

#### JD / 京东
- **Login URL**: https://www.jd.com/
- **Key cookie fields**: `thor`, `pwdt_id`, `shshshfp`, `shshshfpa`
- **Special steps**: Standard login + search, then copy cookie from search request
- **Validity**: ~3-7 days
- **Tip**: JD cookies are more durable than Taobao

#### Zhihu / 知乎
- **Login URL**: https://www.zhihu.com/
- **Key cookie fields**: `z_c0`, `d_c0`, `KMSession`
- **Special steps**: Login and perform a search, then copy cookie from search request
- **Validity**: ~7-14 days
- **Tip**: Zhihu works without cookies for basic access, but cookies help avoid rate limiting

#### Weibo / 微博
- **Login URL**: https://weibo.com/
- **Key cookie fields**: `SUB`, `SUBP`, `ALF`, `SSOLoginState`
- **Special steps**: Login and search for a keyword, then copy cookie from search request
- **Validity**: ~1-7 days
- **Tip**: Weibo strictly requires cookies for search; always use with cookie_pool + proxies

### How to verify cookie works / 如何验证 Cookie 是否有效

**Method 1: Built-in validator**
```python
from pachong import PachongCrawler
cookie = "your-cookie-string..."
result = PachongCrawler.validate_cookie('taobao', cookie)
if result['valid']:
    print("Cookie looks good!")
else:
    print("Cookie missing fields:", result['missing'])
    print(result['tips'])
```

**Method 2: Run a test crawl**
1. Paste the cookie string into your configuration's `cookie_pool`
2. Run a simple test crawl
3. Check if you get proper results instead of login prompts or error pages
4. If you get HTTP 401/403 errors or see login pages, your cookie is invalid or expired

### Note about cookie expiration / Cookie 过期注意事项

- **Cookies expire after some time** - usually days to weeks depending on the platform
- You will need to **refresh your cookies periodically** when they expire
- If you suddenly start getting authentication errors, the first thing to check is whether your cookie has expired
- Using a cookie pool with multiple cookies can help distribute load and reduce detection risk

## Compliance / 合规性

This project follows these defaults:

- Default request delay: 5-15 seconds between requests (per-domain rate limiting: taobao=8s, douyin=5s, etc.)
- Default: respect robots.txt Disallow rules
- Automatic deduplication: don't re-crawl already crawled URLs
- 31+ User-Agent rotation with full browser fingerprint spoofing
- Domain-level proxy cooldown (proxy failure on one site doesn't affect others)
- You can change these defaults in configuration, but it's your responsibility to comply with laws and website terms.

本项目遵循以下默认设置：
- 默认请求延迟：5-15 秒间隔（域名级限速：淘宝 8s、抖音 5s 等）
- 默认：遵守 robots.txt 禁止规则
- 自动去重：不重复爬取已爬过的 URL
- 31+ User-Agent 轮换 + 完整浏览器指纹伪装
- 域名级代理冷却（代理在某站失败不影响其他站使用）
- 你可以在配置中更改这些默认值，但遵守法律和网站条款是你的责任。

## CLI Tools / 命令行工具

### Cookie Guide & Validator / Cookie 引导与验证

```bash
# List supported platforms
python -m pachong --list

# Show cookie acquisition guide for a platform
python -m pachong --guide xiaohongshu
python -m pachong --guide all

# Validate a cookie before using it
python -m pachong --validate xiaohongshu "your-cookie-string"
```

Or use the interactive wizard / 或使用交互式向导:

```bash
python get_cookies.py
```

## Advanced Features / 高级功能

### Automated Cookie Acquisition / 自动Cookie获取

```python
from pachong.auto_cookie import AutoCookie

# Get cookie for a single platform
auto = AutoCookie()
cookie = await auto.get_cookie('xiaohongshu')

# Interactive mode for multiple platforms
cookies = await auto.get_cookies_interactive(['xiaohongshu', 'douyin', 'taobao'])

# Load saved cookies
auto = AutoCookie(save_path='./cookies.json')
cookies = auto.load_cookies()
```

### Data Cleaning / 数据清洗

```python
from pachong.cleaner import DataCleaner, clean_batch

# Clean a batch of results
cleaner = DataCleaner(
    remove_html=True,
    normalize_whitespace=True,
    mask_sensitive=False,
    dedup_by_url=True,
    min_content_length=10,
)
cleaned = cleaner.clean_batch(raw_results)

# Convenience function
cleaned = clean_batch(raw_results)

# Clean single text
from pachong.cleaner import clean_text
cleaned = clean_text('<p>Hello <b>World</b></p>')
# Result: "Hello World"
```

### Distributed Crawling / 分布式爬取

```bash
# Install Redis dependency
pip install pachong[distributed]
```

```python
from pachong.distributed import DistributedCrawler, Worker

# Master node: distribute jobs
master = DistributedCrawler(redis_url='redis://localhost:6379')
job_ids = await master.distribute_jobs(['AI', 'Python', 'Machine Learning'], platform='bilibili')
results = await master.wait_for_completion()

# Worker node: process jobs
worker = Worker(redis_url='redis://localhost:6379')
worker.register_handler('bilibili', my_handler)
await worker.start()

# Or use convenience function
from pachong.distributed import run_distributed_crawl
results = await run_distributed_crawl(
    keywords=['AI', 'Python'],
    platform='bilibili',
    redis_url='redis://localhost:6379',
    num_workers=4,
)
```

### Monitoring & Alerts / 监控告警

```python
from pachong.monitor import CrawlMonitor, AlertRule, LogNotifier, EmailNotifier

# Create monitor
monitor = CrawlMonitor()
monitor.start()

# Add alert rules
monitor.add_alert_rule(AlertRule(
    name='high_error_rate',
    condition='error_rate',
    threshold=0.5,
    platform='xiaohongshu',
    cooldown=300,
))

# Add notifiers
monitor.add_notifier(LogNotifier())
monitor.add_notifier(EmailNotifier(
    smtp_host='smtp.gmail.com',
    smtp_port=587,
    username='your@gmail.com',
    password='your-password',
    recipients=['admin@example.com'],
))

# Record metrics (usually done automatically)
monitor.record_request('xiaohongshu', success=True, duration=1.5)
monitor.record_request('douyin', success=False, duration=5.0, error='Timeout')

# Get statistics
stats = monitor.get_stats()
print(f"Total requests: {stats['total_requests']}")
print(f"Success rate: {stats['total_successful'] / stats['total_requests']:.2%}")

# Export stats
monitor.export_stats('crawl_stats.json')
```

### Progress Tracking / 进度追踪

```python
from pachong.monitor import CrawlProgressTracker

def on_progress(stats):
    print(f"Progress: {stats['progress']:.1%} ({stats['completed']}/{stats['total_keywords']})")
    print(f"Results: {stats['total_results']}")
    print(f"ETA: {stats['estimated_remaining']:.0f}s")

tracker = CrawlProgressTracker(
    total_keywords=10,
    platform='xiaohongshu',
    on_update=on_progress,
)
tracker.start()

# Update progress
tracker.on_keyword_start('AI')
# ... crawl ...
tracker.on_keyword_complete('AI', results=50)
```

## Testing / 测试

```bash
# Run all tests (no browser or network needed)
pip install pytest pytest-asyncio
pytest tests/ -v
```

## Contributing / 贡献

欢迎提交 Issue 和 Pull Request！

1. Fork 本仓库
2. 创建你的特性分支 (`git checkout -b feature/AmazingFeature`)
3. 提交你的改动 (`git commit -m 'Add some AmazingFeature'`)
4. 推送到分支 (`git push origin feature/AmazingFeature`)
5. 打开一个 Pull Request

## Contributors / 贡献者

- **majiabin2020** - 项目创建者和主要维护者
  - GitHub: [@majiabin2020](https://github.com/majiabin2020)

## License / 许可证

MIT License - 详见 [LICENSE](LICENSE) 文件
