"""Platform registry - maps platform names to their crawler classes."""

from pachong.platforms.bilibili import BilibiliPlatform
from pachong.platforms.wechat import WechatPlatform
from pachong.platforms.xiaohongshu import XiaohongshuPlatform
from pachong.platforms.douyin import DouyinPlatform
from pachong.platforms.kuaishou import KuaishouPlatform
from pachong.platforms.taobao import TaobaoPlatform
from pachong.platforms.jd import JDPlatform
from pachong.platforms.tieba import TiebaPlatform
from pachong.platforms.zhihu import ZhihuPlatform
from pachong.platforms.weibo import WeiboPlatform

PLATFORM_REGISTRY = {
    'bilibili': BilibiliPlatform,
    'wechat': WechatPlatform,
    'xiaohongshu': XiaohongshuPlatform,
    'douyin': DouyinPlatform,
    'kuaishou': KuaishouPlatform,
    'taobao': TaobaoPlatform,
    'jd': JDPlatform,
    'tieba': TiebaPlatform,
    'zhihu': ZhihuPlatform,
    'weibo': WeiboPlatform,
}

__all__ = ['PLATFORM_REGISTRY']
