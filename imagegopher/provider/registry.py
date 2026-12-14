from . import BING, DUCK, FAMOUSBOARD, FLICKR, GOOGLE, IMAGEFAP, KAGI, PHUN, PICTOA, PINTEREST, SITES, VIPER, WEB, YANDEX
from .bing import Bing
from .duckduckgo import DuckDuckGo
from .flickr import Flickr
from .google import Google
from .imagefap import ImageFap
from .kagi import Kagi
from .phun import Phun
from .pictoa import Pictoa
from .pinterest import Pinterest
from .vbulletin import VBulletin
from .web import WebPage
from .yandex import Yandex


PROVIDERS = {
    KAGI: Kagi(),
    GOOGLE: Google(),
    FLICKR: Flickr(),
    DUCK: DuckDuckGo(),
    BING: Bing(),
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
