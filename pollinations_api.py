"""Pollinations API client for the Blender extension.

No bpy imports here on purpose: this module can be imported and unit
tested with a plain Python interpreter. All network calls are blocking,
so the Blender side always runs them on a worker thread.

Auth follows Pollinations Pay (BRING_YOUR_OWN_POLLEN.md): the user signs
in with the device flow and approves a scoped key, so generation is
charged to their own balance. An App Key (client_id) is optional; when
one is configured it is sent for attribution.
"""

import http.client
import json
import urllib.error
import urllib.parse
import urllib.request

GEN_BASE = "https://gen.pollinations.ai"
ENTER_BASE = "https://enter.pollinations.ai"
USER_AGENT = "pollinations-blender/1.0.0"

# Image models verified quest-credit eligible on 2026-12-15 against
# https://gen.pollinations.ai/models (paid_only == false). The default
# workflow only offers these, so it works on quest credit. Users can
# still type any other model id in the preferences, at their own cost.
QUEST_CREDIT_MODELS = [
    ("tongyi-mai/z-image-turbo", "Z-Image Turbo (default)"),
    ("black-forest-labs/flux.1-schnell", "FLUX.1 Schnell (fast)"),
    ("black-forest-labs/flux.2-klein-4b", "FLUX.2 Klein 4B"),
    ("black-forest-labs/flux.1.1-pro", "FLUX 1.1 Pro"),
    ("microsoft/mai-image-2.7-flash", "MAI Image 2.7 Flash"),
    ("openmoss/moss-image", "MOSS Image"),
]
DEFAULT_MODEL = QUEST_CREDIT_MODELS[0][0]

# Prompt scaffolding per workflow. The user's words stay in the middle;
# the suffix steers the model toward something usable in a scene.
PROMPT_TEMPLATES = {
    "TEXTURE": (
        "{prompt}, seamless tileable PBR base color texture, flat even "
        "lighting, no shadows, no perspective, fills the whole frame, "
        "game-ready material albedo"
    ),
    "REFERENCE": "{prompt}, clear reference image, clean composition, detailed",
    "HDRI": (
        "{prompt}, 360 degree equirectangular panorama environment, "
        "full spherical view, horizon in the middle, even exposure, "
        "suitable as an HDRI environment map"
    ),
}


class PollinationsError(Exception):
    """An error with a message that is safe to show in the UI."""


def build_prompt(mode, prompt):
    prompt = (prompt or "").strip()
    if not prompt:
        raise PollinationsError("Enter a prompt first.")
    template = PROMPT_TEMPLATES.get(mode, "{prompt}")
    return template.format(prompt=prompt)


def build_image_url(prompt, model=DEFAULT_MODEL, width=1024, height=1024, seed=0):
    """GET /image/{prompt} -- returns the image bytes directly."""
    query = urllib.parse.urlencode(
        {
            "model": model,
            "width": int(width),
            "height": int(height),
            "seed": int(seed),
            "output_format": "png",
        }
    )
    return "%s/image/%s?%s" % (
        GEN_BASE,
        urllib.parse.quote(prompt, safe=""),
        query,
    )


def _request(url, api_key=None, payload=None, timeout=180, opener=None):
    headers = {"User-Agent": USER_AGENT}
    data = None
    if payload is not None:
        data = json.dumps(payload).encode("utf-8")
        headers["Content-Type"] = "application/json"
    if api_key:
        headers["Authorization"] = "Bearer " + api_key
    open_fn = opener or urllib.request.urlopen
    # Downloads can drop mid-body (IncompleteRead) on flaky connections,
    # so resume GETs with Range requests and retry transient failures.
    body = b""
    last_exc = None
    for _attempt in range(6):
        req_headers = dict(headers)
        if body:
            req_headers["Range"] = "bytes=%d-" % len(body)
        request = urllib.request.Request(url, data=data, headers=req_headers)
        try:
            with open_fn(request, timeout=timeout) as response:
                chunk = response.read()
                if body and response.status == 200:
                    body = chunk  # server ignored the Range header
                else:
                    body += chunk
                return response.status, response.headers, body
        except urllib.error.HTTPError as exc:
            err_body = exc.read() if hasattr(exc, "read") else b""
            raise PollinationsError(
                _error_message(exc.code, err_body)) from exc
        except (urllib.error.URLError, http.client.HTTPException,
                TimeoutError, OSError) as exc:
            if payload is None and isinstance(
                    exc, http.client.IncompleteRead):
                body += exc.partial or b""
            last_exc = exc
    raise PollinationsError("Network error: %s" % last_exc) from last_exc


