#!/usr/bin/env python3

from __future__ import annotations

import argparse
import csv
import json
import sys
import time
from pathlib import Path
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen


ENDPOINT = "https://pubhtml5.com/hostInfo/get-homepage-books.php"

HEADERS_BASE = {
    "accept": "application/json, text/javascript, */*; q=0.01",
    "accept-language": "ko-KR,ko;q=0.7",
    "cache-control": "no-cache",
    "content-type": "application/x-www-form-urlencoded; charset=UTF-8",
    "cookie": "_gcl_au=1.1.773175498.1776082068; cf_clearance=CMBW3vXlr0GlqpHXGVGYcIcDIx5ewT_OqJOWMKoo7xk-1776082068-1.2.1.1-x6uWIx3gW8S3t2gnW45yChP3t74.fNn_EM_5wLU19e4TPiClJRNdQv1wjd0pBvVe3XOJXlWSm.OmC7yNLX_xCDXL3Mz_lirD8lJwqzqi5b3J31UvtnFrOcwpLpS9yn87Rx1C8wYAtSYcC04GIx6XJDU0Fy10b_OvTz1kyVTq0vCnVJfMehjGj58NGr5ooxlGYG7Yh0RJ9DlSjIpVRn5QuLyGRcVwUU7bh2zgBjXiBkCHZYIxbkpe2fg8E5vlVXLhX7GhkGhbPrtMaoyvq_vSdWIP7aRYJhfX1yedZA.sL6qL06x8OwGiWxqrhfZ95T1ua1kaCXcRDZ430yOWB017Ww",
    "origin": "https://pubhtml5.com",
    "pragma": "no-cache",
    "priority": "u=1, i",
    "sec-ch-ua": '"Chromium";v="146", "Not-A.Brand";v="24", "Brave";v="146"',
    "sec-ch-ua-mobile": "?0",
    "sec-ch-ua-platform": '"macOS"',
    "sec-fetch-dest": "empty",
    "sec-fetch-mode": "cors",
    "sec-fetch-site": "same-origin",
    "sec-gpc": "1",
    "user-agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/146.0.0.0 Safari/537.36",
    "x-requested-with": "XMLHttpRequest",
}

CSV_FIELDS = [
    "source_page",
    "bookid",
    "userId",
    "uName",
    "uEmail",
    "uLink",
    "bLink",
    "pageWidth",
    "pageHeight",
    "title",
    "description",
    "url",
    "newTime",
    "label",
    "isNew",
    "isLiked",
]


def build_headers(slug: str) -> dict[str, str]:
    return {
        **HEADERS_BASE,
        "referer": f"https://pubhtml5.com/homepage/{slug}/",
    }


def build_form_data(page: int, user_id: str, last_time: str) -> dict[str, str]:
    return {
        "pageSize": "20",
        "lastTime": last_time,
        "userid": user_id,
        "page": str(page),
        "myUid": "-1",
    }


def fetch_page(page: int, slug: str, user_id: str, last_time: str, timeout: float) -> dict[str, Any]:
    form_data = build_form_data(page=page, user_id=user_id, last_time=last_time)
    body = urlencode(form_data).encode("utf-8")
    request = Request(ENDPOINT, data=body, headers=build_headers(slug), method="POST")

    try:
        with urlopen(request, timeout=timeout) as response:
            payload = response.read().decode("utf-8")
    except HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"HTTP {exc.code} on page {page}: {detail}") from exc
    except URLError as exc:
        raise RuntimeError(f"Network error on page {page}: {exc.reason}") from exc

    try:
        data = json.loads(payload)
    except json.JSONDecodeError as exc:
        raise RuntimeError(f"Invalid JSON on page {page}: {payload[:200]}") from exc

    if not isinstance(data, dict):
        raise RuntimeError(f"Unexpected payload type on page {page}: {type(data).__name__}")

    return data


def write_csv(rows: list[dict[str, Any]], output_path: Path) -> None:
    output_path.parent.mkdir(parents=True, exist_ok=True)
    with output_path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=CSV_FIELDS, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


def dedupe_rows(rows: list[dict[str, Any]], key: str) -> list[dict[str, Any]]:
    seen: set[Any] = set()
    deduped: list[dict[str, Any]] = []

    for row in rows:
        value = row.get(key)
        if value in seen:
            continue
        seen.add(value)
        deduped.append(row)

    return deduped


def scrape(
    output_path: Path,
    slug: str,
    user_id: str,
    last_time: str,
    start_page: int,
    timeout: float,
    delay: float,
) -> tuple[int, int]:
    page = start_page
    rows: list[dict[str, Any]] = []

    while True:
        data = fetch_page(page=page, slug=slug, user_id=user_id, last_time=last_time, timeout=timeout)
        if data.get("status") != 1:
            raise RuntimeError(f"Unexpected status on page {page}: {data!r}")

        values = data.get("values")
        if not isinstance(values, list):
            raise RuntimeError(f"Unexpected values payload on page {page}: {data!r}")

        print(f"page={page} rows={len(values)}", file=sys.stderr)

        if not values:
            break

        for item in values:
            row = {"source_page": page}
            if isinstance(item, dict):
                row.update(item)
            rows.append(row)

        page += 1
        if delay > 0:
            time.sleep(delay)

    write_csv(rows, output_path)
    return page, len(rows)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Scrape paginated PubHTML5 homepage books into CSV.")
    parser.add_argument("--slug", default="hmeo", help="PubHTML5 homepage slug, e.g. hmeo or bbar.")
    parser.add_argument("--user-id", default="305839", help="PubHTML5 user id used by the homepage API.")
    parser.add_argument(
        "--last-time",
        default=time.strftime("%Y-%m-%d %H:%M:%S"),
        help="Timestamp to send as lastTime in the homepage API request.",
    )
    parser.add_argument(
        "--output",
        default="output/pubhtml5_books.csv",
        help="Raw CSV output path relative to the current working directory.",
    )
    parser.add_argument(
        "--dedupe-output",
        default="output/pubhtml5_books_unique.csv",
        help="Optional deduplicated CSV output path. Pass an empty string to skip.",
    )
    parser.add_argument("--start-page", type=int, default=1, help="First page to request.")
    parser.add_argument("--timeout", type=float, default=30.0, help="Per-request timeout in seconds.")
    parser.add_argument("--delay", type=float, default=0.15, help="Delay between page requests in seconds.")
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    output_path = Path(args.output).resolve()
    dedupe_output_path = Path(args.dedupe_output).resolve() if args.dedupe_output else None

    try:
        stop_page, total_rows = scrape(
            output_path=output_path,
            slug=args.slug,
            user_id=args.user_id,
            last_time=args.last_time,
            start_page=args.start_page,
            timeout=args.timeout,
            delay=args.delay,
        )
    except Exception as exc:  # pragma: no cover - CLI surface
        print(f"error: {exc}", file=sys.stderr)
        return 1

    raw_rows = list(csv.DictReader(output_path.open(encoding="utf-8")))
    unique_rows = dedupe_rows(raw_rows, key="bookid")

    if dedupe_output_path is not None:
        write_csv(unique_rows, dedupe_output_path)

    summary = f"wrote {total_rows} raw rows to {output_path}"
    if dedupe_output_path is not None:
        summary += f"; wrote {len(unique_rows)} unique rows to {dedupe_output_path}"
    summary += f"; stopped after empty page {stop_page}"
    print(summary, file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
