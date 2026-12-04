# yt-auto-video-label-literacy — Label Literacy Editorial (مشروع الأتوميشن [15])

Fully automatic beginner how-to YouTube channel **Label Literacy Editorial**. Runs forever on GitHub Actions with its own credentials, no Instinct or local machine needed. To stop it, disable the workflow or delete the repo.

## How it works
- `.github/workflows/daily.yml`: cron at the slot times (UTC 09:30,15:30,21:30) + manual dispatch.
- `content/topics.json`: 30 ordered topics plus the channel rules line. `make_video.py` takes the next `pending` topic, marks it `used` and appends `content/used.log`, commits and pushes BEFORE rendering (push failure aborts the run, so a topic can never repeat).
- Script via Gemini (own AI Studio project), voice via Gemini TTS, footage via Pixabay with committed fallback clips, upload via YouTube Data API with `publishAt` (schedule-ahead, buffer `BUFFER_DAYS` days, default 3).
- Cadence: `content/config.json` sets `start_date`; for the first 3 days only the first slot is used (1 video/day), after that all 3 slots (3 videos/day).
- No affiliate links, no comments, no Shorts. Each video is backed up as a GitHub release `v-<videoId>` (video.mp4, thumb.jpg, spec.json) for the nightly TeraBox sweep.
- When all topics are used the run exits quietly ("topics exhausted").

## Secrets (Settings > Secrets > Actions)
`GEMINI_API_KEY` (own AI Studio project), `PIXABAY_API_KEY`, `YT_CLIENT_ID`, `YT_CLIENT_SECRET`, `YT_REFRESH_TOKEN` (OAuth refresh token for this brand channel). Variables: `PRIVACY=public`, `SCHEDULE_AHEAD=1`, `BUFFER_DAYS=3`.
