"""
Configuration Example for PachongCrawler
========================================

Copy this file to config.py and modify according to your needs.
"""

from pachong import PachongCrawler

# Example 1: Basic configuration with no proxy, default output to Excel
basic_config = {
    # Rate limiting
    'min_delay': 5,
    'max_delay': 15,
    'respect_robots': True,
    'enable_deduplication': True,
    'use_stealth': True,  # Default True for maximum anti-scraping
    # 'debug': True,  # Save rendered HTML for debugging (default False)
    # 'chrome_path': '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',  # Optional use system Chrome

    # Output
    'output': {
        'formats': ['excel'],  # Default is Excel for beginners
        # 'formats': ['excel', 'jsonl', 'sqlite'],  # Enable all
        'output_dir': './output',
    },

    # Proxies - uncomment one of below
    # 1. Static proxy list
    # 'proxies': [
    #     'http://user:password@host1:port',
    #     'http://user:password@host2:port',
    # ],

    # Cookie pool - uncomment and add your cookies
    # 'cookie_pool': [
    #     'cookie_string_here_from_browser',
    # ],
}

# Example 2: Configuration with proxy provider
proxy_config = {
    **basic_config,
    # Built-in proxy provider support will be added later
    # For now use custom getter
    'custom_proxy_getter': lambda: "http://your-proxy-here",
}

# Create crawler instance
crawler = PachongCrawler(basic_config)

# Example: Crawl Bilibili
# results = crawler.run(crawler.crawl_bilibili, ["AI", "大语言模型"])
# print(f"Crawled {len(results)} results")

# Example: Crawl Xiaohongshu by keywords
# results = crawler.run(crawler.crawl_xiaohongshu, ["美食推荐"])
# print(f"Crawled {len(results)} results")
