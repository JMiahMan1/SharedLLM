# services/execution/media_playback_service.py
"""
Unified MediaPlaybackService for routing media commands (play, transport, status)
to either local clients (browser, mobile) or hardware devices (via HA/MA).
"""
import logging
from datetime import UTC, datetime
from typing import Any

from services.execution import media_playback_registry as registry
from services.execution.entity_access import EntityPermissions
from services.execution.handlers import media as media_handler
from services.execution.handlers import media_status as media_status_handler
from services.execution.schemas import ExecutionResult, MediaPlayRequest, MediaStateSyncRequest, MediaStatusRequest, MediaTransportRequest

log = logging.getLogger("execution.media_playback_service")

# Single source of truth for targets that mean "this client plays locally"
# (was previously two divergent tuples: status only checked local/web_player,
# which left browser/android routed to the HA path, BUG-24).
LOCAL_PLAYER_ALIASES = frozenset({"local", "web_player", "browser", "android"})

# The app's web player reports itself every 15 s while it plays (and on every
# play/pause). A "playing" row older than this means the app was closed or the
# phone lost its connection mid-song -- it is not playing any more. A paused
# row is kept longer (it can be resumed), but not forever.
LOCAL_PLAYING_STALE_SECONDS = 120
LOCAL_PAUSED_STALE_SECONDS = 30 * 60


def _local_state_age_seconds(db_state: dict[str, Any]) -> float | None:
    """Seconds since the local player last reported, or None if unknown."""
    stamp = db_state.get("updated_at")
    if not stamp:
        return None
    try:
        updated = datetime.fromisoformat(str(stamp))
    except ValueError:
        return None
    if updated.tzinfo is None:
        updated = updated.replace(tzinfo=UTC)
    return (datetime.now(UTC) - updated).total_seconds()


def _local_state_is_live(db_state: dict[str, Any]) -> bool:
    """Whether a stored playing/paused local state still describes reality."""
    state = (db_state.get("state") or "idle").lower()
    age = _local_state_age_seconds(db_state)
    if age is None:
        return True
    if state in ("playing", "buffering"):
        return age <= LOCAL_PLAYING_STALE_SECONDS
    if state == "paused":
        return age <= LOCAL_PAUSED_STALE_SECONDS
    return True

