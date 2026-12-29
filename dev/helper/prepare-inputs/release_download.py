#!/usr/bin/env python3
"""Download GitHub release assets without the gh CLI."""

import fnmatch
import http.client
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request

repo, tag, pattern, dest_dir = sys.argv[1:5]
server_url = os.environ.get("GITHUB_SERVER_URL", "https://github.com").rstrip("/")
api_url = os.environ.get("GITHUB_API_URL", "https://api.github.com").rstrip("/")
headers = {"User-Agent": "prepare-inputs"}
token = os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN")
if token:
    headers["Authorization"] = f"Bearer {token}"
NET_ERRORS = (
    urllib.error.HTTPError,
    urllib.error.URLError,
    OSError,
    http.client.HTTPException,
)
LOOKUP_ERRORS = NET_ERRORS + (ValueError,)


def open_url(url, extra_headers=None):
    request_headers = dict(headers)
    if extra_headers:
        request_headers.update(extra_headers)
    request = urllib.request.Request(url, headers=request_headers)
    return urllib.request.urlopen(request, timeout=60)


def download(url, name):
    if name in ("", ".", "..") or "/" in name or "\\" in name:
        raise SystemExit(f"unsafe release asset name: {name!r}")
    target = os.path.join(dest_dir, name)
    print(f"  downloading {name}", flush=True)
    with open_url(url) as response, open(target, "wb") as out:
        expected = response.headers.get("Content-Length")
        total = 0
        while True:
            chunk = response.read(1 << 20)
            if not chunk:
                break
            out.write(chunk)
            total += len(chunk)
    if expected is not None and int(expected) != total:
        raise SystemExit(
            f"short download for {name}: got {total} bytes, expected {expected}"
        )


def asset_url(name):
    quoted_tag = urllib.parse.quote(tag, safe="")
    quoted_name = urllib.parse.quote(name, safe="")
    return f"{server_url}/{repo}/releases/download/{quoted_tag}/{quoted_name}"


if any(char in pattern for char in "*?["):
    api = f"{api_url}/repos/{repo}/releases/tags/{urllib.parse.quote(tag, safe='')}"
    try:
        with open_url(api, {"Accept": "application/vnd.github+json"}) as response:
            release = json.load(response)
    except LOOKUP_ERRORS as exc:
        raise SystemExit(f"release lookup failed: {api}: {exc}")
    assets = [
        asset
        for asset in release.get("assets", [])
        if fnmatch.fnmatchcase(asset.get("name", ""), pattern)
    ]
    if not assets:
        raise SystemExit(f"no assets matched {pattern} in release {tag} ({repo})")
    try:
        for asset in assets:
            name = asset["name"]
            download(asset.get("browser_download_url") or asset_url(name), name)
    except NET_ERRORS as exc:
        raise SystemExit(f"download failed: {exc}")
else:
    url = asset_url(pattern)
    try:
        download(url, pattern)
    except NET_ERRORS as exc:
        raise SystemExit(f"download failed: {url}: {exc}")