def _error_message(status, body):
    detail = ""
    try:
        parsed = json.loads(body.decode("utf-8", "replace"))
        err = parsed.get("error") or {}
        if isinstance(err, dict):
            detail = err.get("message") or err.get("code") or ""
        elif isinstance(err, str):
            detail = err
    except (ValueError, AttributeError):
        detail = body.decode("utf-8", "replace")[:200].strip()
    if status in (401, 403):
        return "Sign-in rejected (%s). Sign in again from the panel. %s" % (
            status,
            detail,
        )
    if status == 402:
        return "Not enough Pollen on your balance for this model. %s" % detail
    return "Pollinations request failed (%s). %s" % (status, detail)


def generate_image(api_key, prompt, model=DEFAULT_MODEL, width=1024,
                   height=1024, seed=0, opener=None):
    """Return (image_bytes, content_type). Blocking: call off-thread."""
    if not api_key:
        raise PollinationsError("Sign in first, using the panel button.")
    url = build_image_url(prompt, model, width, height, seed)
    _status, headers, body = _request(url, api_key=api_key, opener=opener)
    content_type = ""
    if headers is not None:
        content_type = headers.get("Content-Type", "") or ""
    if not body:
        raise PollinationsError("Pollinations returned an empty image.")
    if content_type and not content_type.startswith("image/"):
        raise PollinationsError(
            "Unexpected response (%s) instead of an image." % content_type)
    return body, content_type or "image/png"


def request_device_code(client_id="", opener=None):
    """Start the device flow. Returns the parsed response dict with
    device_code, user_code, verification_uri_complete, interval."""
    payload = {"models": "image", "budget": 5, "expiry": 30, "scope": "usage"}
    if client_id:
        payload["client_id"] = client_id
    _status, _headers, body = _request(
        ENTER_BASE + "/api/device/code", payload=payload, timeout=30,
        opener=opener)
    try:
        data = json.loads(body.decode("utf-8"))
    except ValueError as exc:
        raise PollinationsError("Unexpected sign-in response.") from exc
    if "device_code" not in data:
        raise PollinationsError("Sign-in could not start: %s" % data)
    return data


def poll_device_token(device_code, opener=None):
    """One poll. Returns the access token, or None while the user has
    not approved yet. Raises PollinationsError on a real failure."""
    try:
        _status, _headers, body = _request(
            ENTER_BASE + "/api/device/token",
            payload={"device_code": device_code}, timeout=30, opener=opener)
    except PollinationsError as exc:
        if "authorization_pending" in str(exc):
            return None
        raise
    try:
        data = json.loads(body.decode("utf-8"))
    except ValueError as exc:
        raise PollinationsError("Unexpected sign-in response.") from exc
    if data.get("error") == "authorization_pending":
        return None
    token = data.get("access_token")
    if not token:
        raise PollinationsError("Sign-in failed: %s" % data.get("error", data))
    return token


def fetch_username(api_key, opener=None):
    """Who the key belongs to, for the 'signed in as' line."""
    _status, _headers, body = _request(
        ENTER_BASE + "/api/device/userinfo", api_key=api_key, timeout=30,
        opener=opener)
    data = json.loads(body.decode("utf-8"))
    return data.get("preferred_username") or data.get("name") or "signed in"
