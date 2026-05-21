"""Configuration Example for PachongCrawler.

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
    # 'chrome_path': '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',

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

    # 2. Custom proxy getter
    # 'custom_proxy_getter': lambda: "http://your-proxy-here",

    # Cookie pool - uncomment and add your cookies
    # 'cookie_pool': [
    #     'cookie_string_here_from_browser',
    # ],
}

if __name__ == '__main__':
    # Create crawler instance
    crawler = PachongCrawler(basic_config)

    # Example: Crawl Bilibili (no cookie needed)
    # results = crawler.run(crawler.crawl_bilibili, ['AI', 'machine learning'])
    # print(f"Crawled {len(results)} results")

    # Example: Crawl Xiaohongshu by keywords (needs cookie)
    # results = crawler.run(crawler.crawl_xiaohongshu, ['food recommendations'])
    # print(f"Crawled {len(results)} results")

    # Cleanup
    # import asyncio
    # asyncio.run(crawler.close())
