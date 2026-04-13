#!/usr/bin/env python3

from __future__ import annotations

import csv
import json
import re
import unicodedata
from collections import Counter
from pathlib import Path


ROOT = Path(__file__).resolve().parent.parent
OUTPUT_DIR = ROOT / "output"
OUTPUT_HTML = OUTPUT_DIR / "pubhtml5_gallery.html"
DOCS_DIR = ROOT / "docs"
DOCS_HTML = DOCS_DIR / "index.html"
NOJEKYLL_FILE = DOCS_DIR / ".nojekyll"

PRIMARY_CSV = OUTPUT_DIR / "pubhtml5_books_unique.csv"

FIELDS = [
    "source_page",
    "bookid",
    "userId",
    "uName",
    "uLink",
    "bLink",
    "title",
    "description",
    "url",
    "pageWidth",
    "pageHeight",
]

LOWER_HYPHEN_SLUG_RE = re.compile(r"-?[a-z0-9]+(?:-[a-z0-9]+){2,}-?")
EDGE_HYPHEN_SLUG_RE = re.compile(r"-+[A-Za-z0-9]+(?:-[A-Za-z0-9]+)+-+")
MIXED_HYPHEN_CHAIN_RE = re.compile(r"\b(?:[A-Za-z0-9]+-){2,}[A-Za-z0-9]+\b")
WORD_TOKEN_RE = re.compile(r"[A-Za-z]+")
COPY_CLONE_SUFFIX_RE = re.compile(r"(?i)\s+clone$")
NUMBERED_COPY_SUFFIX_RE = re.compile(r"\s*\(\d+\)$")
NON_ALNUM_RE = re.compile(r"[\W_]+", re.UNICODE)
LANGUAGE_MARKERS = {
    "hindi",
    "bengali",
    "marathi",
    "tamil",
    "telugu",
    "urdu",
    "punjabi",
    "gujarati",
    "malayalam",
    "kannada",
    "sanskrit",
}


def load_english_lexicon() -> set[str]:
    lexicon: set[str] = set()
    for path_str in ("/usr/share/dict/words", "/usr/share/dict/propernames", "/usr/share/dict/connectives"):
        path = Path(path_str)
        if not path.exists():
            continue
        with path.open(encoding="utf-8", errors="ignore") as handle:
            for line in handle:
                word = line.strip().lower()
                if re.fullmatch(r"[a-z][a-z'-]*", word):
                    lexicon.add(word.strip("'"))
    lexicon.update({"esl", "phonics", "storybook", "workbook"})
    return lexicon


ENGLISH_LEXICON = load_english_lexicon()


def label_for_csv(name: str) -> str:
    if name == "pubhtml5_books_unique.csv":
        return "Combined Unique"
    if name == "pubhtml5_books.csv":
        return "Combined Raw"

    stem = name.removesuffix(".csv").removeprefix("pubhtml5_books_")
    if stem.endswith("_unique"):
        slug = stem.removesuffix("_unique")
        return f"{slug} Unique"
    return f"{stem} Raw"


def suppress_clone_rows(rows: list[dict[str, str]]) -> list[dict[str, str]]:
    titles = {row.get("title", "") for row in rows}
    filtered: list[dict[str, str]] = []

    for row in rows:
        title = row.get("title", "")
        if title.endswith("_clone") and title[:-6] in titles:
            continue
        filtered.append(row)

    return filtered


def format_display_text(text: str) -> str:
    raw = (text or "").strip()
    if not raw:
        return ""

    value = re.sub(r"_+", " ", raw)

    if LOWER_HYPHEN_SLUG_RE.fullmatch(raw):
        value = re.sub(r"^-+|-+$", "", value).replace("-", " ")

    if EDGE_HYPHEN_SLUG_RE.fullmatch(raw):
        value = re.sub(r"^-+|-+$", "", value)

    def replace_mixed_slug(match: re.Match[str]) -> str:
        chunk = match.group(0)
        hyphen_count = chunk.count("-")
        tokens = chunk.split("-")
        upper_or_numeric_count = sum(token == token.upper() or bool(re.search(r"\d", token)) for token in tokens)
        upper_or_numeric_ratio = upper_or_numeric_count / len(tokens)

        if hyphen_count >= 3 or upper_or_numeric_ratio >= 0.5 or re.search(r"\d", chunk):
            return chunk.replace("-", " ")
        return chunk

    value = MIXED_HYPHEN_CHAIN_RE.sub(replace_mixed_slug, value)
    return re.sub(r"\s+", " ", value).strip()


