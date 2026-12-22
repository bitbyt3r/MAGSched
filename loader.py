import hashlib
import json
import os
import re
import time

import requests

import config
import frab
from guidebook import Guidebook

# Cache key -> the Guidebook method that fills it. Sessions, locations and
# tracks are the schedule; the rest is guide content served alongside it.
CONTENT = {
    "lists": "list_custom_lists",
    "list_items": "list_list_items",
    "maps": "list_maps",
    "links": "list_links",
}
MEDIA_FIELDS = ("image", "thumbnail")


# The cache the last run in this process wrote: where guide content carries over from when the
# previous cache cannot be read back from storage.
LAST = {}


def fetch_schedule(source):
    # By id: pages fetched minutes apart can repeat a session that moved between them.
    sessions = {x.id: x for x in source.list_sessions()}
    return list(sessions.values()), list(source.list_locations()), list(source.list_tracks())


class MediaStore:
    """Where copied media lives: the cache bucket, or a directory when CACHE_FILE is set."""

    def __init__(self):
        self.client = None
        if config.cache_file:
            os.makedirs(config.media_dir, exist_ok=True)
            self.keys = set(os.listdir(config.media_dir))
            return
        import boto3
        self.client = boto3.client("s3")
        self.keys = set()
        pages = self.client.get_paginator("list_objects_v2").paginate(
            Bucket=config.cache_bucket, Prefix=config.media_prefix
        )
        for page in pages:
            self.keys.update(x["Key"][len(config.media_prefix):] for x in page.get("Contents", []))

    def put(self, key, body, content_type):
        if self.client:
            self.client.put_object(
                Body=body,
                Bucket=config.cache_bucket,
                Key=config.media_prefix + key,
                ContentType=content_type,
            )
        else:
            with open(os.path.join(config.media_dir, key), "wb") as filehandle:
                filehandle.write(body)
        self.keys.add(key)


def media_key(url):
    # Guidebook gives every upload a fresh URL, so the URL identifies the bytes.
    extension = re.search(r"\.([A-Za-z0-9]{1,5})$", url.split("?")[0])
    return hashlib.sha256(url.encode()).hexdigest()[:32] + "." + (extension.group(1).lower() if extension else "bin")


def mirror_media(records, store, download, deadline):
    """Point each record's media at our own copy, downloading what the store lacks.

    A file that cannot be copied (out of time, or Guidebook failing) is left as
    None rather than as a Guidebook URL: consumers get our copy or nothing, and
    the next run tries again. Returns how many there was no time to try.
    """
    untried = 0
    for record in records:
        for field in MEDIA_FIELDS:
            url = getattr(record, field, None)
            if not url:
                continue
            key = media_key(url)
            if store and key not in store.keys:
                if time.monotonic() < deadline:
                    try:
                        body, content_type = download(url)
                        store.put(key, body, content_type)
                    except Exception as error:
                        print("media", url, error)
                else:
                    untried += 1
            copied = bool(store) and key in store.keys
            setattr(record, field, f"/media/{key}" if copied else None)
    return untried


def refresh_content(source, previous, store, download, deadline, now):
    """Guide content for the cache: the previous run's, with whatever is due refreshed.

    The schedule is what this service is for, so it is fetched first and this
    gets only the time left over. Each kind of content is refreshed on its own
    clock and stalest first, so that when Guidebook is rate limiting and a run
    only manages one of them, the next run moves on to another. Anything that
    cannot be fetched keeps its previous value.
    """
    content = {key: previous.get(key, []) for key in CONTENT}
    fetched = dict(previous.get("content_fetched", {}))
    source.deadline = deadline
    for key in sorted(CONTENT, key=lambda k: fetched.get(k, 0)):
        if now - fetched.get(key, 0) < config.content_refresh:
            continue
        try:
            records = list(getattr(source, CONTENT[key])())
        except TimeoutError as error:
            print("content", key, error)
            break
        except Exception as error:
            # Refused for this kind alone (a guide without it, say): the others still get their turn.
            print("content", key, error)
            continue
        untried = mirror_media(records, store, download, deadline)
        content[key] = [x.serialize() for x in records]
        if not untried:
            # With media still to copy, come back on the next run: copies are kept, so it gets further.
            fetched[key] = now
    source.deadline = None
    return content, fetched


