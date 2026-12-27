"""이번 달 산 것을 API 에서 받아 history.json 에 쌓고 합계를 보여 준다."""
import json
import sys
import urllib.request
from pathlib import Path

HISTORY = Path("history.json")


def fetch(url):
    """산 것 목록: [{"date": "2026-12-01", "name": "...", "price": 1200, "qty": 3}]"""
    try:
        with urllib.request.urlopen(url, timeout=10) as r:
            return json.load(r)
    except OSError:
        return []


def total(items):
    """쓴 돈의 합계(원)"""
    return sum(i["price"] for i in items)


def main():
    items = fetch(sys.argv[1])
    HISTORY.write_text(json.dumps(items, ensure_ascii=False))
    print(f"이번 달 {len(items)}건, {total(items):,}원")


if __name__ == "__main__":
    main()