def strip_copy_suffixes(text: str) -> tuple[str, int]:
    value = (text or "").strip()
    removed = 0

    while value:
        updated = COPY_CLONE_SUFFIX_RE.sub("", value).strip()
        if updated != value:
            value = updated
            removed += 1
            continue

        updated = NUMBERED_COPY_SUFFIX_RE.sub("", value).strip()
        if updated != value:
            value = updated
            removed += 1
            continue

        break

    return value.strip(" -_."), removed


def clean_display_text(text: str) -> tuple[str, int]:
    formatted = format_display_text(text)
    if not formatted:
        return "", 0

    cleaned, removed = strip_copy_suffixes(formatted)
    return cleaned or formatted, removed


def build_title_dedupe_key(title: str, description: str = "") -> str:
    seed = (title or description).casefold()
    normalized = NON_ALNUM_RE.sub(" ", seed)
    return re.sub(r"\s+", " ", normalized).strip()


def has_non_latin_letters(text: str) -> bool:
    for char in text:
        if not char.isalpha():
            continue
        if "LATIN" not in unicodedata.name(char, ""):
            return True
    return False


def is_english_token(token: str) -> bool:
    if token in ENGLISH_LEXICON:
        return True
    if len(token) <= 1:
        return False
    if token.endswith("ies") and token[:-3] + "y" in ENGLISH_LEXICON:
        return True
    if token.endswith("s") and token[:-1] in ENGLISH_LEXICON:
        return True
    return False


def is_probably_english(title: str, description: str) -> bool:
    raw_joined = " ".join(part for part in [title, description] if part).strip()
    if not raw_joined:
        return False
    if has_non_latin_letters(raw_joined):
        return False

    lowered = raw_joined.lower()
    if any(marker in lowered for marker in LANGUAGE_MARKERS):
        return False

    display_title = format_display_text(title)
    display_description = format_display_text(description)
    display_parts: list[str] = []
    if display_title:
        display_parts.append(display_title)
    if display_description and display_description.lower() != display_title.lower():
        display_parts.append(display_description)
    display_joined = " ".join(display_parts).strip()
    original_tokens = WORD_TOKEN_RE.findall(display_joined)
    scored_tokens = [
        token.lower()
        for token in original_tokens
        if len(token) > 1 and not (token.isupper() and len(token) <= 3)
    ]

    if not scored_tokens:
        return False

    english_count = sum(is_english_token(token) for token in scored_tokens)
    ratio = english_count / len(scored_tokens)

    if ratio >= 0.75:
        return True
    if english_count >= 4 and ratio >= 0.6:
        return True
    return False


def suppress_non_english_rows(rows: list[dict[str, str]]) -> list[dict[str, str]]:
    return [
        row
        for row in rows
        if is_probably_english(row.get("title", ""), row.get("description", ""))
    ]


def prepare_gallery_rows(rows: list[dict[str, str]]) -> list[dict[str, str]]:
    prepared: list[dict[str, str]] = []

    for row in rows:
        entry = dict(row)
        title, copy_penalty = clean_display_text(row.get("title", ""))
        description, _ = clean_display_text(row.get("description", ""))

        if description.casefold() == title.casefold():
            description = ""

        entry["title"] = title
        entry["description"] = description
        entry["_rawTitle"] = row.get("title", "")
        entry["_copyPenalty"] = str(copy_penalty)
        entry["_titleKey"] = build_title_dedupe_key(title, description)
        prepared.append(entry)

    return prepared


