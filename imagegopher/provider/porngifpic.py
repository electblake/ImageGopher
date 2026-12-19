from PySide6.QtCore import QBuffer, QIODevice, Qt
from PySide6.QtGui import QImage

from ..backend.browser import request_bytes
from ..backend.gallery_dl import Message, search_extractor
from . import PORNGIFPIC, SITES
from .base import SearchProvider


class PornGIFPic(SearchProvider):
    uses_browser_search = False
    supports_links = True
    source_referer = True

    def open(self, page, url, seen, timeout):
        for kind, media, pin in search_extractor(url, timeout):
            if kind == Message.Url and media not in seen:
                source = SITES[PORNGIFPIC] + "pin/" + pin["slug"]
                metadata = (media, source, pin["title"], pin["width"], pin["height"])
                # Keep just a still frame of animated pins in the search history.
                data = request_bytes(page, media, timeout, thumbnail=False, headers={"Referer": source})
                image = QImage.fromData(data).scaled(320, 320, Qt.KeepAspectRatio, Qt.SmoothTransformation)
                preview = QBuffer()
                preview.open(QIODevice.WriteOnly)
                image.save(preview, "JPEG", 80)
                yield metadata, bytes(preview.data())
