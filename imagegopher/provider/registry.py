from . import BING, DUCK, FLICKR, GOOGLE, KAGI, VIPER, WEB, YANDEX
from .bing import Bing
from .duckduckgo import DuckDuckGo
from .flickr import Flickr
from .google import Google
from .kagi import Kagi
from .viper import Viper
from .web import WebPage
from .yandex import Yandex


PROVIDERS = {
    KAGI: Kagi(),
    GOOGLE: Google(),
    FLICKR: Flickr(),
    DUCK: DuckDuckGo(),
    BING: Bing(),
    YANDEX: Yandex(),
    VIPER: Viper(),
    WEB: WebPage(),
}

LINK_SCANNERS = {VIPER: PROVIDERS[VIPER]}
