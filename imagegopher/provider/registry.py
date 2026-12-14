from . import (BAIDU, BING, DUCK, FAMOUSBOARD, FLICKR, GOOGLE, IMAGEFAP, KAGI, PHUN, PICTOA,
               PINTEREST, SITES, STARTPAGE, VIPER, WEB, YANDEX)
from .baidu import Baidu
from .bing import Bing
from .duckduckgo import DuckDuckGo
from .flickr import Flickr
from .google import Google
from .imagefap import ImageFap
from .kagi import Kagi
from .phun import Phun
from .pictoa import Pictoa
from .pinterest import Pinterest
from .startpage import Startpage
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
    WEB: WebPage(),
}

LINK_SCANNERS = {name: PROVIDERS[name] for name in (VIPER, FAMOUSBOARD)}
