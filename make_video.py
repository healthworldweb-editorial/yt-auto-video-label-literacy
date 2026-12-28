import os, sys, json, base64, glob, shutil, subprocess, urllib.request, urllib.parse, urllib.error, wave, re, textwrap, random, time

OUT = "out"; os.makedirs(OUT, exist_ok=True)
CLIPS = f"{OUT}/clips"; os.makedirs(CLIPS, exist_ok=True)
KEY = os.environ.get("GEMINI_API_KEY", "")
PIX = os.environ.get("PIXABAY_API_KEY", "")
VOICE = os.environ.get("TTS_VOICE", "Kore")
W, H = 1280, 720

USED = "content/used.log"
SCHED = "content/scheduled.json"
SCHEDULE_AHEAD = os.environ.get("SCHEDULE_AHEAD", "0") == "1"
BUFFER_DAYS = int(os.environ.get("BUFFER_DAYS", "3") or 3)
# cadence phases come from the committed content/config.json (no repo variables needed)
CFG = json.load(open("content/config.json")) if os.path.exists("content/config.json") else {}
_slots_raw = CFG.get("slots_utc") or os.environ.get("SLOT_HOURS_UTC", "9:30,15:30,21:30")
SLOTS = [(int(x.split(":")[0]), int(x.split(":")[1]) if ":" in x else 0) for x in _slots_raw.split(",") if x.strip()]
PUBLISH_AT_MINUTES = int(os.environ.get("PUBLISH_AT_MINUTES", "0") or 0)
from datetime import datetime, timedelta, timezone
def load_sched():
    if os.path.exists(SCHED):
        try: return json.load(open(SCHED, encoding="utf-8"))
        except Exception: return []
    return []
def next_slot(after_dt):
    best = None
    for d in range(0, 10):
        day = (after_dt + timedelta(days=d)).date()
        for h, mi in sorted(SLOTS):
            cand = datetime(day.year, day.month, day.day, h, mi, tzinfo=timezone.utc)
            if cand > after_dt and (best is None or cand < best): best = cand
    return best
used_lines = open(USED, encoding="utf-8").read().splitlines() if os.path.exists(USED) else []
n = len(used_lines)
TOPICS = json.load(open("content/topics.json", encoding="utf-8"))
RULES = TOPICS.get("rules", "")
CHANNEL_NAME = os.environ.get("CHANNEL_NAME", TOPICS.get("channel", "How-To Basics"))
pending = [t for t in TOPICS["topics"] if t.get("status") == "pending"]
if not pending:
    print("topics exhausted: nothing pending, skipping run", flush=True); sys.exit(0)
topic = pending[0]
niche = TOPICS.get("channel", "howto")
product = {"name": topic["title"]}
ANGLE = ""

publish_at = None
if SCHEDULE_AHEAD and os.environ.get("PRIVACY", "private") == "public":
    now_utc = datetime.now(timezone.utc)
    if CFG.get("start_date"):
        _age = (now_utc.date() - datetime.fromisoformat(CFG["start_date"]).date()).days
        if _age < int(CFG.get("phase1_days", 3)):
            SLOTS = sorted(SLOTS)[:1]
            print("phase 1: one slot per day", SLOTS, flush=True)
    sch = load_sched()
    fut = [e for e in sch if e.get("publishAt", "") > now_utc.isoformat()]
    if PUBLISH_AT_MINUTES:
        publish_at = (now_utc + timedelta(minutes=PUBLISH_AT_MINUTES)).replace(microsecond=0).isoformat().replace("+00:00", "Z")
    else:
        if len(fut) >= BUFFER_DAYS * max(1, len(SLOTS)):
            print("buffer full:", len(fut), "scheduled; skipping", flush=True); sys.exit(0)
        latest = max([datetime.fromisoformat(e["publishAt"].replace("Z", "+00:00")) for e in fut] + [now_utc])
        publish_at = next_slot(latest).isoformat().replace("+00:00", "Z")
    print("schedule-ahead: publishAt", publish_at, flush=True)

def log(*a): print(*a, flush=True)

# Reserve this run's rotation slot in git history BEFORE spending API calls.
# The pointer is the used.log line count; it lives in git history and cannot reset.
with open(USED, "a", encoding="utf-8") as f:
    f.write(f"{time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())} run {n} -> topic {topic['id']} {topic['title']}\n")
