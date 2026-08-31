"""
Thin GraphQL client for monday.com's API v2.

Design notes (see Decision Log for the fuller rationale):
- Everything is read-only (Integration Requirements says "Monday.com — Read only").
- Board data is NEVER hardcoded. Every board read goes through `get_board_items`,
  which calls the monday.com API dynamically with pagination.
- Results are cached in-process for BOARD_CACHE_TTL_SECONDS to avoid hammering
  the API (and monday.com's rate limits) on every follow-up question in a chat
  session, while keeping data fresh enough for an interactive BI agent.
"""
from __future__ import annotations

import time
from typing import Any

import httpx

from app.config import settings


class MondayAPIError(RuntimeError):
    pass


ITEMS_QUERY = """
query ($boardId: ID!, $cursor: String) {
  boards(ids: [$boardId]) {
    id
    name
    items_page(limit: 100, cursor: $cursor) {
      cursor
      items {
        id
        name
        column_values {
          id
          text
          value
          column {
            title
          }
        }
      }
    }
  }
}
"""

BOARD_SCHEMA_QUERY = """
query ($boardId: ID!) {
  boards(ids: [$boardId]) {
    id
    name
    columns {
      id
      title
      type
    }
  }
}
"""


class MondayClient:
    def __init__(self, api_token: str | None = None):
        self.api_token = api_token or settings.MONDAY_API_TOKEN
        self._cache: dict[str, tuple[float, Any]] = {}

    # ------------------------------------------------------------------ #
    # low level
    # ------------------------------------------------------------------ #
    def _headers(self) -> dict[str, str]:
        if not self.api_token:
            raise MondayAPIError(
                "MONDAY_API_TOKEN is not set. Add it to your environment (see .env.example)."
            )
        return {
            "Authorization": self.api_token,
            "Content-Type": "application/json",
            "API-Version": settings.MONDAY_API_VERSION,
        }

    def _post(self, query: str, variables: dict) -> dict:
        try:
            resp = httpx.post(
                settings.MONDAY_API_URL,
                json={"query": query, "variables": variables},
                headers=self._headers(),
                timeout=30.0,
            )
        except httpx.HTTPError as exc:
            raise MondayAPIError(f"Could not reach monday.com API: {exc}") from exc

        if resp.status_code == 401:
            raise MondayAPIError("monday.com rejected the API token (401 Unauthorized).")
        if resp.status_code == 429:
            raise MondayAPIError("monday.com API rate limit hit. Please retry shortly.")
        if resp.status_code >= 400:
            raise MondayAPIError(f"monday.com API error {resp.status_code}: {resp.text[:500]}")

        payload = resp.json()
        if "errors" in payload and payload["errors"]:
            raise MondayAPIError(f"monday.com GraphQL error: {payload['errors']}")
        return payload["data"]

    # ------------------------------------------------------------------ #
    # cache
    # ------------------------------------------------------------------ #
    def _cache_get(self, key: str):
        entry = self._cache.get(key)
        if not entry:
            return None
        ts, value = entry
        if time.time() - ts > settings.BOARD_CACHE_TTL_SECONDS:
            return None
        return value

    def _cache_set(self, key: str, value: Any):
        self._cache[key] = (time.time(), value)

    def invalidate_cache(self):
        self._cache.clear()

    # ------------------------------------------------------------------ #
    # public API
    # ------------------------------------------------------------------ #
    def get_board_schema(self, board_id: str) -> list[dict]:
        cache_key = f"schema:{board_id}"
        cached = self._cache_get(cache_key)
        if cached is not None:
            return cached
        data = self._post(BOARD_SCHEMA_QUERY, {"boardId": str(board_id)})
        boards = data.get("boards") or []
        if not boards:
            raise MondayAPIError(f"Board {board_id} not found or token has no access to it.")
        columns = boards[0]["columns"]
        self._cache_set(cache_key, columns)
        return columns

    def get_board_items(self, board_id: str, force_refresh: bool = False) -> list[dict]:
        """
        Returns a flat list of raw row dicts: {"__id": item id, "__name": item name,
        "<Column Title>": "<text value>", ...}

        This queries monday.com's items_page with cursor pagination until every
        item on the board has been fetched -- boards are never assumed to fit in
        a single page.
        """
        cache_key = f"items:{board_id}"
        if not force_refresh:
            cached = self._cache_get(cache_key)
            if cached is not None:
                return cached

        rows: list[dict] = []
        cursor = None
        while True:
            data = self._post(ITEMS_QUERY, {"boardId": str(board_id), "cursor": cursor})
            boards = data.get("boards") or []
            if not boards:
                raise MondayAPIError(f"Board {board_id} not found or token has no access to it.")
            page = boards[0]["items_page"]
            for item in page["items"]:
                row = {"__id": item["id"], "__name": item["name"]}
                for cv in item["column_values"]:
                    title = cv["column"]["title"]
                    row[title] = cv["text"]
                rows.append(row)
            cursor = page.get("cursor")
            if not cursor:
                break

        self._cache_set(cache_key, rows)
        return rows


monday_client = MondayClient()
