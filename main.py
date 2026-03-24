import asyncio
from datetime import datetime
import importlib
import json
import contextlib
import os
import time
from typing import Any, Literal

from requests.utils import cookiejar_from_dict, dict_from_cookiejar
from pixivpy3 import AppPixivAPI


RestrictType = Literal["public", "private", ""]
AUTH_CACHE_PATH = "auth_cache.json"


def ensure_windows_ex_ok() -> None:
    if not hasattr(os, "EX_OK"):
        setattr(os, "EX_OK", 0)


def load_gppt_getter() -> Any:
    ensure_windows_ex_ok()
    gppt_module = importlib.import_module("gppt")
    getter = getattr(gppt_module, "GetPixivToken", None)
    if getter is None:
        raise ImportError("gppt.GetPixivToken is not available.")
    return getter


def load_auth_cache(cache_path: str = AUTH_CACHE_PATH) -> dict[str, Any] | None:
    if not os.path.exists(cache_path):
        return None

    try:
        with open(cache_path, "r", encoding="utf-8") as cache_file:
            data = json.load(cache_file)
    except (json.JSONDecodeError, OSError):
        return None

    if not isinstance(data, dict):
        return None

    return data


def save_auth_cache(
    refresh_token: str,
    api: AppPixivAPI,
    cache_path: str = AUTH_CACHE_PATH,
) -> None:
    cookies = dict_from_cookiejar(api.requests.cookies)
    payload = {
        "refresh_token": refresh_token,
        "cookies": cookies,
        "updated_at": datetime.now().isoformat(timespec="seconds"),
    }
    with open(cache_path, "w", encoding="utf-8") as cache_file:
        json.dump(payload, cache_file, ensure_ascii=False, indent=2)


@contextlib.contextmanager
def without_proxy_env() -> Any:
    proxy_keys = [
        "HTTP_PROXY",
        "HTTPS_PROXY",
        "ALL_PROXY",
        "http_proxy",
        "https_proxy",
        "all_proxy",
        "NO_PROXY",
        "no_proxy",
    ]
    original: dict[str, str] = {}
    removed: list[str] = []

    for key in proxy_keys:
        if key in os.environ:
            original[key] = os.environ[key]
            removed.append(key)
            os.environ.pop(key, None)

    try:
        yield
    finally:
        for key in removed:
            if key in original:
                os.environ[key] = original[key]


def get_refresh_token_headful_gppt() -> str:
    getter = load_gppt_getter()
    print("Using gppt headful login (browser URL flow)...")
    print("A Chrome window should open for Pixiv login.")

    try:
        gppt_client = getter(headless=False)
        login_info = asyncio.run(gppt_client.login(headless=False))
    except Exception as err:
        err_text = str(err)
        if "ERR_PROXY_CONNECTION_FAILED" not in err_text:
            raise

        print("Detected proxy connection failure. Retrying without proxy env...")
        with without_proxy_env():
            gppt_client = getter(headless=False)
            login_info = asyncio.run(gppt_client.login(headless=False))

    refresh_token = None
    if hasattr(login_info, "get"):
        refresh_token = login_info.get("refresh_token")

    if not refresh_token:
        raise ValueError(
            f"gppt login succeeded but no refresh_token found: {login_info}"
        )

    return str(refresh_token)


def authenticate_api(api: AppPixivAPI) -> None:
    cached = load_auth_cache()
    if cached is not None:
        cached_refresh = str(cached.get("refresh_token", "")).strip()
        cached_cookies = cached.get("cookies")

        if isinstance(cached_cookies, dict) and cached_cookies:
            api.requests.cookies.update(cookiejar_from_dict(cached_cookies))

        if cached_refresh:
            try:
                print("Trying cached login token...")
                api.auth(refresh_token=cached_refresh)
                print("Cached login token is valid.")
                save_auth_cache(cached_refresh, api)
                return
            except Exception:
                print(
                    "Cached token expired/invalid. Re-authenticating via gppt browser..."
                )

    refresh_token = get_refresh_token_headful_gppt()
    api.auth(refresh_token=refresh_token)
    save_auth_cache(refresh_token, api)
    print(f"Auth cache updated: {AUTH_CACHE_PATH}")


def parse_tags(raw_tags: str) -> list[str]:
    if not raw_tags.strip():
        return []
    return [tag.strip() for tag in raw_tags.split(",") if tag.strip()]


def parse_scopes(raw_workspace: str) -> list[RestrictType]:
    workspace = raw_workspace.strip().lower()
    if workspace == "both":
        return ["public", "private"]
    if workspace == "private":
        return ["private"]
    if workspace == "public":
        return ["public"]
    return ["public"]


