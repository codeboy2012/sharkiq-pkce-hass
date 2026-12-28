"""SharkNinja Skegox cloud API client for newer robot vacuums."""

from __future__ import annotations

import asyncio
import base64
import json
import logging
import secrets
import time
from typing import Any

import aiohttp

from .const import API_TIMEOUT
from .exc import SkegoxApiError

SKEGOX_CALLER = "ENDUSER_MOBILEAPP"
_LOGGER = logging.getLogger(__name__)

FILE_MATCH_FIELDS = ("name", "propertyName", "property", "type", "fileType")


def _varint(value: int) -> bytes:
    """Encode a protobuf varint."""
    out = bytearray()
    while value > 0x7F:
        out.append(value & 0x7F | 0x80)
        value >>= 7
    out.append(value)
    return bytes(out)


def _proto_bytes(field: int, value: bytes) -> bytes:
    """Encode a protobuf length-delimited field."""
    return _varint(field << 3 | 2) + _varint(len(value)) + value


def encode_zone_job(zones: list[str], floor_id: str) -> str:
    """Encode a room job for older models whose rooms are named zones."""
    job = b"".join(_proto_bytes(1, zone.encode("utf-8")) for zone in zones)
    job += _proto_bytes(3, floor_id.encode("utf-8"))
    return base64.b64encode(
        _varint(16 << 3) + _varint(11) + _proto_bytes(41, job)
    ).decode("ascii")


