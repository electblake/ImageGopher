from . import (BAIDU, BELLAZON, BING, BUNKR, DUCK, EROME, FAMOUSBOARD, FLICKR, GOOGLE, IMAGEFAP, IMGUR,
               KAGI, LISTAL, PHUN, PICTOA, PINTEREST, PORNGIFPIC, REDDIT, REDGIFS, SCROLLLER, SITES,
               STARTPAGE, TUMBLR, VIPER, WEB, YANDEX)
from .baidu import Baidu
from .bellazon import Bellazon
from .bunkr import Bunkr
from .bing import Bing
from .duckduckgo import DuckDuckGo
from .erome import EroMe
from .flickr import Flickr
from .google import Google
from .imagefap import ImageFap
from .imgur import Imgur
from .kagi import Kagi
from .listal import Listal
from .phun import Phun
from .pictoa import Pictoa
from .pinterest import Pinterest
from .porngifpic import PornGIFPic
from .reddit import Reddit
from .redgifs import RedGIFs
from .scrolller import Scrolller
from .startpage import Startpage
from .tumblr import Tumblr
from .vbulletin import VBulletin
from .web import WebPage
from .yandex import Yandex


PROVIDERS = {
    KAGI: Kagi(),
    GOOGLE: Google(),
    FLICKR: Flickr(),
    DUCK: DuckDuckGo(),
    BING: Bing(),
    BAIDU: Baidu(),
    STARTPAGE: Startpage(),
    YANDEX: Yandex(),
    VIPER: VBulletin(SITES[VIPER], visible=False),
    FAMOUSBOARD: VBulletin(SITES[FAMOUSBOARD], visible=True),
    PHUN: Phun(),
    IMAGEFAP: ImageFap(),
    PICTOA: Pictoa(),
    PINTEREST: Pinterest(),
    REDGIFS: RedGIFs(),
    EROME: EroMe(),
    IMGUR: Imgur(),
    SCROLLLER: Scrolller(),
    REDDIT: Reddit(),
    BELLAZON: Bellazon(),
    LISTAL: Listal(),
    BUNKR: Bunkr(),
    PORNGIFPIC: PornGIFPic(),
    TUMBLR: Tumblr(),
    WEB: WebPage(),
}

LINK_SCANNERS = {name: PROVIDERS[name] for name in (VIPER, FAMOUSBOARD)}
