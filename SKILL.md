---
name: pachong
description: 多平台中文网站爬虫skill。当用户需要爬取小红书、抖音、快手、淘宝、京东、B站、微博、知乎、贴吧、微信公众号等平台数据时使用。支持反爬保护、自动Cookie获取、数据清洗、分布式爬取、监控告警等功能。触发词：爬虫、crawler、scrape、抓取、采集、小红书爬虫、抖音爬虫、淘宝爬虫等。
---

# Pachong - 多平台中文网站爬虫

## 触发词识别

当用户输入包含以下关键词时，激活此 skill：

| 类别 | 触发词 |
|------|--------|
| 动作 | 爬取、抓取、采集、爬虫、crawler、scrape、crawl |
| 平台 | 小红书、抖音、快手、淘宝、京东、B站、微博、知乎、贴吧、微信公众号 |
| 组合 | 小红书爬虫、抖音爬虫、淘宝爬虫、数据采集、内容抓取 |

## 平台分类

### 不需要 Cookie（可直接使用）
| 平台 | 说明 |
|------|------|
| B站 | 支持搜索 API，无需登录 |
| 知乎 | 基础搜索可用，有 Cookie 更好 |
| 贴吧 | 静态 HTML，无需登录 |

### 需要 Cookie（必须配置）
| 平台 | Cookie 有效期 | 反爬难度 |
|------|--------------|----------|
| 小红书 | 1-3 天 | 高 |
| 抖音 | 1-7 天 | 高 |
| 快手 | 3-7 天 | 中 |
| 淘宝 | 1-3 天 | 极高 |
| 京东 | 3-7 天 | 高 |
| 微博 | 1-7 天 | 高 |
| 微信公众号 | 2-4 小时 | 中 |

---

## 引导流程

当用户请求爬取数据时，按以下流程执行：

### 步骤 1：识别平台和需求

从用户输入中识别：
- 目标平台（小红书、抖音、B站等）
- 爬取内容（关键词、URL）
- 数量要求

### 步骤 2：检查 Cookie 需求

根据平台分类判断是否需要 Cookie：

**如果不需要 Cookie（B站、知乎、贴吧）：**
- 直接进入步骤 4 执行爬取

**如果需要 Cookie：**
- 检查用户是否已在输入中提供 Cookie
- 如果已提供，进入步骤 3 验证
- 如果未提供，引导用户获取 Cookie

### 步骤 3：Cookie 获取引导

根据 agent 能力选择引导方式：

#### 方式 A：自动获取（需要浏览器能力）

如果 agent 具有执行代码和打开浏览器的能力：

```python
from pachong.auto_cookie import AutoCookieManager

manager = AutoCookieManager()
cookie = await manager.get_cookie('xiaohongshu')
```

引导用户：
```
我将打开浏览器引导你获取 Cookie：
1. 在浏览器中登录你的账号
2. 登录成功后告诉我
3. 我会自动捕获 Cookie
```

#### 方式 B：手动获取（通用方式）

如果 agent 无法打开浏览器，输出详细步骤：

**小红书 Cookie 获取步骤：**
1. 打开 Chrome 浏览器，访问 https://www.xiaohongshu.com/
2. 登录你的账号（支持手机号/微信/微博）
3. 在搜索框输入任意关键词，点击搜索
4. 按 F12 打开开发者工具
5. 点击 Network（网络）标签
6. 刷新页面（F5）
7. 在请求列表中找到包含 "notes?keyword" 的请求
8. 点击该请求，找到 Request Headers 中的 Cookie 字段
9. 复制整个 Cookie 值

然后等待用户粘贴 Cookie。

#### 方式 C：用户已有 Cookie

直接接收用户提供的 Cookie。

### 步骤 4：Cookie 验证

收到 Cookie 后，验证有效性：

```python
from pachong.cookie import validate_cookie

result = validate_cookie('xiaohongshu', cookie_string)
```

验证结果处理：
- 有效：继续执行爬取
- 无效：提示缺少的字段，引导重新获取

### 步骤 5：执行爬取

```python
from pachong import PachongCrawler

config = {
    'min_delay': 3,
    'max_delay': 8,
    'cookie_pool': [cookie],  # 如果需要
    'max_results_per_keyword': 50,
    'output': {
        'formats': ['excel', 'jsonl'],
        'output_dir': './output',
    },
}

crawler = PachongCrawler(config)
results = await crawler.crawl_xiaohongshu(['AI', '机器学习'])
```

