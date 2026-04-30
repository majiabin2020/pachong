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
- **极简设计**：单文件核心，clone 下来就能用
- **灵活配置**：支持代理列表/自定义获取/内置服务商对接，支持 Cookie 池轮询
- **友好输出**：默认 Excel 输出（小白友好），同时支持 JSONL 和 SQLite
- **合规默认**：默认保守限速，尊重 robots.txt

- **Full StealthyFetcher by default**: Maximum strength anti-crawler protection, adapting to platform anti-crawler upgrades
- **Minimalist design**: Single-file core, ready to use after clone
- **Flexible configuration**: Supports proxy list/custom getter/built-in provider integration, supports cookie pool rotation
- **User-friendly output**: Default Excel output (beginner-friendly), also supports JSONL and SQLite
- **Compliant defaults**: Conservative rate limiting by default, respects robots.txt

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

## Installation / 安装

```bash
# Note: This is a placeholder URL, replace with your actual repository URL
git clone https://github.com/your-repo/pachong.git
cd pachong
pip install -r requirements.txt
playwright install chromium  # 安装浏览器，只需运行一次 / Install browser, run only once
```

如果你想使用系统已安装的 Chrome，可以在配置中指定 `chrome_path`。

If you want to use your system's existing Chrome installation, you can specify `chrome_path` in the configuration.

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

- Default request delay: 5-15 seconds between requests
- Default: respect robots.txt Disallow rules
- Automatic deduplication: don't re-crawl already crawled URLs
- You can change these defaults in configuration, but it's your responsibility to comply with laws and website terms.

本项目遵循以下默认设置：
- 默认请求延迟：5-15 秒间隔
- 默认：遵守 robots.txt 禁止规则
- 自动去重：不重复爬取已爬过的 URL
- 你可以在配置中更改这些默认值，但遵守法律和网站条款是你的责任。

## License / 许可证

MIT