class SkegoxApi:
    """Async client for the SharkNinja Skegox cloud API."""

    def __init__(self, auth_manager: Any) -> None:
        self._auth = auth_manager
        self._session: aiohttp.ClientSession | None = None
        self._property_file_cache: dict[str, tuple[list[dict[str, Any]], float]] = {}

    async def _get_session(self) -> aiohttp.ClientSession:
        if self._session is None or self._session.closed:
            self._session = aiohttp.ClientSession()
        return self._session

    async def close(self) -> None:
        if self._session and not self._session.closed:
            await self._session.close()
        self._session = None
        self._property_file_cache.clear()

    def _headers(self) -> dict[str, str]:
        now = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())
        region = self._auth.region
        return {
            "Authorization": f"Bearer {self._auth.id_token}",
            "content-type": "application/json",
            "x-api-key": region.skegox_api_key,
            "x-iotn-request-signature": (
                f"SN-HMAC-SHA256 Credential=x/{now}/*/end-user-api/sn_request, "
                f"SignedHeaders=host;x-sn-date;x-sn-nonce, "
                f"Signature={secrets.token_hex(32)}"
            ),
            "x-iotn-caller": SKEGOX_CALLER,
            "x-sn-nonce": secrets.token_hex(16),
            "x-sn-date": now,
        }

    async def _request(self, method: str, path: str, **kwargs: Any) -> Any:
        session = await self._get_session()
        url = f"{self._auth.region.skegox_base}{path}"
        async with session.request(
            method,
            url,
            headers=self._headers(),
            timeout=aiohttp.ClientTimeout(total=API_TIMEOUT),
            **kwargs,
        ) as resp:
            if resp.status == 401:
                _LOGGER.warning("Skegox 401 - refreshing auth and retrying")
                await self._auth.ensure_authenticated(force_refresh=True)
                async with session.request(
                    method,
                    url,
                    headers=self._headers(),
                    timeout=aiohttp.ClientTimeout(total=API_TIMEOUT),
                    **kwargs,
                ) as retry_resp:
                    if retry_resp.status >= 300:
                        text = await retry_resp.text()
                        raise SkegoxApiError(
                            f"Skegox error ({retry_resp.status}): {text}"
                        )
                    return await retry_resp.json()
            if resp.status >= 300:
                text = await resp.text()
                raise SkegoxApiError(f"Skegox error ({resp.status}): {text}")
            return await resp.json()

    async def discover(self) -> None:
        """Find user ID from the Auth0 token and the household ID."""
        token = self._auth.id_token
        if not token:
            await self._auth.ensure_authenticated()
            token = self._auth.id_token
        if not token:
            raise SkegoxApiError("Missing Auth0 id_token")
        parts = token.split(".")
        payload = parts[1] + "=" * (4 - len(parts[1]) % 4)
        claims = json.loads(base64.urlsafe_b64decode(payload))
        sub = claims.get("sub", "")
        user_id = sub.split("|", 1)[1] if "|" in sub else sub
        self._auth.set_user_id(user_id)
        _LOGGER.debug("Discovered Skegox user ID: %s", user_id)
        if not self._auth.household_id:
            data = await self._request("GET", f"/householdsEndUser?userId={user_id}")
            households = data.get("households", []) if isinstance(data, dict) else []
            if households:
                self._auth.set_household_id(households[0])
                _LOGGER.debug("Discovered Skegox household ID: %s", households[0])
            else:
                raise SkegoxApiError("No households found for this account")

    async def list_devices(self) -> list[dict[str, Any]]:
        if not self._auth.user_id or not self._auth.household_id:
            await self.discover()
        path = (
            f"/devicesEndUserController/{self._auth.household_id}"
            f"/users/{self._auth.user_id}"
        )
        data = await self._request("GET", path)
        items = data.get("items", data) if isinstance(data, dict) else data
        return items if isinstance(items, list) else [items]

    async def get_device(self, snd: str) -> dict[str, Any]:
        if not self._auth.household_id:
            raise SkegoxApiError("No household ID set")
        path = f"/devicesEndUserController/{self._auth.household_id}/devices/{snd}"
        return await self._request("GET", path)

    async def get_all_devices(self) -> list[dict[str, Any]]:
        device_list = await self.list_devices()

        async def _fetch_full(dev: dict[str, Any]) -> dict[str, Any]:
            snd = (
                dev.get("deviceId")
                or dev.get("snd")
                or dev.get("serialNumber")
                or dev.get("_snd")
            )
            if not snd:
                return dev
            try:
                full = await self.get_device(snd)
            except Exception as err:  # noqa: BLE001
                _LOGGER.warning("Skegox device fetch failed for %s: %s", snd, err)
                return dev
            if not isinstance(full, dict):
                return dev
            full["_snd"] = snd
            return full

        results = await asyncio.gather(
            *[_fetch_full(dev) for dev in device_list], return_exceptions=True
        )
        devices: list[dict[str, Any]] = []
        for result in results:
            if isinstance(result, Exception):
                _LOGGER.warning("Skegox device fetch failed: %s", result)
            elif result is not None:
                devices.append(result)
        return devices

    async def list_property_files(self, snd: str) -> list[dict[str, Any]]:
        """List property files (maps, room data, reports, logs) for a device."""
        if not self._auth.household_id:
            raise SkegoxApiError("No household ID set")
        path = (
            f"/devicesEndUserController/{self._auth.household_id}"
            f"/devices/{snd}/property-files"
        )
        try:
            wrapper = await self._request("GET", path)
            files = wrapper.get("files") if isinstance(wrapper, dict) else None
            if not isinstance(files, list) and isinstance(wrapper, list):
                files = wrapper
            return files if isinstance(files, list) else []
        except Exception as err:  # noqa: BLE001
            _LOGGER.debug("Skegox property-files list failed for %s: %s", snd, err)
            return []

    async def _get_property_files(self, snd: str) -> list[dict[str, Any]]:
        """Return cached property files for a device."""
        cached = self._property_file_cache.get(snd)
        if cached and time.monotonic() - cached[1] < 300:
            return cached[0]
        files = await self.list_property_files(snd)
        self._property_file_cache[snd] = (files, time.monotonic())
        return files

    @staticmethod
    def _file_matches(file_info: dict[str, Any], property_name: str) -> bool:
        for field in FILE_MATCH_FIELDS:
            value = str(file_info.get(field, "") or "")
            if not value:
                continue
            if value == property_name or value.startswith(property_name):
                return True
        return False

    async def fetch_file_entry(self, file_info: dict[str, Any]) -> bytes | None:
        """Fetch one property file entry through its presigned URL."""
        presigned = (
            file_info.get("presignedUrl")
            or file_info.get("url")
            or file_info.get("downloadUrl")
        )
        if not presigned:
            return None
        try:
            session = await self._get_session()
            async with session.get(
                presigned, timeout=aiohttp.ClientTimeout(total=API_TIMEOUT)
            ) as resp:
                if resp.status >= 300:
                    _LOGGER.debug(
                        "Property file fetch returned %d for %s",
                        resp.status,
                        file_info.get("name", "?"),
                    )
                    return None
                return await resp.read()
        except Exception as err:  # noqa: BLE001
            _LOGGER.debug(
                "Property file fetch failed for %s: %s",
                file_info.get("name", "?"),
                err,
            )
            return None

    async def fetch_property_files(
        self, snd: str, property_name: str
    ) -> list[tuple[dict[str, Any], bytes]]:
        """Fetch every property file that matches a property name."""
        if not self._auth.household_id:
            raise SkegoxApiError("No household ID set")
        all_files = await self._get_property_files(snd)
        if not all_files:
            return []
        matches = [
            file_info
            for file_info in all_files
            if isinstance(file_info, dict)
            and self._file_matches(file_info, property_name)
        ]
        results: list[tuple[dict[str, Any], bytes]] = []
        seen: set[str] = set()
        for file_info in matches:
            name = str(file_info.get("name", ""))
            if name in seen:
                continue
            seen.add(name)
            content = await self.fetch_file_entry(file_info)
            if content is not None:
                results.append((file_info, content))
        return results

    async def fetch_property_file(self, snd: str, property_name: str) -> bytes | None:
        """Fetch the first matching file property's bytes."""
        matches = await self.fetch_property_files(snd, property_name)
        if not matches:
            all_files = await self._get_property_files(snd)
            _LOGGER.debug(
                "Property file '%s' not found for %s. Available: %s",
                property_name,
                snd,
                [f.get("name") for f in all_files if isinstance(f, dict)],
            )
            return None
        return matches[0][1]

    async def set_desired_properties(
        self, snd: str, values: dict[str, Any]
    ) -> None:
        """Set several desired properties in one shadow update."""
        if not self._auth.household_id:
            raise SkegoxApiError("No household ID set")
        path = f"/devicesEndUserController/{self._auth.household_id}/devices/{snd}"
        payload = {"shadow": {"properties": {"desired": values}}}
        await self._request("PATCH", path, json=payload)

    async def set_desired_property(self, snd: str, property_name: str, value: Any) -> None:
        await self.set_desired_properties(snd, {property_name: value})

    async def clean_rooms(
        self,
        snd: str,
        rooms: list[str],
        floor_id: str,
        clean_type: str = "dry",
        clean_count: int = 1,
        mode: str = "UserRoom",
        use_v3: bool = False,
    ) -> None:
        if use_v3:
            areas_payload = json.dumps(
                {
                    "areas_to_clean": {mode: rooms},
                    "clean_count": clean_count,
                    "floor_id": floor_id,
                    "cleantype": clean_type,
                }
            )
            await self.set_desired_property(snd, "AreasToClean_V3", areas_payload)
        else:
            areas_payload = json.dumps(
                {
                    "floor_id": floor_id,
                    "areas_to_clean": [f"{mode}:{room}" for room in rooms],
                    "clean_count": clean_count,
                }
            )
            await self.set_desired_property(snd, "Areas_To_Clean", areas_payload)
            await self.set_desired_property(snd, "Operating_Mode", 2)