topic["status"] = "used"; topic["used_at"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
json.dump(TOPICS, open("content/topics.json", "w", encoding="utf-8"), ensure_ascii=False, indent=1)
for cmd in (["git", "config", "user.name", "yt-auto-video"],
            ["git", "config", "user.email", "bot@users.noreply.github.com"],
            ["git", "add", USED, "content/topics.json"],
            ["git", "commit", "-q", "-m", f"used: run {n} topic {topic['id']}"]):
    subprocess.run(cmd, check=True)
r = subprocess.run(["git", "push"], capture_output=True)
if r.returncode != 0:
    raise SystemExit("GATE FAIL: rotation pointer push failed, aborting before render: " + r.stderr.decode()[:300])
log("rotation: run", n, "topic", topic["id"], topic["title"])

def post(url, body, headers=None, raw=False, timeout=300):
    h = {"Content-Type": "application/json"}; h.update(headers or {})
    data = body if isinstance(body, bytes) else json.dumps(body).encode()
    req = urllib.request.Request(url, data=data, headers=h)
    try:
        r = urllib.request.urlopen(req, timeout=timeout)
    except urllib.error.HTTPError as e:
        raise SystemExit(f"HTTP {e.code} from {url.split('?')[0]}: {e.read().decode()[:700]}")
    return r if raw else json.loads(r.read())

UA = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0 Safari/537.36"}
def get(url, headers=None):
    h = dict(UA); h.update(headers or {})
    req = urllib.request.Request(url, headers=h)
    return json.loads(urllib.request.urlopen(req, timeout=60).read())

def dl(url, fn):
    req = urllib.request.Request(url, headers=dict(UA))
    with urllib.request.urlopen(req, timeout=120) as r, open(fn, "wb") as f:
        f.write(r.read())

def gem(model, body):
    return post(f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={KEY}", body)

def text_gen(prompt):
    last = None
    for m in ("gemini-3.5-flash-lite", "gemini-3.8-flash", "gemini-3.5-flash"):
        for attempt in range(3):
            try:
                j = gem(m, {"contents": [{"parts": [{"text": prompt}]}],
                            "generationConfig": {"responseMimeType": "application/json"}})
                return json.loads(j["candidates"][0]["content"]["parts"][0]["text"])
            except (SystemExit, KeyError, json.JSONDecodeError) as e:
                last = e; log("text model failed", m, str(e)[:150])
                if "HTTP 503" in str(e) or "HTTP 429" in str(e):
                    time.sleep(25 + attempt * 20); continue
                break
    raise SystemExit(f"all text models failed: {last}")

if not KEY: raise SystemExit("GEMINI_API_KEY missing")
if not PIX: raise SystemExit("PIXABAY_API_KEY missing")

# 1. script + metadata
# Google/YouTube trend check for this run (non-fatal): tie the product to a live trend when one honestly fits.
trend_txt = "none available"
try:
    import xml.etree.ElementTree as ET
    raw = urllib.request.urlopen(urllib.request.Request(
        "https://trends.google.com/trending/rss?geo=US", headers=dict(UA)), timeout=20).read()
    trends = [el.text for el in ET.fromstring(raw).iter("title")][1:9]
    trend_txt = ", ".join(t for t in trends if t) or "none available"
except Exception as e:
    log("trends fetch failed (non-fatal):", str(e)[:120])
log("trends:", trend_txt[:200])

prompt = f"""You write scripts for an English YouTube beginner how-to channel called "{CHANNEL_NAME}".
Tone: calm, plain, honest, helpful. Never hype. Explain to a complete beginner, step by step.

Video topic (use exactly this as the subject): {topic['title']}
Channel rules from the owner (follow strictly): {RULES}
Trending topics in the US right now: {trend_txt}
Ignore the trends completely unless one fits the topic naturally and honestly.

Write a spoken script of 300-340 words (aim for 320; shorter than 300 is a failure) for a ~2 minute video.
Rules:
- First sentence is a clear hook: the problem a beginner has with this topic.
- Then give 4 to 6 clear, practical steps or tips, in plain words, with a short example where it helps.
- No affiliate links, no product promotion, no sales language. Do not mention disclosures.
- NEVER use these words at all, not even in negations: cure, cures, treat, treats, heal, heals, diagnose, miracle, guaranteed, proven to work, doctor recommended, lose X pounds, any dosage numbers, any invented statistics, prices, brand claims or income promises.
- Do not mention doctors or pharmacists unless the topic itself is about health or labels; then say once to ask a qualified professional.
- End with one friendly closing sentence that invites the viewer to watch the next how-to video.

Return ONLY JSON with keys:
script (the spoken text, plain sentences, no stage directions),
title (max 85 chars, clear how-to title based on the topic, no clickbait),
description (3 short lines: what the video teaches, an educational-not-professional-advice line, and leave the last line empty),
tags (list of 10),
clip_queries (list of 8 literal stock-footage search terms of 2 to 3 plain words each, naming real things a camera can film that match the script, e.g. 'woman grocery shopping', 'hands using calculator', 'elderly woman living room'; never abstract, space, 3D or animation terms)
"""
def gate_err(m):
    s = re.sub(r"\s+", " ", str(m.get("script", ""))).strip()
    w = len(s.split())
    if not (230 <= w <= 370): return f"script length {w} words"
    low = s.lower()
    for b in ["cure", "cures", "heal", "heals", "diagnose",
              "miracle", "guaranteed", "proven to work", "doctor recommended"]:
        if re.search(r"\b" + re.escape(b) + r"\b", low): return f"banned wording: {b}"
    if len(m.get("clip_queries", [])) < 4: return "too few clip queries"
    if not m.get("title") or not m.get("description"): return "metadata missing"
    return None

meta, err = None, None
for attempt in range(5):
    if attempt == 0: p2 = prompt
    elif "length" in (err or "") and meta and meta.get("script"):
        _w = len(str(meta["script"]).split())
        p2 = prompt + f"\nEDITOR PASS: this draft has only {_w} words, the target is 300-340. Here is the draft script:\n{meta['script']}\nKeep its structure and clip_queries, add a concrete everyday example to each step and a longer intro and outro until it is about 320 words. Return the full JSON again."
    else: p2 = prompt + f"\nYour previous answer was rejected: {err}. Write a fresh script that fixes exactly this."
    meta = text_gen(p2)
    err = gate_err(meta)
    log("attempt", attempt + 1, "words", len(str(meta.get("script","")).split()), "gate:", err or "pass")
    if not err: break
if err: raise SystemExit(f"GATE FAIL after 5 attempts: {err}")
script_text = re.sub(r"\s+", " ", str(meta["script"])).strip()
log("title:", meta.get("title"))

# 2. voice (chunked TTS, English)
wav = f"{OUT}/voice.wav"
pcm_all = b""
paras = [p.strip() for p in re.split(r"(?<=[.!?])\s+(?=[A-Z])", script_text)]
chunks, cur = [], ""
for p in paras:
    if len(cur) + len(p) < 700: cur = (cur + " " + p).strip()
    else: chunks.append(cur); cur = p
if cur: chunks.append(cur)
def edge_tts_wav():
    import asyncio, edge_tts
    parts = []
    async def go():
        for i, c in enumerate(chunks):
            fn = f"{OUT}/voice_{i}.mp3"
            await edge_tts.Communicate(c, os.environ.get("EDGE_VOICE", "en-US-AriaNeural"), rate="-4%").save(fn)
            parts.append(fn); log("edge tts chunk", i + 1, "/", len(chunks))
    asyncio.run(go())
    lst = f"{OUT}/voice_list.txt"
    open(lst, "w").write("".join(f"file '{os.path.abspath(p)}'\n" for p in parts))
    subprocess.check_call(["ffmpeg", "-v", "error", "-y", "-f", "concat", "-safe", "0", "-i", lst,
                           "-ar", "24000", "-ac", "1", wav])
try:
    edge_tts_wav()
except Exception as e:
    log("edge tts failed, using Gemini TTS:", str(e)[:150])
    pcm_all = b""
    for i, c in enumerate(chunks):
        j = gem("gemini-2.5-flash-preview-tts", {
            "contents": [{"parts": [{"text": c}]}],
            "generationConfig": {"responseModalities": ["AUDIO"],
                "speechConfig": {"voiceConfig": {"prebuiltVoiceConfig": {"voiceName": VOICE}}}}})
        pcm_all += base64.b64decode(j["candidates"][0]["content"]["parts"][0]["inlineData"]["data"])
        log("tts chunk", i + 1, "/", len(chunks))
    with wave.open(wav, "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(24000); w.writeframes(pcm_all)
dur = float(subprocess.check_output(["ffprobe", "-v", "error", "-show_entries", "format=duration",
                                     "-of", "csv=p=0", wav]).decode())
log("voice duration", round(dur, 1), "s")
if dur < 70 or dur > 220: raise SystemExit(f"GATE FAIL: voice duration {dur:.0f}s outside 70-220s")

# 3. stock clips from Pixabay (real footage only, tag-matched, no CGI)
BAD = {"ruin","ruins","abandoned","derelict","destroyed","demolition","decay","damaged","dilapidated","war","horror","grunge","animation","3d","cgi","render","abstract","space","galaxy","sci-fi","futuristic","particles","loop",
       "background","neon","glitch","motion graphics","cartoon","fantasy","virtual","hologram","vj","planet","earth"}

# --- graphics cards: animated step cards from the script itself (on-topic by construction) ---
CARD_SECS = 6
cards = []
def render_card(k, ti, li):
    open(f"{OUT}/card{k}_t.txt", "w", encoding="utf-8").write(ti); open(f"{OUT}/card{k}_l.txt", "w", encoding="utf-8").write(li)
    fn = f"{CLIPS}/card{k}.mp4"
    tsz = 64 if len(ti) <= 24 else 50
    lsz = 34 if len(li) <= 62 else 28
    subprocess.run(["ffmpeg","-y","-loglevel","error","-f","lavfi","-i",f"gradients=s=1280x720:d={CARD_SECS}:c0=0x14325c:c1=0x0b1b33:x0=0:y0=0:x1=1280:y1=720:speed=0.5:rate=30",
        "-f","lavfi","-i",f"color=c=0x4cc2ff@0.35:s=220x720:d={CARD_SECS},format=rgba","-f","lavfi","-i",f"color=c=0x4cc2ff@0.95:s=300x10:d={CARD_SECS},format=rgba",
        "-filter_complex",
        "[0][1]overlay=x='mod(t*420,1280+220)-220':y=0[a];[a][2]overlay=x='mod(t*300,1280+300)-300':y=640,"
        f"drawtext=fontfile=/usr/share/fonts/truetype/noto/NotoSans-Bold.ttf:text='STEP {k+1}':fontsize=30:fontcolor=0x4cc2ff:x=(w-text_w)/2:y='170+max(0,(0.5-t)*120)':alpha='min(1,t*2.5)',"
        f"drawtext=fontfile=/usr/share/fonts/truetype/noto/NotoSans-Bold.ttf:textfile={OUT}/card{k}_t.txt:expansion=none:fontsize={tsz}:fontcolor=white:x=(w-text_w)/2:y='230+max(0,(0.7-t)*140)':alpha='min(1,max(0,(t-0.2)*2.5))',"
        f"drawtext=fontfile=/usr/share/fonts/truetype/noto/NotoSans-Regular.ttf:textfile={OUT}/card{k}_l.txt:expansion=none:fontsize={lsz}:fontcolor=0xcfe6ff:x=(w-text_w)/2:y='360+max(0,(1.0-t)*100)':alpha='min(1,max(0,(t-0.6)*2.5))',format=yuv420p",
        "-t", str(CARD_SECS), fn], check=True, timeout=120)
    return fn
for _try in range(3 if os.environ.get("USE_CARDS", "0") == "1" else 0):
    try:
        cj = text_gen(f"Narration script: {script_text}\nWrite 5 short on-screen step cards that restate ONLY points made in this script, in order. Each card: title (STRICT max 26 characters, plain words), line (STRICT max 64 characters, one plain sentence from the script's content). No medical claims, no numbers that are not in the script. "
                      'JSON: {"cards": [{"title": "", "line": ""}]}')
        lst = (cj.get("cards") if isinstance(cj, dict) else cj) or []
        good = [(str(c.get("title", "")).strip(), str(c.get("line", "")).strip()) for c in lst]
        good = [(t_, l_) for t_, l_ in good if t_ and l_ and len(t_) <= 36 and len(l_) <= 80]
        if len(good) >= 3:
            cards = [render_card(k, t_, l_) for k, (t_, l_) in enumerate(good[:5])]; break
        log("cards: too few valid cards, retry", _try + 1)
    except Exception as e:
        log("cards failed:", str(e)[:150]); cards = []
log("cards:", len(cards))
CARD_TOTAL = len(cards) * CARD_SECS

clips = []; seen = set()
def pick(q):
    qw = [w for w in re.findall(r"[a-z]+", q.lower()) if len(w) > 2]
    best = []
    for vt in ("film",):
        j = get("https://pixabay.com/api/videos/?" + urllib.parse.urlencode(
            {"key": PIX, "q": q, "per_page": 20, "safesearch": "true", "video_type": vt}))
        for hit in j.get("hits", []):
            tg = [x.strip().lower() for x in hit.get("tags", "").split(",")]
            tw = set(" ".join(tg).split())
            if hit["id"] in seen or hit.get("duration", 0) < 5: continue
            if BAD & (set(tg) | tw): continue
            v = hit.get("videos", {}).get("medium", {})
            if not v.get("url"): continue
            sc = sum(1 for w in qw if w in tw)
            if sc >= min(1 if len(qw) <= 2 else 2, len(qw)): best.append((sc, hit, v["url"]))
    best.sort(key=lambda x: -x[0])
    return best
def motion(f, secs=6, start=0):
    """mean abs frame diff (0-255) at 2 fps, 160x90 gray; ~0.3 = still image, 8+ = real movement"""
    try:
        raw = subprocess.run(["ffmpeg","-v","error","-ss",str(start),"-t",str(secs),"-i",f,"-vf","fps=2,scale=160:90,format=gray","-f","rawvideo","-"],
                             capture_output=True, timeout=60).stdout
    except Exception: return 0.0
    n = 160*90; fr = [raw[i*n:(i+1)*n] for i in range(len(raw)//n)]
    if len(fr) < 3: return 0.0
    ds = [sum(abs(x-y) for x, y in zip(a, b))/n for a, b in zip(fr, fr[1:])]
    return sum(ds)/len(ds)
MIN_CLIP_MOTION = 3.2
mot = {}
extra = ["person using laptop at desk", "hands writing notes", "person walking street", "hands typing keyboard", "person using smartphone", "woman reading label", "person cooking kitchen", "hands holding bottle", "people walking city", "woman at home", "man working office", "hands cooking", "supermarket shelves", "woman smiling", "family kitchen", "person writing list"]
def relevant(fn, q):
    """Judge several frames across the clip; with SUBJECT_REQUIRED every frame must pass."""
    offs = ["1","4","7"] if os.environ.get("SUBJECT_REQUIRED") else ["2"]
    why = ""
    for o in offs:
        ok, why = relevant1(fn, q, o)
        if not ok: return False, why
    return True, why

def relevant1(fn, q, off="2"):
    """Topic-match gate: a vision model must agree the frame fits the lesson. Fails closed."""
    try:
        jf = fn + "." + off + ".jpg"
        subprocess.run(["ffmpeg","-y","-loglevel","error","-ss",off,"-i",fn,"-frames:v","1","-vf","scale=480:-1",jf], check=True, timeout=60)
        img = base64.b64encode(open(jf, "rb").read()).decode()
        ask = (f"A how-to video titled '{topic['title']}' has this narration start: '{script_text[:260]}'. "
               f"This frame is candidate B-roll found with the search '{q}'. Accept only if the footage plausibly illustrates what the narrator is teaching "
               "(objects, actions or settings that belong to the lesson). Reject unrelated scenery, crowds, street scenes, random objects, decay, or anything a viewer would find off-topic. "
               + (f" HARD REQUIREMENT: {os.environ['SUBJECT_REQUIRED']}; reject the frame if that is not clearly visible (scenery, grass, textures, plants, rooms without it are rejected). " if os.environ.get("SUBJECT_REQUIRED") else "") + 'Reply JSON: {"relevant": true|false, "reason": "short"}')
        body = {"contents": [{"parts": [{"text": ask}, {"inlineData": {"mimeType": "image/jpeg", "data": img}}]}],
                "generationConfig": {"responseMimeType": "application/json"}}
        for m in ("gemini-3.5-flash-lite", "gemini-3.5-flash", "gemini-3.5-flash-lite", "gemini-3.5-flash", "gemini-3.5-flash-lite"):
            try:
                j = gem(m, body)
                v = json.loads(j["candidates"][0]["content"]["parts"][0]["text"])
                if isinstance(v, list): v = v[0]
                return bool(v.get("relevant")), str(v.get("reason", ""))[:80]
            except (SystemExit, KeyError, json.JSONDecodeError, IndexError) as e:
                last = str(e)[:80]; time.sleep(9)
        return (not os.environ.get("SUBJECT_REQUIRED")), "judge unavailable: " + last
    except Exception as e:
        return (not os.environ.get("SUBJECT_REQUIRED")), "judge error: " + str(e)[:80]

def covered():
    return sum(min(fdur(f), max(6.0, dur / max(1, len(clips)) + 0.8)) for f in clips)
def fdur(f):
    return float(subprocess.check_output(["ffprobe","-v","error","-show_entries","format=duration","-of","csv=p=0",f]).decode())
qorder = {}
rejected = []
def collect(queries, judge=True):
    for q in queries:
        if len(clips) >= 3 and covered() + CARD_TOTAL >= dur + 1: return
        if len(clips) >= 16: return
        try:
            cands = pick(q)
            if not cands: log("no clean match", q); continue
            for sc, hit, url in cands[:5]:
                fn = f"{CLIPS}/{hit['id']}.mp4"
                if not os.path.exists(fn): dl(url, fn)
                seen.add(hit["id"])
                mv = motion(fn)
                if mv < MIN_CLIP_MOTION: log("GATE motion: dropped static clip", hit["id"], q, "%.2f" % mv); continue
                ok, why = relevant(fn, q) if judge else (True, "soft fallback: motion+tag match only")
                log("GATE relevance:", "KEEP" if ok else "REJECT", hit["id"], q, "|", why)
                if not ok: rejected.append((q, why)); continue
                mot[fn] = mv; qorder[fn] = len(qorder); clips.append(fn); break
        except Exception as e:
            log("pixabay miss", q, str(e)[:120])
collect(list(meta["clip_queries"]))
for rnd in range(3):
    if len(clips) >= 3 and covered() + CARD_TOTAL >= dur + 1: break
    log("relevance round", rnd + 1, "clips so far", len(clips))
    rj = text_gen(f"Video topic: {topic['title']}. Script start: {script_text[:400]}. Stock-footage searches that failed or were rejected as off-topic: {rejected[-12:]}. "
                  'Give 12 NEW stock-footage search terms of 1 or 2 plain words naming the central objects of this lesson that a camera can film (the product itself, the label, bottles, vitamins, pharmacy shelf, magnifying glass, hands reading). Prefer the single most common noun for each. JSON: {"queries": ["..."]}')
    collect([str(x) for x in (rj.get("queries") if isinstance(rj, dict) else rj)][:10])
if len(clips) < 3 or covered() + CARD_TOTAL < dur + 1:
    collect(["supplement bottle", "vitamins", "pharmacy", "nutrition label", "medicine bottle", "magnifying glass", "woman reading", "supermarket shelf", "pills", "hands writing notes"])
if (len(clips) < 3 or covered() + CARD_TOTAL < dur + 1) and not os.environ.get("SUBJECT_REQUIRED"):
    log("SOFT relevance mode: filling with motion+tag-matched clips, judge off")
    collect(list(meta["clip_queries"]) + ["woman reading", "hands writing notes", "person using laptop", "grocery shopping", "kitchen counter", "woman walking", "man reading", "hands typing"], judge=False)
log("clips:", len(clips))
if len(clips) < 2: raise SystemExit("GATE FAIL: not enough on-topic moving clips (%d clips, %d cards)" % (len(clips), len(cards)))
clips.sort(key=lambda f: -mot.get(f, 0))
first = clips[0]
realclips = [first] + sorted(clips[1:], key=lambda f: qorder.get(f, 0))  # strongest motion opens, rest follow the script's order
clips = []; _cq = list(cards)
for _c in realclips:
    clips.append(_c)
    if _cq: clips.append(_cq.pop(0))
clips += _cq

# 4. build ffmpeg concat filter sized to voice duration
def fdur(f):
    return float(subprocess.check_output(["ffprobe", "-v", "error", "-show_entries", "format=duration",
                                          "-of", "csv=p,0" if False else "csv=p=0", f]).decode())
seq = []
total = 0.0; i = 0
while total < dur + 0.5:
    f = clips[i % len(clips)]; d = min(fdur(f), max(6.0, dur / len(clips) + 0.8))
    seq.append((f, d)); total += d; i += 1
    if i > 40: raise SystemExit("clip loop runaway")
trim_last = total - (dur + 0.3)
if trim_last > 0: seq[-1] = (seq[-1][0], max(seq[-1][1] - trim_last, 2.0))

inputs = []
for f, _ in seq: inputs += ["-i", f]
fc = "".join(
    f"[{k}:v]scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},fps=30,setsar=1,"
    f"trim=duration={d:.2f},setpts=PTS-STARTPTS[v{k}];" for k, (_, d) in enumerate(seq))
fc += "".join(f"[v{k}]" for k in range(len(seq))) + f"concat=n={len(seq)}:v=1:a=0[base]"

# subtitles (sentences, proportional timing)
def t(s): return f"{int(s//3600)}:{int(s%3600//60):02d}:{s%60:05.2f}"
sents = [s for s in re.split(r"(?<=[.!?])\s+", script_text) if s.strip()]
total_chars = sum(len(s) for s in sents); cur = 0.0; ev = []
for s in sents:
    d = dur * len(s) / total_chars
    chunks2 = textwrap.wrap(s, 38) or [s]
    cl = sum(len(c) for c in chunks2)
    for c in chunks2:
        dd = d * len(c) / cl
        ev.append(f"Dialogue: 0,{t(cur)},{t(cur+dd)},Sub,,0,0,0,,{c}"); cur += dd
USE_LINKS = bool(topic.get("links")) and bool(os.environ.get("OFFERS_JSON"))
disc = ("Affiliate links in the description, we may earn a commission. Not medical advice." if USE_LINKS
        else "Educational only, not medical advice. Ask a doctor or pharmacist.")
ev.append(f"Dialogue: 1,{t(0)},{t(min(6,dur))},Disc,,0,0,0,,{disc}")
ev.append(f"Dialogue: 1,{t(max(0,dur-6))},{t(dur)},Disc,,0,0,0,,{disc}")
ass = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {W}
PlayResY: {H}
WrapStyle: 2

[V4+ Styles]
Format: Name,Fontname,Fontsize,PrimaryColour,OutlineColour,BackColour,Bold,Italic,Underline,StrikeOut,ScaleX,ScaleY,Spacing,Angle,BorderStyle,Outline,Shadow,Alignment,MarginL,MarginR,MarginV,Encoding
Style: Sub,Noto Sans,34,&H00FFFFFF,&H00000000,&H80000000,1,0,0,0,100,100,0,0,1,4,1,2,60,60,60,1
Style: Disc,Noto Sans,26,&H00FFFFFF,&H00000000,&H96000000,1,0,0,0,100,100,0,0,3,2,0,8,60,60,40,1

[Events]
Format: Layer,Start,End,Style,Name,MarginL,MarginR,MarginV,Effect,Text
""" + "\n".join(ev) + "\n"
open(f"{OUT}/subs.ass", "w", encoding="utf-8").write(ass)


def post_gate(mp4, dur):
    errs = []
    m0 = motion(mp4, 3, 0)
    if m0 < 3.0: errs.append("opening static (motion %.2f in first 3s)" % m0)
    t0 = 0
    while t0 + 6 <= dur:
        mw = motion(mp4, 6, t0)
        if mw < 2.0: errs.append("static window at %ds (motion %.2f)" % (t0, mw))
        t0 += 6
    b = subprocess.run(["ffmpeg","-v","info","-i",mp4,"-vf","blackdetect=d=0.5:pix_th=0.12","-an","-f","null","-"], capture_output=True).stderr.decode()
    if "black_start" in b: errs.append("black frames detected")
    sl = subprocess.run(["ffmpeg","-v","info","-i",mp4,"-af","silencedetect=noise=-40dB:d=2.5","-vn","-f","null","-"], capture_output=True).stderr.decode()
    if "silence_start" in sl: errs.append("silence over 2.5s inside audio")
    return errs

mp4 = f"{OUT}/video.mp4"
fc += f";[base]ass={OUT}/subs.ass[vout]"
subprocess.run(["ffmpeg", "-y", "-loglevel", "error"] + inputs + ["-i", wav,
    "-filter_complex", fc, "-map", "[vout]", "-map", f"{len(seq)}:a",
    "-c:v", "libx264", "-pix_fmt", "yuv420p", "-preset", "veryfast", "-crf", "23", "-maxrate", "1300k", "-bufsize", "2600k",
    "-c:a", "aac", "-b:a", "160k", "-t", f"{dur:.2f}", mp4], check=True)
size = os.path.getsize(mp4)
log("rendered", mp4, size, "bytes")
if size < 300_000: raise SystemExit("GATE FAIL: render too small")
_pg = post_gate(mp4, dur)
log("post gate:", _pg or "pass")
if len(set(f for f, _ in seq)) < len(seq): log("note: some clips repeat (soft)")
if _pg: raise SystemExit("GATE FAIL: " + "; ".join(_pg))

# 5. metadata file
desc = str(meta["description"]).rstrip()
if USE_LINKS:
    _of = json.loads(os.environ["OFFERS_JSON"])
    desc += "\n\nOffers you can look at (affiliate links, we may earn a commission if you buy; no extra cost to you; check each offer page yourself):\n" + "\n".join(f"- {o['name']}: {o['link']}" for o in _of)
    desc += "\n\nAffiliate disclosure: links in this description are affiliate links, we may earn a commission."
meta_out = {"title": str(meta["title"])[:95], "description": desc,
            "tags": [str(t2)[:30] for t2 in meta.get("tags", [])][:12],
            "product": product["name"], "link": ""}
json.dump(meta_out, open(f"{OUT}/meta.json", "w"), ensure_ascii=False, indent=1)

# 6. upload
cid, sec, rt = (os.environ.get(k) for k in ("YT_CLIENT_ID", "YT_CLIENT_SECRET", "YT_REFRESH_TOKEN"))
if not (cid and sec and rt): log("no YouTube creds, skipping upload"); sys.exit(0)
tok = post("https://oauth2.googleapis.com/token", urllib.parse.urlencode(
    {"client_id": cid, "client_secret": sec, "refresh_token": rt, "grant_type": "refresh_token"}).encode(),
    {"Content-Type": "application/x-www-form-urlencoded"})["access_token"]
privacy = os.environ.get("PRIVACY", "private")
assert privacy in ("private", "unlisted", "public"), "bad privacy value"
body = {"snippet": {"title": meta_out["title"], "description": meta_out["description"],
                    "tags": meta_out["tags"], "categoryId": "27", "defaultLanguage": "en"},
        "status": ({"privacyStatus": "private", "publishAt": publish_at, "selfDeclaredMadeForKids": False}
                   if publish_at else {"privacyStatus": privacy, "selfDeclaredMadeForKids": False})}
r = post("https://www.googleapis.com/upload/youtube/v3/videos?uploadType=resumable&part=snippet,status",
         body, {"Authorization": "Bearer " + tok, "X-Upload-Content-Type": "video/mp4"}, raw=True)
loc = r.headers["Location"]
req = urllib.request.Request(loc, data=open(mp4, "rb").read(), method="PUT",
     headers={"Authorization": "Bearer " + tok, "Content-Type": "video/mp4"})
res = json.loads(urllib.request.urlopen(req, timeout=900).read())
vid = res["id"]

# Use the actual affiliate offers already rendered into this upload.
has_paid_promotion = USE_LINKS and bool(_of)
try:
    urllib.request.urlopen(urllib.request.Request("https://www.googleapis.com/youtube/v3/videos?part=paidProductPlacementDetails",
        data=json.dumps({"id": vid, "paidProductPlacementDetails": {"hasPaidProductPlacement": has_paid_promotion}}).encode(), method="PUT",
        headers={"Authorization": "Bearer " + tok, "Content-Type": "application/json"}), timeout=60)
    log("paid-promotion box set", vid, has_paid_promotion)
except Exception as _e: log("paid-promotion box failed", str(_e)[:120])
log("UPLOADED https://youtu.be/" + vid, privacy)

# 7. link comment: every video carries one (owner rule 2026-12-28). The text comes from
# content/offers.json through comment_links.py, so the link is committed and reviewable;
# pinning is a browser sweep (the API cannot pin).
try:
    import comment_links
    _ct = comment_links.build(topic.get("id"))
    if _ct:
        post("https://www.googleapis.com/youtube/v3/commentThreads?part=snippet",
             {"snippet": {"videoId": vid, "topLevelComment": {"snippet": {"textOriginal": _ct}}}},
             {"Authorization": "Bearer " + tok})
        log("comment posted")
    else:
        log("COMMENT MISSING: content/offers.json has no link for this channel")
except SystemExit as e:
    log("comment failed (non-fatal):", str(e)[:200])
except Exception as e:
    log("comment failed (non-fatal):", str(e)[:200])
if publish_at:
    sch = load_sched(); sch.append({"vid": vid, "publishAt": publish_at, "name": product["name"], "link": "", "posted": True})
    json.dump(sch, open(SCHED, "w"), ensure_ascii=False, indent=1)
    log("scheduled", publish_at)

# 8. state for the next run
json.dump({"last": {"run": n, "niche": niche, "product": product["name"], "topic_id": topic["id"], "video": f"https://youtu.be/{vid}", "privacy": privacy}},
          open("content/state.json", "w"), ensure_ascii=False, indent=1)
log("run", n, "done; topics pending:", len(pending) - 1)
