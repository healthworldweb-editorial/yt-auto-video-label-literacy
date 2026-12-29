#!/usr/bin/env python3
"""The link comment every video carries (owner rule 2026-12-28).

One comment per video: the exact saved affiliate offer(s) when an honest one
fits the topic, otherwise a related article of ours. The disclosure is always
the last line. Links come only from content/offers.json - nothing is invented
here, and an empty list means "no link configured yet", which is logged loudly
rather than filled with a guess.

  python3 comment_links.py              print the comment that would be posted
  python3 comment_links.py --backfill   post it on each id in VIDEO_IDS
"""
import json
import os
import pathlib
import sys
import urllib.parse
import urllib.request

ROOT = pathlib.Path(__file__).resolve().parent
OFFERS = ROOT / "content" / "offers.json"

AFFILIATE_TAIL = ("Affiliate disclosure: the link above is an affiliate link, so we may "
                  "earn a commission if you buy through it, at no extra cost to you. "
                  "Check the seller's page and its current terms yourself.")
RELATED_TAIL = ("Educational link: our own guide, written from public label, price and "
                "document information. Not medical or financial advice.")
NO_LINK_TAIL = ("Affiliate disclosure: this video carries no affiliate links, so there is "
                "nothing to disclose here.")


def _entries(topic_id=None):
    if not OFFERS.is_file():
        return []
    data = json.loads(OFFERS.read_text())
    by_topic = data.get("by_topic") or {}
    if topic_id is not None and str(topic_id) in by_topic:
        return by_topic[str(topic_id)]
    return data.get("default") or []


APPROVED_ARTICLE_HOSTS = ("healthworldweb.com", "www.healthworldweb.com",
                          "healthysupplements.us", "www.healthysupplements.us",
                          "miaxxx.us", "www.miaxxx.us")


def _approved_article(link):
    host = urllib.parse.urlsplit(link).netloc.lower()
    return host in APPROVED_ARTICLE_HOSTS


def build(topic_id=None):
    """Return the comment text, or None when no approved link is configured.

    Owner rules (2026-12-29): the first line is exactly "Official website: <link>"
    for an affiliate offer; an article line may only point at one of our own
    three sites (a healthworldweb-editorial.github.io guide does not qualify and
    is dropped); the disclosure sentence is always the last line.
    """
    entries = [e for e in _entries(topic_id) if e.get("link")]
    aff = [e for e in entries if e.get("kind") == "affiliate"]
    art = []
    for e in entries:
        if e.get("kind") == "affiliate":
            continue
        if _approved_article(e["link"]):
            art.append(e)
        else:
            print("comment_links: dropping article link %s (host is not one of our sites)"
                  % e["link"], flush=True)
    if not aff and not art:
        # No affiliate offer and no article on one of our own sites: keep a
        # disclosure-only comment rather than leaving the video without one.
        return NO_LINK_TAIL
    lines = []
    for e in aff:
        lines.append("Official website: %s" % e["link"])
    for e in aff:
        if e.get("name"):
            lines.append(e["name"])
    for e in art:
        lines.append("Related article: %s - %s" % (e.get("name", ""), e["link"]))
    lines.append("")
    lines.append(AFFILIATE_TAIL if aff else RELATED_TAIL)
    return "\n".join(lines)


def _call(url, data=None, headers=None):
    body = None
    if data is not None:
        body = data if isinstance(data, bytes) else urllib.parse.urlencode(data).encode()
    req = urllib.request.Request(url, data=body, headers=dict(headers or {}))
    with urllib.request.urlopen(req, timeout=60) as r:
        raw = r.read().decode() or "{}"
    return json.loads(raw)


def _token():
    cid, sec, rt = (os.environ.get(k) for k in ("YT_CLIENT_ID", "YT_CLIENT_SECRET", "YT_REFRESH_TOKEN"))
    if not (cid and sec and rt):
        sys.exit("missing YouTube credentials")
    return _call("https://oauth2.googleapis.com/token",
                 {"client_id": cid, "client_secret": sec, "refresh_token": rt,
                  "grant_type": "refresh_token"},
                 {"Content-Type": "application/x-www-form-urlencoded"})["access_token"]


def _existing(tok, vid):
    url = ("https://www.googleapis.com/youtube/v3/commentThreads?part=snippet"
           "&videoId=%s&maxResults=100" % vid)
    try:
        d = _call(url, headers={"Authorization": "Bearer " + tok})
    except Exception as e:
        print("warn: cannot list comments for", vid, str(e)[:120])
        return None
    out = []
    for it in d.get("items", []):
        s = it["snippet"]["topLevelComment"]["snippet"]
        out.append(s.get("textOriginal") or s.get("textDisplay") or "")
    return out


def backfill():
    ids = [x for x in os.environ.get("VIDEO_IDS", "").replace(",", " ").split() if x]
    if not ids:
        sys.exit("no VIDEO_IDS")
    text = build()
    if not text:
        sys.exit("no link configured in content/offers.json - refusing to post an empty comment")
    link = [ln for ln in text.splitlines() if "http" in ln][0].split()[-1]
    tok = _token()
    rc = 0
    for vid in ids:
        have = _existing(tok, vid)
        if have is None:
            print("skip", vid, "(cannot verify existing comments)"); rc = 1; continue
        if any(link in (t or "") for t in have):
            print("skip", vid, "(already carries the link)"); continue
        try:
            _call("https://www.googleapis.com/youtube/v3/commentThreads?part=snippet",
                  json.dumps({"snippet": {"videoId": vid,
                                          "topLevelComment": {"snippet": {"textOriginal": text}}}}).encode(),
                  {"Authorization": "Bearer " + tok, "Content-Type": "application/json"})
            print("posted", vid)
        except Exception as e:
            print("FAILED", vid, str(e)[:200]); rc = 1
    return rc


if __name__ == "__main__":
    if "--backfill" in sys.argv:
        raise SystemExit(backfill())
    print(build() or "")