def write_cleanup_log(
    log_path: str,
    tags_by_scope: dict[str, set[str]],
    cancelled_entries: list[tuple[int | str, str, int | str]],
) -> None:
    with open(log_path, "w", encoding="utf-8") as log_file:
        log_file.write("# Tag\n")
        public_tags = tags_by_scope.get("public", set())
        private_tags = tags_by_scope.get("private", set())
        log_file.write(f"public: {','.join(sorted(public_tags))}\n")
        log_file.write(f"private: {','.join(sorted(private_tags))}\n")
        log_file.write("# Cancelled\n")
        log_file.write("id | name(title) | author(id)\n")
        for illust_id, title, author_id in cancelled_entries:
            log_file.write(f"{illust_id} | {title} | {author_id}\n")


def is_deleted_or_non_public(illust: Any) -> bool:
    visible = getattr(illust, "visible", True)
    if isinstance(visible, bool) and not visible:
        return True

    restrict_value = getattr(illust, "restrict", None)
    if restrict_value in {1, "private"}:
        return True

    is_unlisted = getattr(illust, "is_unlisted", False)
    if isinstance(is_unlisted, bool) and is_unlisted:
        return True

    if getattr(illust, "user", None) is None:
        return True

    return False


def scan_all_bookmarks(
    api: AppPixivAPI,
    restrict: str = "public",
    delay: float = 1.5,
    page_delay: float = 0.8,
    dlevel: str = "Normal",
    ctag: list[str] | None = None,
    log_path: str = "cleanup.log",
) -> None:
    tags = {"AI"}
    if ctag:
        tags.update(ctag)
    match_tags = {tag.lower() for tag in tags}

    scopes = parse_scopes(restrict)
    dlevel_code = 1 if dlevel.strip().lower() == "advance" else 2
    cancelled_entries: list[tuple[int | str, str, int | str]] = []
    tags_by_scope: dict[str, set[str]] = {
        "public": set(tags),
        "private": set(tags),
    }

    for scope in scopes:
        resp = api.user_bookmarks_illust(api.user_id, restrict=scope)
        page = 1

        while resp:
            illusts = resp.illusts or []
            print(f"[{scope} | p.{page}] {len(illusts)} works in total")

            ai_works = []
            for illust in illusts:
                illust_tags_raw = {
                    str(getattr(t, "name", "")).strip()
                    for t in getattr(illust, "tags", [])
                    if str(getattr(t, "name", "")).strip()
                }
                tags_by_scope.setdefault(scope, set()).update(illust_tags_raw)
                illust_tags = {tag.lower() for tag in illust_tags_raw}
                matches_tag = bool(match_tags.intersection(illust_tags))
                matches_ai_tag = "ai" in illust_tags
                matches_ai_level = getattr(illust, "illust_ai_type", 0) == dlevel_code
                matches_deleted_or_non_public = is_deleted_or_non_public(illust)
                if (
                    matches_tag
                    or matches_ai_tag
                    or matches_ai_level
                    or matches_deleted_or_non_public
                ):
                    ai_works.append(illust)

            if ai_works:
                for illust in ai_works:
                    print(f"-> Cancelled ID={illust.id}, title: {illust.title}")
                    author = getattr(illust, "user", None)
                    author_id = getattr(author, "id", "unknown")
                    title = str(getattr(illust, "title", "")).replace("\n", " ").strip()
                    cancelled_entries.append((illust.id, title, author_id))
                    api.illust_bookmark_delete(illust.id)
                    time.sleep(delay)
            else:
                print("No matching content on this page")

            time.sleep(page_delay)

            if resp.next_url:
                next_qs = api.parse_qs(resp.next_url)
                resp = api.user_bookmarks_illust(**next_qs)
                page += 1
            else:
                print(f"{scope.capitalize()} scan is done")
                break

    write_cleanup_log(
        log_path=log_path,
        tags_by_scope=tags_by_scope,
        cancelled_entries=cancelled_entries,
    )
    print(f"Cleanup log written to: {log_path}")


def main() -> None:
    print("Better-Bookmarks CLI")
    print("Auth mode: gppt headful browser login only")

    api = AppPixivAPI()
    authenticate_api(api)

    level = input("AI level [Normal/Advance] (default: Normal): ").strip() or "Normal"
    workspace = (
        input("Workspace [Public/Private/Both] (default: Public): ").strip() or "Public"
    )
    tags_raw = input("Extra tags to match (comma-separated, optional): ")
    log_path = f"cleanup_{datetime.now().strftime('%Y%m%d_%H%M%S')}.log"

    scan_all_bookmarks(
        api=api,
        restrict=workspace,
        dlevel=level,
        ctag=parse_tags(tags_raw),
        log_path=log_path,
    )


if __name__ == "__main__":
    main()
