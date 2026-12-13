def preview_bytes(img):
    img.scroll_into_view_if_needed()
    img.evaluate("img => img.decode()")
    return img.screenshot(type="jpeg", quality=78)


def scripts(page):
    return page.locator("script:not([src])").evaluate_all(
        "nodes => nodes.map(n => n.textContent).join('\\n')")


def request_bytes(page, url, timeout):
    response = page.request.get(url, fail_on_status_code=True, timeout=timeout)
    body = response.body()
    response.dispose()
    return body