### 步骤 6：错误处理

如果爬取失败，根据错误类型提供解决方案：

| 错误类型 | 原因 | 解决方案 |
|----------|------|----------|
| 返回登录页 | Cookie 过期 | 重新获取 Cookie |
| 返回 403 | 被反爬拦截 | 更换 Cookie 或使用代理 |
| 返回验证码 | 触发验证码 | 等待后重试或更换账号 |
| 超时 | 网络问题 | 重试或检查网络 |

---

## 对话示例

### 示例 1：不需要 Cookie 的平台

```
用户: 帮我爬取 B 站上关于"机器学习"的视频

Agent: 好的，B 站不需要登录 Cookie，可以直接爬取。

正在爬取 B 站"机器学习"相关内容...

爬取完成！共获取 80 条数据
数据已保存到: ./output/bilibili_20260521.xlsx
```

### 示例 2：需要 Cookie，引导自动获取

```
用户: 帮我爬取小红书上关于"AI 绘画"的笔记

Agent: 小红书需要登录 Cookie 才能正常爬取。

请选择获取 Cookie 的方式：
1. 自动获取（推荐）- 打开浏览器，登录后自动捕获
2. 手动获取 - 告诉你步骤，从浏览器获取
3. 我已有 Cookie - 直接粘贴

用户: 1

Agent: 我将打开小红书登录页面。
请在浏览器中登录你的账号（支持手机号/微信/微博）。
登录成功后告诉我"登录好了"。

[打开浏览器，等待用户登录]

用户: 登录好了

Agent: Cookie 捕获成功！检测到必要字段：web_session, a1, webId

现在开始爬取小红书"AI 绘画"相关内容，目标 50 条...

爬取完成！共获取 50 条数据
数据已保存到: ./output/xiaohongshu_20260521.xlsx
```

### 示例 3：需要 Cookie，用户已有

```
用户: 帮我爬取抖音，我的 cookie 是 sessionid=xxx; msToken=yyy; ttwid=zzz

Agent: 好的，让我验证 Cookie 是否有效...

Cookie 验证通过！检测到 3/3 个必要字段

现在开始爬取抖音...

爬取完成！共获取 45 条数据
数据已保存到: ./output/douyin_20260521.xlsx
```

### 示例 4：Cookie 过期处理

```
用户: 帮我爬取小红书

Agent: 小红书需要登录 Cookie。请选择获取方式：
1. 自动获取
2. 手动获取
3. 我已有 Cookie

用户: 3，cookie 是 web_session=xxx

Agent: Cookie 验证通过！

正在爬取小红书...

爬取遇到问题：返回登录页面，Cookie 可能已过期。

小红书 Cookie 有效期通常为 1-3 天。请选择：
1. 重新获取 Cookie
2. 使用其他账号的 Cookie
3. 跳过小红书，继续其他平台

用户: 1

[引导重新获取 Cookie]
```

---

## 快速使用

### 基本爬取

```python
from pachong import PachongCrawler

config = {
    'min_delay': 5,
    'max_delay': 15,
    'cookie_pool': ['cookie1', 'cookie2'],  # 可选
    'output': {
        'output_dir': './output',
        'formats': ['excel', 'jsonl'],
    },
}

crawler = PachongCrawler(config)

# 同步方式
results = crawler.run(crawler.crawl_xiaohongshu, ['AI', '机器学习'])

# 异步方式
async with PachongCrawler(config) as crawler:
    results = await crawler.crawl_xiaohongshu(['AI', '机器学习'])
```

### 自动获取 Cookie

```python
from pachong.auto_cookie import AutoCookieManager

manager = AutoCookieManager()
cookie = await manager.get_cookie('xiaohongshu')  # 打开浏览器引导登录
```

### 数据清洗

```python
from pachong.cleaner import DataCleaner

cleaner = DataCleaner()
cleaned = cleaner.clean_batch(raw_results)
# 自动：去重、HTML 清理、价格标准化、日期解析
```

### 断点续爬

```python
from pachong.checkpoint import CheckpointManager

checkpoint = CheckpointManager(platform='xiaohongshu')
checkpoint.load()

pending = checkpoint.get_pending_keywords(all_keywords)
checkpoint.mark_keyword_complete('AI', results=50)
checkpoint.save()
```