def score_title_duplicate_row(row: dict[str, str]) -> tuple[int, int, int, int]:
    source_page = row.get("source_page", "")
    bookid = row.get("bookid", "")
    source_page_value = int(source_page) if source_page.isdigit() else 10**9
    bookid_value = int(bookid) if bookid.isdigit() else 10**12
    copy_penalty = int(row.get("_copyPenalty", "0") or "0")

    return (
        copy_penalty,
        len(row.get("_rawTitle", "")),
        source_page_value,
        bookid_value,
    )


def suppress_duplicate_title_rows(rows: list[dict[str, str]]) -> list[dict[str, str]]:
    chosen_by_key: dict[str, dict[str, str]] = {}
    ordered_refs: list[tuple[str, object]] = []

    for row in rows:
        key = row.get("_titleKey", "")
        if not key:
            ordered_refs.append(("row", row))
            continue

        current = chosen_by_key.get(key)
        if current is None:
            chosen_by_key[key] = row
            ordered_refs.append(("key", key))
            continue

        if score_title_duplicate_row(row) < score_title_duplicate_row(current):
            chosen_by_key[key] = row

    deduped: list[dict[str, str]] = []
    for kind, value in ordered_refs:
        row = chosen_by_key[value] if kind == "key" else value
        cleaned_row = dict(row)
        cleaned_row.pop("_rawTitle", None)
        cleaned_row.pop("_copyPenalty", None)
        cleaned_row.pop("_titleKey", None)
        deduped.append(cleaned_row)

    return deduped


def read_dataset(path: Path) -> dict[str, object]:
    rows: list[dict[str, str]] = []

    with path.open(encoding="utf-8") as handle:
        reader = csv.DictReader(handle)
        for row in reader:
            entry = {field: row.get(field, "") for field in FIELDS}
            entry["imageUrl"] = f"https://online.pubhtml5.com/{entry['uLink']}/{entry['bLink']}/files/shot.jpg"
            rows.append(entry)

    rows = suppress_clone_rows(rows)
    rows = suppress_non_english_rows(rows)
    rows = prepare_gallery_rows(rows)
    rows = suppress_duplicate_title_rows(rows)

    source_counts = Counter(row["uLink"] for row in rows if row["uLink"])
    return {
        "id": path.stem,
        "label": label_for_csv(path.name),
        "fileName": path.name,
        "rowCount": len(rows),
        "sources": sorted(source_counts),
        "sourceCounts": dict(sorted(source_counts.items())),
        "rows": rows,
    }