def download(url):
    response = requests.get(url, timeout=20)
    response.raise_for_status()
    return response.content, response.headers.get("Content-Type", "application/octet-stream")


def build_outputs(sessions, locations, tracks, content=None):
    cache = {
        "sessions": [x.serialize() for x in sessions],
        "locations": [x.serialize() for x in locations],
        "tracks": [x.serialize() for x in tracks],
    }
    for key in CONTENT:
        cache[key] = [x.serialize() for x in (content or {}).get(key, [])]
    xml = frab.sessions_to_frab(sorted(sessions, key=lambda x: x.start_time), locations)
    return cache, xml


def load(previous, deadline, schedule_deadline=None):
    """Build the cache. Raises TimeoutError if the schedule cannot be fetched by `schedule_deadline`;
    the pages it did get are kept (see guidebook.PAGES), so the next run in this process resumes."""
    source = Guidebook(config.guidebook_api_key, config.guidebook_guide, page_ttl=config.page_ttl,
                       interval=config.request_interval)
    source.deadline = schedule_deadline
    sessions, locations, tracks = fetch_schedule(source)
    try:
        store = MediaStore()
    except Exception as error:
        # Media is an extra: without somewhere to keep it the schedule still goes out.
        print("media store", error)
        store = None
    mirror_media(sessions, store, download, deadline)
    cache, xml = build_outputs(sessions, locations, tracks)
    content, fetched = refresh_content(source, previous, store, download, deadline, time.time())
    cache.update(content)
    cache["content_fetched"] = fetched
    LAST.clear()
    LAST.update(cache)
    # Published, so the next run fetches the schedule fresh. Pages of guide content that did not
    # finish stay, for the next run to carry on from.
    source.forget("sessions", "locations", "schedule-tracks")
    return cache, xml


def lambda_handler(event, context):
    import boto3
    client = boto3.client("s3")
    # Leave time to write the outputs: a run that times out writes nothing at all.
    deadline = time.monotonic() + context.get_remaining_time_in_millis() / 1000 - 20
    try:
        previous = json.loads(client.get_object(Bucket=config.cache_bucket, Key=config.cache_key)["Body"].read())
    except Exception as error:
        print("previous cache", error)
        previous = LAST
    try:
        cache, xml = load(previous, deadline, schedule_deadline=deadline)
    except TimeoutError as error:
        # Not a failure: Lambda retries those, and more requests are what Guidebook is refusing.
        # The pages fetched so far are kept, and the next scheduled run carries on from them.
        print("unfinished", error)
        return {'statusCode': 200, 'body': json.dumps({"unfinished": str(error)})}
    client.put_object(
        Body=json.dumps(cache).encode("utf-8"),
        Bucket=config.cache_bucket,
        Key=config.cache_key,
        ContentType="application/json",
    )
    client.put_object(
        Body=xml.encode("utf-8"),
        Bucket=config.cache_bucket,
        Key=config.frab_key,
        ContentType="text/xml",
    )
    return {
        'statusCode': 200,
        'body': json.dumps({key: len(value) for key, value in cache.items()})
    }


if __name__ == "__main__":
    if not config.cache_file:
        raise SystemExit("Set CACHE_FILE to write the cache to a local file")
    try:
        with open(config.cache_file) as filehandle:
            previous = json.load(filehandle)
    except (OSError, ValueError):
        previous = {}
    cache, xml = load(previous, time.monotonic() + config.media_budget)
    with open(config.cache_file, "w") as filehandle:
        json.dump(cache, filehandle)
    print(f"Wrote {config.cache_file} ({len(cache['sessions'])} sessions)")