class MediaPlaybackService:
    """
    Service to abstract differences between HA/MA and direct ABS API calls,
    routing play/transport intents to the correct target (local or hardware).
    """

    @staticmethod
    async def play(req: MediaPlayRequest) -> ExecutionResult:
        """Route a play intent to the correct provider and target."""
        ctx = req.user_context
        username = ctx.user or "default"

        # Determine target
        target = req.entity_id or ""
        is_local = target.lower() in LOCAL_PLAYER_ALIASES

        log.info(f"[MediaPlaybackService] Play request for user={username}, target={target} (local={is_local}), query={req.query}")

        # Detect media type
        media_type = media_handler.detect_media_type(req.query or req.media_content_id or "", req.media_type)

        if is_local:
            # For local target, persist the target and details, and return stream url/info
            state_data: dict[str, Any] = {
                "entity_id": "local",
                "state": "playing",
                "media_type": media_type,
                "query": req.query,
                "media_content_id": req.media_content_id,
                "volume_level": req.volume if req.volume is not None else 0.7,
                "is_volume_muted": False,
                "media_title": req.query or "Local Stream",
                "media_artist": "Web Player",
                "updated_at": registry.get_az_timestamp_str()
            }

            # If it's an audiobook, try to fetch meta from ABS for richer UI
            if media_type == "audiobook" and req.query:
                try:
                    from services.execution import abs_client
                    abs_url, abs_key, username_abs, password_abs = abs_client.resolve_abs_credentials(ctx)
                    if abs_url:
                        if not abs_key and (username_abs and password_abs):
                            abs_key = await abs_client.abs_login(abs_url, username_abs, password_abs)
                        if abs_key:
                            search_res = await abs_client.search_library(abs_url, abs_key, req.query, limit=1)
                            if search_res.get("book"):
                                book = search_res["book"][0].get("libraryItem", {})
                                meta = book.get("media", {}).get("metadata", {})
                                state_data["media_content_id"] = book.get("id")
                                state_data["media_title"] = meta.get("title", req.query)
                                state_data["media_artist"] = meta.get("authorName", "Unknown Author")
                                state_data["duration"] = book.get("media", {}).get("duration", 0.0)
                except Exception as e:
                    log.warning(f"[MediaPlaybackService] Failed to enrich ABS metadata: {e}")

            await registry.save_playback_state(username, state_data)
            return ExecutionResult(
                status="SUCCESS",
                message=f"Local playback initiated for '{state_data['media_title']}'",
                service="media_play",
                detail={
                    "target": "local",
                    "media_type": media_type,
                    "media_title": state_data["media_title"],
                    "media_artist": state_data["media_artist"],
                    "media_content_id": state_data["media_content_id"],
                    "duration": state_data.get("duration", 0.0)
                }
            )
        else:
            # Hardware target - resolve the entity, delegate first, and only
            # persist "playing" after the handler reports success (BUG-24).
            ha_url = ctx.ha_url or ""
            ha_token = ctx.ha_token or ""
            entity_id = await media_handler.resolve_entity(req, ha_url, ha_token, media_type)
            # Persist the playable target, not the announcement endpoint: the
            # same resolver handle_media_play uses keeps the registry and the
            # actual playback in step. A target that cannot play fails clearly
            # in the handler, and nothing is persisted for a failed play.
            try:
                from services.execution import playback_target

                resolution = await playback_target.map_to_playable(
                    entity_id, ctx, purpose="video" if media_type == "video" else None)
                resolution.log()
                entity_id = resolution.entity_id
            except Exception as e:
                log.warning(f"[MediaPlaybackService] playback target mapping skipped for '{entity_id}': {e}")
            result = await media_handler.handle_media_play(req)
            if result.status == "SUCCESS":
                await registry.save_playback_state(username, {
                    "entity_id": entity_id,
                    "state": "playing",
                    "media_type": media_type,
                    "query": req.query,
                    "media_content_id": req.media_content_id,
                    "updated_at": registry.get_az_timestamp_str()
                })
            return result

    @staticmethod
    async def transport(req: MediaTransportRequest) -> ExecutionResult:
        """Route a transport intent to the active target."""
        ctx = req.user_context
        username = ctx.user or "default"
        target = req.entity_id

        # If no target specified, look up active target in DB
        if not target:
            db_state = await registry.get_playback_state(username)
            target = (db_state.get("entity_id") or "local") if db_state else "local"

        is_local = target.lower() in LOCAL_PLAYER_ALIASES

        log.info(f"[MediaPlaybackService] Transport request user={username}, command={req.command}, target={target} (local={is_local})")

        if is_local:
            # Update local state in DB
            db_state = await registry.get_playback_state(username) or {}
            updated_fields: dict[str, Any] = {"entity_id": "local"}

            if req.command in ("pause", "stop"):
                updated_fields["state"] = "paused" if req.command == "pause" else "idle"
            elif req.command in ("play", "resume"):
                updated_fields["state"] = "playing"

            if req.command == "seek" and req.position is not None:
                updated_fields["position"] = req.position

            if req.command == "volume_set" and req.volume_level is not None:
                updated_fields["volume_level"] = req.volume_level
            elif req.command == "volume_up":
                current_vol = db_state.get("volume_level", 0.5)
                updated_fields["volume_level"] = min(current_vol + 0.1, 1.0)
            elif req.command == "volume_down":
                current_vol = db_state.get("volume_level", 0.5)
                updated_fields["volume_level"] = max(current_vol - 0.1, 0.0)

            # Merge and save
            for k, v in updated_fields.items():
                db_state[k] = v
            await registry.save_playback_state(username, db_state)

            return ExecutionResult(
                status="SUCCESS",
                message=f"Local playback command '{req.command}' executed.",
                service="media_transport"
            )
        else:
            # Delegate to HA handler
            return await media_handler.handle_media_transport(req)

    @staticmethod
    async def status(req: MediaStatusRequest, perms: EntityPermissions | None = None) -> ExecutionResult:
        """Get media status, merging local state with HA/MA active players.

        ``perms``: list only the hub players these permissions may view (None: unfiltered).
        """
        ctx = req.user_context
        username = ctx.user or "default"

        # Read the user's active playback target choice from DB
        db_state = await registry.get_playback_state(username)
        active_target = (db_state.get("entity_id") or "") if db_state else ""

        is_local = active_target.lower() in LOCAL_PLAYER_ALIASES

        log.debug(f"[MediaPlaybackService] Status request user={username}, active_target={active_target} (is_local={is_local})")

        # Get standard HA players status
        ha_res = await media_status_handler.handle_media_status(req, perms=perms)

        # If the active target choice is local, override the 'active' player with local state
        if is_local and db_state:
            stored_state = (db_state.get("state") or "idle").lower()
            stored_title = (db_state.get("media_title") or "").strip()
            stored_artist = (db_state.get("media_artist") or "").strip()
            web_player = {
                "entity_id": "web_player",
                "friendly_name": "Web Player",
                "state": stored_state,
                # No placeholder text: "Unknown Title" is what the app's headers
                # then rendered verbatim once the browser tab was long gone.
                "media_title": stored_title,
                "media_artist": stored_artist,
                "media_album": db_state.get("media_album", ""),
                "source": "local",
                "volume_level": db_state.get("volume_level", 0.7),
                "is_volume_muted": db_state.get("is_volume_muted", False),
                "position": db_state.get("position", 0.0),
                "duration": db_state.get("duration", 0.0),
                "media_content_id": db_state.get("media_content_id", ""),
                "media_type": db_state.get("media_type", "music")
            }

            detail = ha_res.detail or {}
            ha_active = detail.get("active")
            ha_available = detail.get("available") or []
            if ha_active:
                ha_available.insert(0, ha_active)

            # A registered-but-idle browser player is a *target*, not now playing.
            # Reporting it as active is what put "Unknown / Unknown Artist / Web
            # Player" on the dashboard and in the voice summary for every user
            # whose chosen target is the browser and whose tab had closed.
            is_now_playing = (
                stored_state in ("playing", "paused", "buffering")
                and bool(stored_title)
                and _local_state_is_live(db_state)
            )
            if is_now_playing:
                detail["active"] = web_player
                detail["available"] = ha_available
                detail["all_players"] = [web_player, *ha_available]
                vol_pct = int(web_player["volume_level"] * 100)
                ha_res.message = (
                    f"**Currently Playing (Local):**\n"
                    f"- **Web Player**: {web_player['media_title']} - {web_player['media_artist']} ({web_player['state']}) | Vol: {vol_pct}%"
                )
            else:
                # Keep the browser player selectable, but do not claim it is
                # playing: fall back to whatever Home Assistant really has active.
                if web_player["entity_id"] not in [p.get("entity_id") for p in ha_available]:
                    ha_available.insert(0, web_player)
                detail["active"] = ha_active
                detail["available"] = ha_available
                detail["all_players"] = ha_available
                if ha_active:
                    vol_str = (
                        f" | Vol: {round(ha_active['volume_level'] * 100)}%"
                        if ha_active.get("volume_level") is not None
                        else ""
                    )
                    ha_res.message = (
                        f"**Currently Playing:**\n- **{ha_active['friendly_name']}**: "
                        f"{ha_active['media_title'] or ha_active['source'] or ha_active['state']}{vol_str}"
                    )
                else:
                    ha_res.message = "No media players are currently active."

            ha_res.detail = detail
        elif active_target and ha_res.detail:
            # If target is specific HA player, make sure it is selected as the 'active' one in response
            detail = ha_res.detail
            all_players = detail.get("all_players") or []
            target_player = next((p for p in all_players if p.get("entity_id") == active_target), None)
            if target_player:
                # Set as active
                detail["active"] = target_player
                # Remove from available if it was there
                detail["available"] = [p for p in detail.get("available", []) if p.get("entity_id") != active_target]
                ha_res.detail = detail

                # Format message
                vol_str = f" | Vol: {round(target_player['volume_level'] * 100)}%" if target_player.get('volume_level') is not None else ""
                ha_res.message = f"**Currently Playing:**\n- **{target_player['friendly_name']}**: {target_player['media_title'] or target_player['source'] or target_player['state']}{vol_str}"

        return ha_res

    @staticmethod
    async def sync_local(req: MediaStateSyncRequest) -> ExecutionResult:
        """Sync a local playback state from client to database."""
        username = req.user_context.user or "default"
        reported_local = (req.entity_id or "local").lower() in LOCAL_PLAYER_ALIASES
        if reported_local and (req.state or "idle").lower() not in ("playing", "buffering"):
            # The web player pausing or going idle (often *because* the person
            # just picked a speaker) must not take the "chosen device" back from
            # that speaker. Only starting playback makes the web player the target.
            current = await registry.get_playback_state(username) or {}
            current_target = (current.get("entity_id") or "").lower()
            if current_target and current_target not in LOCAL_PLAYER_ALIASES:
                return ExecutionResult(
                    status="SUCCESS",
                    message="Local player is not the chosen target; state not recorded.",
                    service="media_sync_local",
                )
        state_data = {
            "entity_id": req.entity_id or "local",
            "state": req.state or "idle",
            "media_type": req.media_type,
            "query": req.query,
            "media_content_id": req.media_content_id,
            "position": req.position or 0.0,
            "duration": req.duration or 0.0,
            "media_title": req.media_title,
            "media_artist": req.media_artist,
            "media_album": req.media_album,
            "queue": req.queue or []
        }
        if req.volume_level is not None:
            state_data["volume_level"] = req.volume_level
        if req.is_volume_muted is not None:
            state_data["is_volume_muted"] = req.is_volume_muted

        success = await registry.save_playback_state(username, state_data)
        if success:
            return ExecutionResult(
                status="SUCCESS",
                message="Local playback state synced.",
                service="media_sync_local"
            )
        return ExecutionResult(
            status="FAILURE",
            message="Failed to sync local playback state.",
            service="media_sync_local"
        )