---

## 输出格式

| 格式 | 说明 | 适用场景 |
|------|------|----------|
| Excel | 默认格式，小白友好 | 直接查看、分享 |
| JSONL | 流式写入 | 大数据处理、程序对接 |
| SQLite | 带去重 | 查询分析 |
| CSV | 标准格式 | 通用导入 |
| JSON | 完整数组 | API 对接 |

---

## 配置说明

```python
config = {
    'min_delay': 5,           # 最小请求间隔（秒）
    'max_delay': 15,          # 最大请求间隔（秒）
    'max_retries': 3,         # 最大重试次数
    'use_stealth': True,      # 使用 StealthyFetcher
    'respect_robots': True,   # 遵守 robots.txt
    'cookie_pool': [],        # Cookie 池
    'proxies': [],            # 代理池
    'log_level': 'INFO',      # 日志级别
    'output': {
        'output_dir': './output',
        'formats': ['excel'],
        'excel_flush_size': 50,
    },
}
```

---

## 反爬机制

- 31+ User-Agent 池轮换
- 完整浏览器指纹伪装
- 域名级请求限速
- 代理池支持（含冷却机制）
- Cookie 池轮询
- StealthyFetcher 反检测

---

## 注意事项

1. 请遵守各平台的使用条款
2. 建议使用 Cookie 池和代理池降低被封风险
3. 默认限速较保守，可根据需要调整
4. 淘宝、抖音等高反爬平台建议使用多个账号轮换

---

## Agent 能力适配

不同的 AI agent 具有不同的能力，此 skill 支持以下能力检测：

| 能力 | 支持方式 |
|------|----------|
| 执行代码 | 方式 A：自动获取 Cookie |
| 打开浏览器 | 方式 A：自动获取 Cookie |
| 仅对话 | 方式 B：手动获取 Cookie |

Agent 应根据自身能力选择合适的引导方式：
- 如果能执行代码和打开浏览器：优先使用方式 A
- 如果只能执行代码：使用方式 A 但提示用户手动登录
- 如果只能对话：使用方式 B，输出详细步骤

---

## 代码实现参考

以下代码可供各 agent 参考实现引导逻辑：

```python
# 1. 识别平台
def detect_platform(user_input: str) -> str | None:
    """从用户输入识别目标平台"""
    platform_keywords = {
        'xiaohongshu': ['小红书', 'redbook', 'xhs'],
        'douyin': ['抖音', 'tiktok', 'douyin'],
        'kuaishou': ['快手', 'kuaishou'],
        'taobao': ['淘宝', 'taobao'],
        'jd': ['京东', 'jd'],
        'bilibili': ['b站', 'bilibili', '哔哩哔哩'],
        'weibo': ['微博', 'weibo'],
        'zhihu': ['知乎', 'zhihu'],
        'tieba': ['贴吧', 'tieba'],
        'wechat': ['微信公众号', 'wechat', '公众号'],
    }
    input_lower = user_input.lower()
    for platform, keywords in platform_keywords.items():
        if any(kw in input_lower for kw in keywords):
            return platform
    return None

# 2. 检查是否需要 Cookie
NEED_COOKIE_PLATFORMS = [
    'xiaohongshu', 'douyin', 'kuaishou',
    'taobao', 'jd', 'weibo', 'wechat'
]

def needs_cookie(platform: str) -> bool:
    return platform in NEED_COOKIE_PLATFORMS

# 3. 验证 Cookie
def validate_cookie(platform: str, cookie: str) -> dict:
    """验证 Cookie 有效性"""
    from pachong.cookie import validate_cookie as _validate
    return _validate(platform, cookie)

# 4. 执行爬取
async def crawl(platform: str, keywords: list[str], cookie: str = None) -> list:
    """执行爬取"""
    from pachong import PachongCrawler

    config = {
        'min_delay': 3,
        'max_delay': 8,
        'max_results_per_keyword': 50,
        'output': {'output_dir': './output', 'formats': ['excel']},
    }
    if cookie:
        config['cookie_pool'] = [cookie]

    crawler = PachongCrawler(config)
    method = getattr(crawler, f'crawl_{platform}')
    return await method(keywords)
```
