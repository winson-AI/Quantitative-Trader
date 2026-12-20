"""Recent quantitative trading preprints. Never execute content from a feed."""

import re

import httpx
from defusedxml import ElementTree

URL = "https://export.arxiv.org/api/query?search_query=cat:q-fin.TR&sortBy=submittedDate&sortOrder=descending&max_results=10"


def read_papers():
    response = httpx.get(
        URL, timeout=12, headers={"User-Agent": "QuantFlow-local/0.1 (research reader)"}
    )
    response.raise_for_status()
    root = ElementTree.fromstring(response.content)
    papers = []
    for entry in root.findall("{*}entry"):
        paper_id = entry.findtext("{*}id", "").rsplit("/", 1)[-1]
        if not re.fullmatch(r"\d{4}\.\d{4,5}(v\d+)?", paper_id):
            continue
        papers.append(
            {
                "url": f"https://arxiv.org/abs/{paper_id}",
                "title": " ".join(entry.findtext("{*}title", "").split()),
                "published": entry.findtext("{*}published", "")[:10],
                "authors": [a.text for a in entry.findall("{*}author/{*}name")],
            }
        )
    if not papers:
        raise ValueError("empty feed")
    return papers
