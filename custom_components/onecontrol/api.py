"""1Control API client using Firebase authentication."""
from __future__ import annotations

import logging
from datetime import datetime, timedelta

import aiohttp

from .const import (
    API_BASE_URL,
    API_BASE_URL_FALLBACK,
    BACKEND_API_KEY,
    FIREBASE_API_KEY,
    FIREBASE_AUTH_URL,
    FIREBASE_REFRESH_URL,
)

_LOGGER = logging.getLogger(__name__)


class OneControlAuthError(Exception):
    """Raised when authentication fails."""


class OneControlAPIError(Exception):
    """Raised when an API call fails."""


class OneControlAPI:
    """Client for the 1Control cloud API.

    Talks to app1Control/v1 (the API the mobile app uses) by default and falls
    back to webAdmin/v1 for web-dashboard / installer accounts. The active base
    is selected once per session by _pick_base().
    """

    def __init__(
        self, session: aiohttp.ClientSession, email: str, password: str
    ) -> None:
        self._session = session
        self._email = email
        self._password = password
        self._id_token: str | None = None
        self._stored_refresh_token: str | None = None
        self._token_expiry: datetime | None = None
        self._uid: str | None = None
        self._base_url = API_BASE_URL
        self._base_locked = False
        self._trigger_base_url: str | None = None

    @property
    def uid(self) -> str | None:
        return self._uid

    def _url(self, path: str) -> str:
        """Build a full API URL with the required backend API key."""
        return f"{self._base_url}/{path}?key={BACKEND_API_KEY}"

    async def authenticate(self) -> str:
        """Sign in with email/password. Returns the Firebase UID."""
        payload = {
            "email": self._email,
            "password": self._password,
            "returnSecureToken": True,
        }
        try:
            async with self._session.post(
                f"{FIREBASE_AUTH_URL}?key={FIREBASE_API_KEY}",
                json=payload,
            ) as resp:
                if resp.status == 400:
                    raise OneControlAuthError("Invalid email or password")
                resp.raise_for_status()
                data = await resp.json()
        except aiohttp.ClientError as err:
            raise OneControlAPIError(f"Connection error during login: {err}") from err

        self._id_token = data["idToken"]
        self._stored_refresh_token = data["refreshToken"]
        self._uid = data["localId"]
        expires_in = int(data.get("expiresIn", 3600))
        self._token_expiry = datetime.now() + timedelta(seconds=expires_in - 60)
        _LOGGER.debug("Authenticated as uid=%s", self._uid)
        return self._uid

    async def _ensure_token(self) -> None:
        """Re-authenticate or refresh token if expired."""
        if self._id_token is None or (
            self._token_expiry and datetime.now() >= self._token_expiry
        ):
            if self._stored_refresh_token:
                await self._do_refresh()
            else:
                await self.authenticate()

    async def _do_refresh(self) -> None:
        """Refresh the Firebase ID token using the stored refresh token."""
        try:
            async with self._session.post(
                f"{FIREBASE_REFRESH_URL}?key={FIREBASE_API_KEY}",
                data={
                    "grant_type": "refresh_token",
                    "refresh_token": self._stored_refresh_token,
                },
            ) as resp:
                if resp.status != 200:
                    _LOGGER.warning("Token refresh failed, re-authenticating")
                    await self.authenticate()
                    return
                data = await resp.json()
        except aiohttp.ClientError:
            _LOGGER.warning("Connection error during token refresh, re-authenticating")
            await self.authenticate()
            return

        self._id_token = data["id_token"]
        self._stored_refresh_token = data["refresh_token"]
        expires_in = int(data.get("expires_in", 3600))
        self._token_expiry = datetime.now() + timedelta(seconds=expires_in - 60)

    @property
    def _auth_headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self._id_token}"}

    async def _pick_base(self) -> None:
        """Select the backend base URL that actually lists this account's devices.

        Tries app1Control/v1 first (mobile-app accounts), then webAdmin/v1
        (web-dashboard / installer accounts). Runs once per session; the winning
        base is reused for every later call. When neither returns Solos (e.g. a
        Dory-only account), it defaults to the app API, which still serves that
        account's own devices.
        """
        if self._base_locked:
            return
        for base in (API_BASE_URL, API_BASE_URL_FALLBACK):
            self._base_url = base
            try:
                async with self._session.get(
                    self._url("devices/solo"),
                    headers=self._auth_headers,
                ) as resp:
                    if resp.status != 200:
                        continue
                    data = await resp.json()
            except aiohttp.ClientError:
                continue
            if isinstance(data, dict) and data.get("items"):
                self._base_locked = True
                return
        # Neither base has Solos on this account (e.g. Dory-only). Still lock
        # so every later poll (get_dory_devices runs every 30-60s) doesn't
        # redo this probe on top of its real request — the outcome won't
        # change without a fresh login, and hammering devices/solo needlessly
        # adds load to shared infrastructure.
        self._base_url = API_BASE_URL
        self._base_locked = True

    async def get_devices(self) -> list[dict]:
        """Return a flat list of controllable actions across all Solo devices.

        Each entry has:
          serial      – Solo device serial (int)
          link_serial – paired Link device serial (int)
          action      – action number on the Solo (int, 0-based)
          name        – friendly name of the action
          device_name – friendly name of the Solo device
        """
        await self._ensure_token()
        await self._pick_base()

        # 1. List Solo devices owned by this account
        try:
            async with self._session.get(
                self._url("devices/solo"),
                headers=self._auth_headers,
            ) as resp:
                if resp.status != 200:
                    _LOGGER.warning("GET devices/solo returned %s", resp.status)
                    return []
                data = await resp.json()
        except aiohttp.ClientError as err:
            raise OneControlAPIError(f"Failed to list devices: {err}") from err

        solos: list[dict] = data.get("items", []) if isinstance(data, dict) else []
        if not solos:
            return []

        devices: list[dict] = []
        for solo in solos:
            solo_serial = solo.get("serial")
            solo_name = solo.get("name") or f"1Control {solo_serial}"

            # 2. Find the Link device paired with this Solo
            link_serial = await self._get_link_serial(solo_serial)
            if link_serial is None:
                _LOGGER.warning(
                    "Solo %s has no paired Link device — cannot control remotely",
                    solo_serial,
                )
                continue

            # 3. Build one entry per configured action (cloned=True)
            actions = solo.get("actions", [])
            configured = [a for a in actions if a.get("cloned", False)]
            if not configured:
                _LOGGER.warning("Solo %s has no configured actions", solo_serial)
                continue

            for action in configured:
                action_number = action.get("number", 0)
                action_name = action.get("name") or f"Action {action_number}"
                devices.append(
                    {
                        "serial": solo_serial,
                        "link_serial": link_serial,
                        "action": action_number,
                        "name": action_name,
                        "device_name": solo_name,
                    }
                )

        return devices

    async def get_dory_devices(self) -> list[dict]:
        """Return all Dory door/gate position sensors on the account.

        Each entry has:
          serial             – Dory device serial (int)
          name               – friendly name
          opened             – current door state (bool; True = open)
          opened_state_date  – ISO timestamp of last state change
          battery            – raw battery reading from systemInfo (units unverified)
          firmware_version   – firmware version (int)
        """
        await self._ensure_token()
        await self._pick_base()
        try:
            async with self._session.get(
                self._url("devices/dory"),
                headers=self._auth_headers,
            ) as resp:
                if resp.status != 200:
                    # Raise instead of returning [] so callers polling for
                    # state (the binary_sensor coordinator) treat this as a
                    # transient failure and keep their last-known cache.
                    raise OneControlAPIError(
                        f"GET devices/dory returned {resp.status}"
                    )
                data = await resp.json()
        except aiohttp.ClientError as err:
            raise OneControlAPIError(f"Failed to list dory devices: {err}") from err

        items = data.get("items", []) if isinstance(data, dict) else []
        devices: list[dict] = []
        for item in items:
            serial = item.get("serial")
            if serial is None:
                continue
            system_info = item.get("systemInfo") or {}
            devices.append(
                {
                    "serial": serial,
                    "name": item.get("name") or f"Dory {serial}",
                    "opened": bool(item.get("opened")),
                    "opened_state_date": item.get("openStateDate"),
                    "battery": system_info.get("battery"),
                    "firmware_version": system_info.get("version"),
                }
            )
        return devices

    async def _get_link_serial(self, solo_serial: int) -> int | None:
        """Return the serial of the Link paired with a Solo, or None.

        Resolve the pairing from the Link list via each Link's pairedDevices
        array (works on whichever base _pick_base() locked). Fall back to the
        dedicated device/{solo}/link endpoint — this one only exists on
        webAdmin/v1 (app1Control/v1 has no such path at all), so it must be
        targeted explicitly rather than through self._url(), which would
        otherwise reuse the locked base and 404 whenever that's app1Control.
        """
        try:
            async with self._session.get(
                self._url("devices/link"),
                headers=self._auth_headers,
            ) as resp:
                if resp.status == 200:
                    data = await resp.json()
                    for link in data.get("items", []):
                        for paired in link.get("pairedDevices", []):
                            if paired.get("serial") == solo_serial:
                                return link.get("serial")
        except aiohttp.ClientError:
            pass

        try:
            async with self._session.get(
                f"{API_BASE_URL_FALLBACK}/device/{solo_serial}/link?key={BACKEND_API_KEY}",
                headers=self._auth_headers,
            ) as resp:
                if resp.status == 200:
                    data = await resp.json()
                    return data.get("serial")
        except aiohttp.ClientError:
            pass

        return None

    async def trigger_device(
        self,
        solo_serial: int,
        link_serial: int,
        action: int = 0,
        open: bool = True,
    ) -> bool:
        """Trigger a device open or close via its paired Link. Returns True on success.

        `link/{serial}/open` enforces a different authorization check on each
        base: app1Control/v1 requires the caller be a paired admin or hold a
        share for the LINK (404 share-device-link-not-found otherwise), while
        webAdmin/v1 requires the device be attached to the caller's web-admin
        service (401 otherwise). Being listed by _pick_base()'s base (which
        only proves devices/solo visibility) does not guarantee that base also
        passes this check, so on a 404 we retry once on the other base and
        remember whichever one actually works for future triggers.
        """
        await self._ensure_token()
        payload = {
            "open": open,
            "serial": solo_serial,
            "action": action,
            "deviceType": "Solo",
        }

        first_base = self._trigger_base_url or self._base_url
        bases = [first_base]
        if self._trigger_base_url is None:
            bases.append(
                API_BASE_URL_FALLBACK if first_base == API_BASE_URL else API_BASE_URL
            )

        status: int | None = None
        body = ""
        for base in bases:
            try:
                async with self._session.post(
                    f"{base}/link/{link_serial}/open?key={BACKEND_API_KEY}",
                    json=payload,
                    headers=self._auth_headers,
                ) as resp:
                    if resp.status in (200, 204):
                        self._trigger_base_url = base
                        return True
                    status = resp.status
                    body = (await resp.text())[:200]
            except aiohttp.ClientError as err:
                raise OneControlAPIError(
                    f"Failed to trigger device {solo_serial}: {err}"
                ) from err
            if status != 404:
                # Any other failure (e.g. 400 device-offline) would fail
                # identically on the other base — don't retry and risk
                # double-actuating the gate.
                break

        _LOGGER.error(
            "Trigger device %s via link %s returned %s: %s",
            solo_serial,
            link_serial,
            status,
            body,
        )
        return False