def escape_script_json(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/")


def build_html(dataset: dict[str, object]) -> str:
    dataset_json = escape_script_json(dataset)

    return f"""<!DOCTYPE html>
<html lang="ko">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>PubHTML5 CSV Gallery</title>
  <style>
    :root {{
      --paper: #f5efe2;
      --paper-strong: #ede1c8;
      --ink: #1f2a23;
      --muted: #55645b;
      --line: rgba(31, 42, 35, 0.14);
      --card: rgba(255, 252, 244, 0.86);
      --accent: #0d6b57;
      --accent-soft: rgba(13, 107, 87, 0.12);
      --shadow: 0 16px 40px rgba(60, 54, 37, 0.14);
      --radius: 20px;
    }}

    * {{
      box-sizing: border-box;
    }}

    body {{
      margin: 0;
      color: var(--ink);
      font-family: "Avenir Next", "Segoe UI Variable", "Noto Sans KR", sans-serif;
      background:
        radial-gradient(circle at top left, rgba(214, 185, 126, 0.28), transparent 34%),
        radial-gradient(circle at top right, rgba(13, 107, 87, 0.15), transparent 28%),
        linear-gradient(180deg, #fbf7ed 0%, #f2ead9 100%);
      min-height: 100vh;
    }}

    body::before {{
      content: "";
      position: fixed;
      inset: 0;
      pointer-events: none;
      background-image:
        linear-gradient(rgba(31, 42, 35, 0.03) 1px, transparent 1px),
        linear-gradient(90deg, rgba(31, 42, 35, 0.03) 1px, transparent 1px);
      background-size: 24px 24px;
      mask-image: linear-gradient(180deg, rgba(0, 0, 0, 0.38), transparent 80%);
    }}

    .shell {{
      width: min(1600px, calc(100vw - 24px));
      margin: 0 auto;
      padding: 16px 0 28px;
    }}

    .hero {{
      background: linear-gradient(135deg, rgba(255, 249, 237, 0.95), rgba(250, 240, 214, 0.88));
      border: 1px solid rgba(82, 64, 24, 0.09);
      border-radius: 20px;
      box-shadow: 0 12px 28px rgba(60, 54, 37, 0.11);
      padding: 16px 18px;
      position: sticky;
      top: 8px;
      z-index: 5;
      backdrop-filter: blur(10px);
    }}

    .controls {{
      display: grid;
      grid-template-columns: minmax(280px, 1fr);
      gap: 0;
      align-items: center;
    }}

    .control {{
      display: flex;
      flex-direction: column;
      gap: 4px;
    }}

    .label {{
      font-size: 10px;
      font-weight: 700;
      letter-spacing: 0.08em;
      text-transform: uppercase;
      color: var(--muted);
    }}

    select,
    input {{
      width: 100%;
      border: 1px solid var(--line);
      border-radius: 10px;
      padding: 8px 10px;
      background: rgba(255, 255, 255, 0.92);
      color: var(--ink);
      font: inherit;
      font-size: 13px;
      min-height: 36px;
    }}

    .scroll-sentinel {{
      height: 4px;
    }}

    .gallery {{
      display: grid;
      grid-template-columns: repeat(auto-fill, minmax(150px, 1fr));
      gap: 10px;
    }}

    .card {{
      background: var(--card);
      border: 1px solid rgba(82, 64, 24, 0.08);
      border-radius: 14px;
      box-shadow: 0 8px 18px rgba(74, 56, 26, 0.08);
      overflow: hidden;
      display: flex;
      flex-direction: column;
      min-height: 100%;
    }}

    .thumb {{
      position: relative;
      aspect-ratio: 3 / 4;
      background:
        linear-gradient(150deg, rgba(13, 107, 87, 0.16), rgba(218, 180, 83, 0.18)),
        linear-gradient(180deg, rgba(255, 255, 255, 0.6), rgba(237, 225, 200, 0.9));
      overflow: hidden;
      display: block;
      cursor: pointer;
      text-decoration: none;
    }}

    .thumb img {{
      width: 100%;
      height: 100%;
      object-fit: cover;
      display: block;
      background: rgba(255, 255, 255, 0.6);
      opacity: 0;
      transition: opacity 140ms ease;
    }}

    .thumb img.is-loaded {{
      opacity: 1;
    }}

    .thumb-fallback {{
      position: absolute;
      inset: 0;
      display: none;
      align-items: end;
      padding: 10px;
      font-family: "Iowan Old Style", "Palatino Linotype", "Book Antiqua", Georgia, serif;
      font-size: 14px;
      line-height: 1.12;
      letter-spacing: -0.04em;
      color: rgba(31, 42, 35, 0.74);
      background:
        linear-gradient(180deg, transparent 20%, rgba(255, 252, 244, 0.95) 100%);
    }}

    .card-body {{
      padding: 10px;
      display: flex;
      flex: 1;
      flex-direction: column;
      gap: 5px;
    }}

    .badge-row {{
      display: flex;
      justify-content: space-between;
      gap: 8px;
      align-items: center;
      font-size: 10px;
      color: var(--muted);
      text-transform: uppercase;
      letter-spacing: 0.08em;
      font-weight: 700;
    }}

    .badge {{
      background: var(--accent-soft);
      color: var(--accent);
      border-radius: 999px;
      padding: 5px 7px;
      line-height: 1;
    }}

    .title {{
      margin: 0;
      font-family: "Iowan Old Style", "Palatino Linotype", "Book Antiqua", Georgia, serif;
      font-size: 15px;
      line-height: 1.08;
      letter-spacing: -0.03em;
      overflow-wrap: anywhere;
      word-break: break-word;
    }}

    .desc {{
      margin: 0;
      color: var(--muted);
      font-size: 11px;
      line-height: 1.35;
      overflow-wrap: anywhere;
      word-break: break-word;
    }}

    .empty {{
      border: 1px dashed rgba(31, 42, 35, 0.2);
      border-radius: 16px;
      padding: 28px 18px;
      text-align: center;
      color: var(--muted);
      background: rgba(255, 255, 255, 0.6);
      font-size: 13px;
    }}

    @media (max-width: 980px) {{
      .controls {{
        grid-template-columns: 1fr;
      }}
    }}

    @media (max-width: 680px) {{
      .shell {{
        width: min(100vw - 20px, 1400px);
        padding-top: 10px;
      }}

      .hero {{
        padding: 12px;
        border-radius: 16px;
        position: static;
      }}

      .controls {{
        grid-template-columns: 1fr;
      }}

      .results-bar {{
        flex-direction: column;
        align-items: stretch;
      }}
    }}
  </style>
</head>
<body>
  <div class="shell">
    <section class="hero">
      <div class="controls">
        <label class="control">
          <span class="label">Search</span>
          <input id="searchInput" type="search" placeholder="제목, 설명, slug, 사용자명 검색">
        </label>
      </div>
    </section>

    <main id="gallery" class="gallery"></main>
    <div id="scrollSentinel" class="scroll-sentinel" aria-hidden="true"></div>
  </div>

  <script>
    const dataset = {dataset_json};
    const BLANK_IMAGE = "data:image/gif;base64,R0lGODlhAQABAIAAAAAAAP///ywAAAAAAQABAAACAUwAOw==";
    const state = {{
      search: "",
      pageSize: 120,
      visibleCount: 120,
    }};

    const searchInput = document.getElementById("searchInput");
    const gallery = document.getElementById("gallery");
    const scrollSentinel = document.getElementById("scrollSentinel");
    let imageObserver = null;
    let scrollObserver = null;

    function formatNumber(value) {{
      return new Intl.NumberFormat("ko-KR").format(value);
    }}

    function normalize(text) {{
      return (text ?? "").toString().toLowerCase();
    }}

    function escapeHtml(text) {{
      return (text ?? "")
        .toString()
        .replaceAll("&", "&amp;")
        .replaceAll("<", "&lt;")
        .replaceAll(">", "&gt;")
        .replaceAll('"', "&quot;")
        .replaceAll("'", "&#39;");
    }}

    function compareRows(a, b) {{
      return a.title.localeCompare(b.title);
    }}

    function filteredRows() {{
      const query = normalize(state.search).trim();

      return dataset.rows
        .filter((row) => {{
          if (!query) {{
            return true;
          }}
          const haystack = [
            row.title,
            row.description,
            row.uName,
            row.uLink,
            row.bLink,
            row.bookid,
          ].map(normalize).join(" ");
          return haystack.includes(query);
        }})
        .slice()
        .sort(compareRows);
    }}

    function cardTemplate(row) {{
      const title = row.title || "(untitled)";
      const description = row.description || "";
      const showDescription = Boolean(description);
      const safeTitle = escapeHtml(title);
      const safeDescription = escapeHtml(description);
      const safeSourceSlug = escapeHtml(row.uLink);
      const safeBookUrl = escapeHtml(row.url);
      const safeImageUrl = escapeHtml(row.imageUrl);
      const safeFileSlug = escapeHtml(row.bLink);

      return `
        <article class="card">
          <a class="thumb" href="${{safeBookUrl}}" target="_blank" rel="noreferrer">
            <img src="${{BLANK_IMAGE}}" data-src="${{safeImageUrl}}" alt="${{safeTitle}}" decoding="async" referrerpolicy="no-referrer">
            <div class="thumb-fallback">${{safeSourceSlug}}/${{safeFileSlug}}</div>
          </a>
          <div class="card-body">
            <div class="badge-row">
              <span class="badge">${{safeSourceSlug}}</span>
              <span>Page ${{row.source_page}}</span>
            </div>
            <h2 class="title">${{safeTitle}}</h2>
            ${{showDescription ? `<p class="desc">${{safeDescription}}</p>` : ""}}
          </div>
        </article>
      `;
    }}

    function hydrateImage(img) {{
      if (!img.dataset.src) {{
        return;
      }}
      img.src = img.dataset.src;
      img.removeAttribute("data-src");
    }}

    function handleImageError(event) {{
      const img = event.currentTarget;
      img.style.display = "none";
      const fallback = img.nextElementSibling;
      if (fallback) {{
        fallback.style.display = "flex";
      }}
    }}

    function handleImageLoad(event) {{
      event.currentTarget.classList.add("is-loaded");
    }}

    function wireDynamicImages() {{
      const images = Array.from(document.querySelectorAll(".thumb img"));

      if ("IntersectionObserver" in window) {{
        if (imageObserver) {{
          imageObserver.disconnect();
        }}
        imageObserver = new IntersectionObserver((entries) => {{
          entries.forEach((entry) => {{
            if (!entry.isIntersecting) {{
              return;
            }}
            hydrateImage(entry.target);
            imageObserver.unobserve(entry.target);
          }});
        }}, {{ rootMargin: "420px 0px" }});
      }}

      images.forEach((img) => {{
        img.addEventListener("error", handleImageError, {{ once: true }});
        img.addEventListener("load", handleImageLoad, {{ once: true }});

        if (imageObserver) {{
          imageObserver.observe(img);
        }} else {{
          hydrateImage(img);
        }}
      }});
    }}

    function loadMoreRows() {{
      const rows = filteredRows();
      if (state.visibleCount >= rows.length) {{
        return;
      }}
      state.visibleCount = Math.min(rows.length, state.visibleCount + state.pageSize);
      render();
    }}

    function ensureScrollObserver() {{
      if (scrollObserver || !("IntersectionObserver" in window)) {{
        return;
      }}

      scrollObserver = new IntersectionObserver((entries) => {{
        entries.forEach((entry) => {{
          if (entry.isIntersecting) {{
            loadMoreRows();
          }}
        }});
      }}, {{ rootMargin: "900px 0px" }});

      scrollObserver.observe(scrollSentinel);
    }}

    function render() {{
      const rows = filteredRows();
      const visibleCount = Math.min(rows.length, state.visibleCount);
      const pageRows = rows.slice(0, visibleCount);

      if (pageRows.length === 0) {{
        gallery.innerHTML = '<div class="empty">검색 결과가 없습니다. 검색어를 줄이거나 다른 검색어를 써보세요.</div>';
        return;
      }}

      gallery.innerHTML = pageRows.map(cardTemplate).join("");
      wireDynamicImages();
    }}

    function initControls() {{
      searchInput.addEventListener("input", (event) => {{
        state.search = event.target.value;
        state.visibleCount = state.pageSize;
        render();
      }});

      ensureScrollObserver();
    }}

    initControls();
    render();
  </script>
</body>
</html>
"""


def main() -> int:
    if not PRIMARY_CSV.exists():
        raise SystemExit(f"Missing required dataset: {PRIMARY_CSV}")

    html = build_html(read_dataset(PRIMARY_CSV))
    DOCS_DIR.mkdir(exist_ok=True)
    OUTPUT_HTML.write_text(html, encoding="utf-8")
    DOCS_HTML.write_text(html, encoding="utf-8")
    NOJEKYLL_FILE.write_text("", encoding="utf-8")
    print(f"Wrote {OUTPUT_HTML}")
    print(f"Wrote {DOCS_HTML}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
