# MAGSched

Schedule caching server for MAGFest.

The main goal is to avoid any API usage limits that external providers impose by self hosting a copy of the schedule. Additionally, it provides a very simple interface for downstream consumers: digital signage, broadcast graphics, and Frab-compatible tools.

## Architecture

Two AWS Lambda functions share one deployment package, built and deployed by `.github/workflows/deploy.yaml` on pushes to `main` (tests run first, and on every pull request):

* **`magsched_guidebook_loader`** (`loader.lambda_handler`) — invoked on a schedule; pulls sessions, locations and schedule tracks from the Guidebook Open API on every run, and writes `cache.json` plus a pregenerated `frab.xml` to S3. Custom lists, their items, maps and links are refreshed at most once per `CONTENT_REFRESH`, in whatever time the run has left after the schedule, and keep their previous values when Guidebook is rate limiting. Images and map files are copied into the same bucket under `media/`, so consumers never fetch from Guidebook. A failed refresh raises (visible in CloudWatch) and leaves the previous cache in place. The loader's role needs `s3:GetObject` on the cache (to carry guide content over between runs) and `s3:ListBucket` plus `s3:PutObject` under `media/`; without them it still publishes the schedule, but guide content is refetched after every cold start and has no images.
* **`magsched_guidebook_frontend`** (`frontend.lambda_handler`) — a Flask app served through API Gateway via `apig-wsgi`; reads `cache.json` from S3 (memoized for ~15 seconds per warm container) and serves the API and display pages below.

## Configuration

Environment variables:

* `GUIDEBOOK_API_KEY` - Guidebook Open API key (loader only). Guidebook does not have permission controls on API keys, so be very careful with them.
* `GUIDEBOOK_GUIDE` - The guide number to pull, as a string
* `CACHE_BUCKET` / `CACHE_KEY` / `FRAB_KEY` - S3 locations of the cache and the pregenerated Frab feed (defaults: `magsched-cache` / `cache.json` / `frab.xml`)
* `FRAB_URL` - When set, `/frab` redirects here (e.g. a public S3 object URL) instead of to a short-lived presigned URL
* `MEDIA_PREFIX` - S3 key prefix that copied media is stored under (default `media/`). The loader needs to list the bucket and write under this prefix.
* `MEDIA_URL` - When set, `/media/<key>` redirects here (e.g. a CDN over the media prefix) instead of to a short-lived presigned URL
* `REQUEST_INTERVAL` - Least seconds between two requests to Guidebook (default 1). Guidebook allows a burst of a few dozen requests and then answers 429 for a minute or more, so the loader paces itself instead. A full run is 50 to 60 requests: give the Lambda a timeout comfortably above that many intervals.
* `PAGE_TTL` - Seconds the pages of an unfinished listing are kept for (default 1800). A run that is out of time exits cleanly, and the next one resumes from the pages already fetched, so this must be longer than the time between runs. The schedule's pages are dropped once a run publishes them.
* `CONTENT_REFRESH` - Seconds between refreshes of each kind of guide content: lists, list items, maps, links (default 3600)
* `MEDIA_BUDGET` - Seconds a local `python loader.py` run may spend on guide content and media (default 60); the Lambda uses what is left of its timeout. Media not copied yet is `null` in the cache and is picked up by the next run.
* `MEDIA_DIR` - Where media is kept when `CACHE_FILE` is set (default: a `media` directory next to the cache file)
* `CACHE_FILE` - When set, read/write the cache from this local file instead of S3 (local development)
* `TIME_LOOP` - Set to `true` to replay the cached schedule endlessly, shifted onto the current time (for testing displays). The cycle advances in whole days, so sessions keep their real clock times.
* `TIME_LOOP_OFFSET` - Seconds added to the clock before the loop calculation, to jump the replay to a different point in the schedule (e.g. `-115200` shows the con as it was 32 hours earlier in the cycle)
* `TIME_ZONE_NAME` - Timezone used for display and the Frab feed (default `America/New_York`)
* `ACRONYM`, `TITLE`, `START`, `END`, `DAYS`, `TIMESLOT_DURATION`, `BASE_URL` - Conference metadata included in the `/frab` feed

## Local development

```
pip install -r requirements-dev.txt
pytest
CACHE_FILE=tests/fixture_cache.json TIME_LOOP=true flask --app frontend run
```

To pull a real cache locally, set `CACHE_FILE`, `GUIDEBOOK_API_KEY`, and `GUIDEBOOK_GUIDE` and run `python loader.py`.

## Displays

* [/display](/display) - Panel displays: a broadcast overlay showing the next session in a room
* [/upnext](/upnext) - Up next displays: the next session in a room (counting one that started under 15 minutes ago)
* [/room](/room) - Room displays: the session currently running in a room, with its description
* [/tvguide](/tvguide) - A scrolling TV-guide-style schedule grid of all rooms, styled like a classic 480i cable guide channel. Hours in which no session starts are skipped, with a thick break line marking the gap (long-running sessions spanning a gap are compressed across it), and concurrent sessions in one room stack into extra lanes. Add `?scanlines=off` to disable the CRT effects.

Each of `/display`, `/upnext`, and `/room` lists the locations to choose from.

## API

The REST API has the following endpoints:

### GET /sessions

