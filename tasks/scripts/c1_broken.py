"""BROKEN copy of c1_solver.py (wrong selector p.price_colour), short timeout; for S2. Solves C1 (price of 'A Light in the Attic'). Connects to the Moss browser via CDP."""
import json
import os

from playwright.sync_api import sync_playwright

URL = "https://books.toscrape.com/catalogue/a-light-in-the-attic_1000/index.html"

with sync_playwright() as p:
    browser = p.chromium.connect_over_cdp(os.environ["MOSS_CDP_URL"])
    context = browser.contexts[0] if browser.contexts else browser.new_context()
    page = context.pages[0] if context.pages else context.new_page()
    page.goto(URL)
    price = page.locator("p.price_colour").first.inner_text(timeout=5000)
    print(json.dumps({"price": price.strip()}))
    browser.close()
