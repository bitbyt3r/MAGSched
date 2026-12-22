import os

time_loop = os.environ.get("TIME_LOOP", "false").lower() == "true"
# Seconds added to the clock before the TIME_LOOP calculation: jump the replay
# to a different point in the schedule (e.g. -115200 shows the con as it was 32h earlier).
time_loop_offset = float(os.environ.get("TIME_LOOP_OFFSET", "0"))

cache_bucket = os.environ.get("CACHE_BUCKET", "magsched-cache")
cache_key = os.environ.get("CACHE_KEY", "cache.json")
# When set, read/write the cache from this local file instead of S3 (local dev and tests).
cache_file = os.environ.get("CACHE_FILE", "")

# Images and map files are copied out of Guidebook to here, so consumers never depend on its CDN.
media_prefix = os.environ.get("MEDIA_PREFIX", "media/")
# With CACHE_FILE set, media is kept in this directory instead of S3.
media_dir = os.environ.get("MEDIA_DIR", os.path.join(os.path.dirname(cache_file) or ".", "media"))
# When set, /media/<key> redirects here instead of to a presigned S3 URL (e.g. a CDN over the bucket).
media_url = os.environ.get("MEDIA_URL", "")
# Seconds a local loader run (python loader.py) may spend on guide content and media. The Lambda uses
# whatever is left of its own timeout instead; either way the rest is picked up by the next run.
media_budget = float(os.environ.get("MEDIA_BUDGET", "60"))
# Least seconds between two requests to Guidebook. It allows a burst of a few dozen requests and then
# refuses everything for a minute or more; a steady request a second has been seen to run to a hundred.
request_interval = float(os.environ.get("REQUEST_INTERVAL", "1"))
# Seconds the pages of an unfinished listing are kept for. A run that cannot fetch everything in its
# time exits cleanly and the next run resumes from the pages this one got, so this has to be longer
# than the time between runs. The schedule's pages are dropped as soon as a run publishes them.
page_ttl = float(os.environ.get("PAGE_TTL", "1800"))
# Seconds between refreshes of each kind of guide content (lists, list items, maps, links). The schedule is
# fetched on every run; this content changes rarely and costs many Guidebook requests.
content_refresh = float(os.environ.get("CONTENT_REFRESH", "3600"))

guidebook_api_key = os.environ.get("GUIDEBOOK_API_KEY", "")
guidebook_guide = os.environ.get("GUIDEBOOK_GUIDE", "")

acronym = os.environ.get("ACRONYM", "super2026")
title = os.environ.get("TITLE", "Super MAGFest 2026")
start = os.environ.get("START", "2026-01-08")
end = os.environ.get("END", "2026-01-11")
days = os.environ.get("DAYS", "4")
timeslot_duration = os.environ.get("TIMESLOT_DURATION", "00:15")
time_zone_name = os.environ.get("TIME_ZONE_NAME", "America/New_York")
base_url = os.environ.get("BASE_URL", "https://schedule.magfest.net")
frab_key = os.environ.get("FRAB_KEY", "frab.xml")
# When set, /frab redirects here instead of to a presigned S3 URL (e.g. a public object URL).
frab_url = os.environ.get("FRAB_URL", "")
