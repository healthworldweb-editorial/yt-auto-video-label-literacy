"""Keeps the topic queue full: when fewer than MIN_PENDING pending topics remain, asks Gemini for new how-to titles
and appends only those that are not near-duplicates of any existing title (used or pending). Non-fatal."""
import json, os, re, difflib, urllib.request, time
P = "content/topics.json"; MIN_PENDING = 30; ADD = 12
d = json.load(open(P)); T = d["topics"]
pending = [t for t in T if t.get("status") == "pending"]
if len(pending) >= MIN_PENDING: print("topics ok:", len(pending), "pending"); raise SystemExit(0)
norm = lambda s: re.sub(r"[^a-z0-9 ]", "", s.lower())
have = [norm(t["title"]) for t in T]
key = os.environ["GEMINI_API_KEY"]
ask = (f"Channel rules: {d.get('rules','')}\nExisting video titles (never repeat or rephrase any of them):\n- " + "\n- ".join(t["title"] for t in T) +
       f"\nWrite {ADD+6} NEW beginner how-to video titles for this channel. Each is a plain question or 'How to ...' title under 80 characters, specific, different from every existing title and from each other. "
       'Return JSON: {"titles": ["..."]}')
new = []
for m in ("gemini-3.5-flash-lite", "gemini-3.5-flash"):
    for a in range(3):
        try:
            body = json.dumps({"contents": [{"parts": [{"text": ask}]}], "generationConfig": {"responseMimeType": "application/json", "temperature": 1.0}}).encode()
            r = json.load(urllib.request.urlopen(urllib.request.Request(f"https://generativelanguage.googleapis.com/v1beta/models/{m}:generateContent?key={key}", body, {"Content-Type": "application/json"}), timeout=90))
            v = json.loads(r["candidates"][0]["content"]["parts"][0]["text"]); new = v["titles"] if isinstance(v, dict) else v; break
        except Exception as e:
            print("topic gen retry", m, str(e)[:100]); time.sleep(10)
    if new: break
nid = max(t["id"] for t in T) + 1; links = T[-1].get("links", False); added = 0
for ti in new:
    ti = str(ti).strip()
    if not ti or len(ti) > 90: continue
    n = norm(ti)
    if any(difflib.SequenceMatcher(None, n, h).ratio() > 0.78 for h in have): print("dup skipped:", ti); continue
    T.append({"id": nid, "title": ti, "status": "pending", "links": links}); have.append(n); nid += 1; added += 1
    if added >= ADD: break
json.dump(d, open(P, "w"), indent=2, ensure_ascii=False); print("added", added, "topics")