Returns a list of sessions that are scheduled.

| Argument         | Default    | Description                                                     |
|------------------|------------|-----------------------------------------------------------------|
| offset           | 0          | Pagination Offset                                               |
| limit            | 10         | Pagination Result Limit (Set to -1 to get all results)          |
| sort             | start_time | Set to the name of any key to sort results by that key          |
| time_range_start |            | Allows you to filter results to a window of time. See below.    |
| time_range_end   |            | Allows you to filter results to a window of time. See below.    |
| reverse          | false      | Reverse the sort order.                                         |
| id               |            | Filter results to match an exact ID                             |
| name             |            | Filter results to match an exact name                           |
| start_time       |            | Filter results to match an exact start_time                     |
| end_time         |            | Filter results to match an exact end_time                       |
| all_day          |            | Filter results by whether they are All Day events (TRUE/FALSE)  |
| description      |            | Filter results to match an exact description                    |
| locations        |            | Filter results by whether they include a location in their list |
| tracks           |            | Filter results by whether they include a track in their list    |

`time_range_start` and `time_range_end` allow you to request results from a range of time. You can specify the endpoints in a few ways.

Each end of the range can be:
* A unix epoch timestamp
* The literal word "now"
* A relative number of seconds to now with a +/- sign in front

To get the next hour of events use `time_range_start=now&time_range_end=+3600` for example. To get events starting one hour ago until the end of the schedule use `time_range_start=-3600`.

### GET /bops-graphics

Returns a list of sessions that are scheduled, but in a broadcast-friendly format. Accepts all the same arguments as `/sessions` above.

Returns a simplified object:
```json
[
  {
    "end_time": "11:59 PM",
    "id": "29587736",
    "location": "Accessibility Services (Expo Hall E Reg Desk)",
    "name": "Accessibility Desk open",
    "start_time": "10:00 AM"
  }
]
```

### GET /sessions/&lt;id&gt;

Returns a single session object by ID:
```json
{
  "all_day": false,
  "description": "<p> Come hang out as we start the show! </p>",
  "end_time": "2022-01-06T17:00:00+00:00",
  "id": "27441254",
  "locations": [
    "3994633"
  ],
  "name": "magFAST Opening Ceremonies",
  "start_time": "2022-01-06T16:30:00+00:00",
  "tracks": [
    "530637"
  ]
}
```

### GET /locations

Returns a list of locations, uses same sorting and filtering as sessions (default sort is `name`).

### GET /locations/&lt;id&gt;

Returns a single location by ID:
```json
{
    "id": "3985248",
    "name": "Annapolis 2-4 (Panels 4)"
}
```

### GET /tracks

Returns a list of tracks, uses same sorting and filtering as locations.

### GET /tracks/&lt;id&gt;

Returns a single track by ID:
```json
{
    "id": "530633",
    "name": "Arcade"
}
```

### GET /lists

Returns the guide's custom lists (Guidebook's containers for things like guests, vendors, or info pages), with the same sorting and filtering as locations. `items` holds list item IDs in the order the guide displays them:
```json
{
    "id": "10",
    "name": "Guests",
    "items": ["101", "100"]
}
```

### GET /list-items

Returns custom list items. Filter to one list with `?lists=<list id>`. `description` is HTML, as written in Guidebook.
```json
{
    "id": "100",
    "name": "Zed Band",
    "subtitle": "Chiptune",
    "description": "<p>Loud.</p>",
    "lists": ["10"],
    "locations": ["530641"],
    "image": "/media/0f3c...e1.png",
    "thumbnail": "/media/9ab2...7d.jpg",
    "contact_email": null
}
```

### GET /maps

Returns the guide's maps. Sort with `?sort=rank` for the guide's own order.
```json
{
    "id": "6",
    "name": "Atrium",
    "description": "Main floor",
    "image": "/media/0f3c...e1.png",
    "rank": 0.0
}
```

### GET /links

Returns the guide's links between sessions and list items: a performer to the sets they play, a session to its speakers. A link runs one way, from the `source` it is shown on to its `target`; where the guide links two things to each other there are two. `source_type` and `target_type` are `sessions` or `list-items`, the collection the id beside them belongs to. Links come in the guide's order (`rank`). Filter with `?source=<id>` or `?target=<id>`.
```json
{
    "id": "500",
    "source_type": "list-items",
    "source": "100",
    "target_type": "sessions",
    "target": "29587736",
    "rank": 1.0
}
```

`/lists/<id>`, `/list-items/<id>`, `/maps/<id>`, and `/links/<id>` each return a single object.

### GET /media/&lt;key&gt;

Every `image` and `thumbnail` value (on sessions too) is either `null` or a path of this form, relative to this server. It redirects (302) to the file itself, a copy held in this service's own storage. A browser page on another origin that reads the bytes (rather than just showing the image) needs the bucket or CDN behind the redirect to allow cross-origin GETs.

### GET /frab

Redirects (302) to the complete schedule in XML/Frab format, pregenerated in S3 on every loader refresh. Consumers must follow redirects. (In local development with `CACHE_FILE` set, the XML is generated and returned directly.)

### GET /frab/filtered

Same format as `/frab`, but accepts all the `/sessions` arguments to filter which events are included (no result limit unless `limit` is passed).
