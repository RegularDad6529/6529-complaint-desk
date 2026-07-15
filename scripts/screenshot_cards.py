#!/usr/bin/env python3
"""Screenshot complaint cards from the HTML viewer using Playwright.

Loads the complaint_desk.html, navigates through each card, and saves
a high-resolution PNG screenshot of each card.

Requirements:
    pip install playwright
    playwright install chromium

Usage:
    python3 screenshot_cards.py [--output-dir /tmp/card_images] [--limit N] [--only-serials 123,456,789]

Output:
    PNG files named complaint-{handle}-{serial}.png in the output directory.
    Also prints a JSON manifest of all captured cards to stdout.
"""
import argparse
import json
import os
import sys
from pathlib import Path

HTML_PATH = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "html", "complaint_desk.html")
DEFAULT_OUTPUT_DIR = "/tmp/card_images"

def main():
    parser = argparse.ArgumentParser(description="Screenshot complaint cards")
    parser.add_argument("--output-dir", default=DEFAULT_OUTPUT_DIR)
    parser.add_argument("--limit", type=int, default=0)
    parser.add_argument("--filter", default="all")
    parser.add_argument("--only-serials", default="", help="Comma-separated serial numbers to capture")
    args = parser.parse_args()

    os.makedirs(args.output_dir, exist_ok=True)
    target_serials = set()
    if args.only_serials:
        for s in args.only_serials.split(","):
            s = s.strip()
            if s:
                target_serials.add(int(s))

    manifests = []
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        context = browser.new_context(viewport={"width": 1400, "height": 900}, device_scale_factor=2)
        page = context.new_page()

        page.goto(f"file://{HTML_PATH}", wait_until="networkidle")
        page.wait_for_timeout(3000)

        counter = page.query_selector(".card-counter")
        if not counter:
            print("No card counter found.", file=sys.stderr)
            browser.close()
            return

        counter_text = counter.inner_text()
        parts = counter_text.split("/")
        total = int(parts[1].strip().split("(")[0].strip()) if len(parts) == 2 else 0
        if total == 0:
            print("No cards to screenshot.", file=sys.stderr)
            browser.close()
            return

        if args.filter != "all":
            chips = page.query_selector_all(".filter-chip")
            for chip in chips:
                if args.filter.lower() in chip.inner_text().lower():
                    chip.click()
                    page.wait_for_timeout(1000)
                    break
            counter = page.query_selector(".card-counter")
            if counter:
                counter_text = counter.inner_text()
                parts = counter_text.split("/")
                total = int(parts[1].strip().split("(")[0].strip()) if len(parts) == 2 else 0

        if args.limit > 0:
            total = min(total, args.limit)

        play_pause = page.query_selector("#play-pause")
        if play_pause:
            play_pause.click()
            page.wait_for_timeout(500)

        if target_serials:
            js_find = """
            (function(targetSerials) {
                var results = {};
                for (var i = 0; i < filteredCards.length; i++) {
                    var serial = filteredCards[i].serial_no || 0;
                    if (targetSerials.indexOf(serial) !== -1) results[serial] = i;
                }
                return JSON.stringify(results);
            })
            """
            serial_to_idx_json = page.evaluate(js_find, list(target_serials))
            serial_to_idx = json.loads(serial_to_idx_json)
            for serial, idx in serial_to_idx.items():
                page.evaluate(f"currentIndex = {idx}; renderCard();")
                page.wait_for_timeout(1500)
                handle_el = page.query_selector(".complainant-handle")
                handle = handle_el.inner_text().replace("@", "").strip() if handle_el else f"card_{serial}"
                card_el = page.query_selector("#current-card") or page.query_selector(".card")
                if not card_el: continue
                filename = f"complaint-{handle}-{serial}.png"
                filepath = os.path.join(args.output_dir, filename)
                card_el.screenshot(path=filepath)
                manifests.append({"handle": handle, "serial": str(serial), "filename": filename, "filepath": filepath, "index": idx})
        else:
            for i in range(total):
                if i > 0:
                    page.click(".nav-right")
                    page.wait_for_timeout(1500)
                handle_el = page.query_selector(".complainant-handle")
                handle = handle_el.inner_text().replace("@", "") if handle_el else f"card_{i}"
                ticket_el = page.query_selector(".ticket-id")
                ticket_text = ticket_el.inner_text() if ticket_el else ""
                serial = ""
                if "#" in ticket_text:
                    serial = ticket_text.split("#")[-1].strip().split("-")[-1].strip()
                handle_el = page.query_selector(".complainant-handle")
                if handle_el:
                    handle = handle_el.inner_text().replace("@", "").strip()
                filename = f"complaint-{handle}-{serial or i}.png"
                filepath = os.path.join(args.output_dir, filename)
                card_el = page.query_selector("#current-card") or page.query_selector(".card")
                if not card_el: continue
                card_el.screenshot(path=filepath)
                manifests.append({"handle": handle, "serial": serial, "filename": filename, "filepath": filepath, "index": i})

        browser.close()

    print(json.dumps({"cards": manifests, "output_dir": args.output_dir}))

if __name__ == "__main__":
    main()