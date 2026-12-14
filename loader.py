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
}
MEDIA_FIELDS = ("image", "thumbnail")


def fetch():
    source = Guidebook(config.guidebook_api_key, config.guidebook_guide)
    schedule = list(source.list_sessions()), list(source.list_locations()), list(source.list_tracks())
    content = {key: list(getattr(source, method)()) for key, method in CONTENT.items()}
    return schedule, content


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
    the next run tries again.
    """
    for record in records:
        for field in MEDIA_FIELDS:
            url = getattr(record, field, None)
            if not url:
                continue
            key = media_key(url)
            if key not in store.keys and time.monotonic() < deadline:
                try:
                    body, content_type = download(url)
                    store.put(key, body, content_type)
                except Exception as error:
                    print("media", url, error)
            setattr(record, field, f"/media/{key}" if key in store.keys else None)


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


def load():
    (sessions, locations, tracks), content = fetch()
    records = sessions + [x for group in content.values() for x in group]
    mirror_media(records, MediaStore(), download, time.monotonic() + config.media_budget)
    cache, xml = build_outputs(sessions, locations, tracks, content)
    return cache, xml


def lambda_handler(event, context):
    import boto3
    cache, xml = load()
    client = boto3.client("s3")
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
    cache, xml = load()
    with open(config.cache_file, "w") as filehandle:
        json.dump(cache, filehandle)
    print(f"Wrote {config.cache_file} ({len(cache['sessions'])} sessions)")
