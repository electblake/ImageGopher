from gallery_dl import extractor


def supports_url(url: str) -> bool:
    """Check for a matching gallery-dl extractor without fetching the URL."""
    return extractor.find(url) is not None
