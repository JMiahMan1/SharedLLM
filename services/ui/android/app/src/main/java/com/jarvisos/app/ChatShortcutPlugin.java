package com.jarvisos.app;

import android.content.Context;
import android.content.Intent;
import android.graphics.Bitmap;
import android.graphics.BitmapFactory;
import android.graphics.Canvas;
import android.graphics.Color;
import android.graphics.Paint;
import android.graphics.Rect;
import android.net.Uri;
import android.util.Base64;

import androidx.core.app.Person;
import androidx.core.content.pm.ShortcutInfoCompat;
import androidx.core.content.pm.ShortcutManagerCompat;
import androidx.core.graphics.drawable.IconCompat;

import com.getcapacitor.JSArray;
import com.getcapacitor.JSObject;
import com.getcapacitor.Plugin;
import com.getcapacitor.PluginCall;
import com.getcapacitor.PluginMethod;
import com.getcapacitor.annotation.CapacitorPlugin;

import org.json.JSONObject;

import java.util.ArrayList;
import java.util.Collections;
import java.util.HashMap;
import java.util.HashSet;
import java.util.List;
import java.util.Map;
import java.util.Set;

/** Home-screen pins and launcher shortcuts for chats, games and Music. */
@CapacitorPlugin(name = "JarvisChatShortcut")
public class ChatShortcutPlugin extends Plugin {
    static final String ID_PREFIX = "chat:";
    static final String PATH_PREFIX = "/family?chat=";
    static final int MAX_DYNAMIC = 4;
    /** Adaptive icon canvas: 108dp at 4x. Every launcher shows the middle 72dp. */
    static final int ICON_PX = 432;
    static final int VISIBLE_PX = 288;

    @PluginMethod
    public void supported(PluginCall call) {
        JSObject ret = new JSObject();
        ret.put("supported", ShortcutManagerCompat.isRequestPinShortcutSupported(getContext()));
        call.resolve(ret);
    }

    @PluginMethod
    public void pin(PluginCall call) {
        pin(call, true);
    }

    /** Pin an icon without adding another entry to the long-press list. */
    @PluginMethod
    public void pinIcon(PluginCall call) {
        pin(call, false);
    }

    private void pin(PluginCall call, boolean publish) {
        String id = call.getString("id", "");
        String label = call.getString("label", "");
        String path = call.getString("path", "");
        if (!validId(id) || !validPath(path) || label == null || label.trim().isEmpty()) {
            call.reject("A shortcut needs an id, a name and an allowed page");
            return;
        }
        Context ctx = getContext();
        try {
            int colour = parseColour(call.getString("color", ""));
            int colourTo = parseColourTo(call.getString("colorTo", ""), colour,
                ShortcutPaths.validGameId(id));
            ShortcutInfoCompat info = build(ctx, id, label.trim(), path, colour, colourTo,
                call.getString("monogram", ""), call.getString("emoji", ""),
                decode(call.getString("icon", "")), publish && ShortcutPaths.validChatId(id), 0);
            if (publish && dynamicCap(ctx) > 0) {
                keepRoomFor(ctx, id);
                ShortcutManagerCompat.pushDynamicShortcut(ctx, info);
                publishDynamicGames(ctx);
            }

            JSObject ret = new JSObject();
            if (isPinned(ctx, id)) {
                ShortcutManagerCompat.enableShortcuts(ctx, Collections.singletonList(info));
                ShortcutManagerCompat.updateShortcuts(ctx, Collections.singletonList(info));
                ret.put("updated", true);
                ret.put("requested", false);
            } else if (ShortcutManagerCompat.isRequestPinShortcutSupported(ctx)) {
                ret.put("updated", false);
                ret.put("requested", ShortcutManagerCompat.requestPinShortcut(ctx, info, null));
            } else {
                ret.put("updated", false);
                ret.put("requested", false);
            }
            call.resolve(ret);
        } catch (Exception e) {
            call.reject("Could not add the shortcut: " + e.getMessage());
        }
    }

    /** Keep a chat in the picker and the long-press list without asking to pin it. */
    @PluginMethod
    public void offer(PluginCall call) {
        String id = call.getString("id", "");
        String label = call.getString("label", "");
        String path = call.getString("path", "");
        if (!ShortcutPaths.validChatId(id) || !ShortcutPaths.validChatPath(path)
                || label == null || label.trim().isEmpty()) {
            call.reject("A chat shortcut needs a chat id, a name and a chat page");
            return;
        }
        Context ctx = getContext();
        try {
            int colour = parseColour(call.getString("color", ""));
            String monogram = call.getString("monogram", "");
            Bitmap picture = decode(call.getString("icon", ""));
            ChatShortcutStore.put(ctx, id, label.trim(), path, colour, monogram, picture);
            ShortcutInfoCompat info = build(ctx, id, label.trim(), path, colour, monogram, picture);
            if (dynamicCap(ctx) > 0) {
                keepRoomFor(ctx, id);
                ShortcutManagerCompat.pushDynamicShortcut(ctx, info);
                publishDynamicGames(ctx);
            }
            if (isPinned(ctx, id)) ShortcutManagerCompat.updateShortcuts(ctx, Collections.singletonList(info));
            call.resolve();
        } catch (Exception e) {
            call.reject("Could not offer the shortcut: " + e.getMessage());
        }
    }

    /** Upsert the two game shelves, then fit recent games and chats into the launcher cap. */
    @PluginMethod
    public void publishGames(PluginCall call) {
        JSArray games = call.getArray("games");
        if (games == null) {
            call.reject("Games must be a list");
            return;
        }
        Context ctx = getContext();
        try {
            List<GameShortcut> shelf = gamesFrom(games);
            for (GameShortcut game : shelf) GameShortcutStore.put(ctx, game);
            publishDynamicGames(ctx);
            updatePinnedGames(ctx);
            call.resolve();
        } catch (Exception e) {
            call.reject("Could not publish game shortcuts: " + e.getMessage());
        }
    }

    /**
     * "Add all games to home screen": ask the launcher to pin every game it
     * does not already have, one after another. Each pin shows the launcher's
     * own confirmation; progress is reported as each request goes out.
     */
    @PluginMethod
    public void pinAll(PluginCall call) {
        JSArray rows = call.getArray("games");
        if (rows == null) {
            call.reject("Games must be a list");
            return;
        }
        Context ctx = getContext();
        try {
            List<GameShortcut> shelf = gamesFrom(rows);
            for (GameShortcut game : shelf) GameShortcutStore.put(ctx, game);
            List<GameShortcut> unique = GameShortcutPlanner.unique(shelf);
            publishDynamicGames(ctx);

            Set<String> pinned = new HashSet<>();
            for (ShortcutInfoCompat shortcut : ShortcutManagerCompat.getShortcuts(
                    ctx, ShortcutManagerCompat.FLAG_MATCH_PINNED)) {
                pinned.add(shortcut.getId());
            }
            List<GameShortcut> missing = GameShortcutPlanner.missing(unique, pinned);
            int requested = 0;
            if (ShortcutManagerCompat.isRequestPinShortcutSupported(ctx)) {
                for (int i = 0; i < missing.size(); i++) {
                    GameShortcut game = missing.get(i);
                    if (ShortcutManagerCompat.requestPinShortcut(ctx, buildGame(ctx, game), null)) {
                        requested++;
                    }
                    JSObject progress = new JSObject();
                    progress.put("done", i + 1);
                    progress.put("total", missing.size());
                    progress.put("label", game.name);
                    notifyListeners("pinAllProgress", progress);
                }
            }
            JSObject ret = new JSObject();
            ret.put("total", unique.size());
            ret.put("missing", missing.size());
            ret.put("requested", requested);
            ret.put("skipped", unique.size() - missing.size());
            call.resolve(ret);
        } catch (Exception e) {
            call.reject("Could not add the game icons: " + e.getMessage());
        }
    }

    /** The game rows a publish or "add all" call carries, in shelf order. */
    private static List<GameShortcut> gamesFrom(JSArray rows) {
        List<GameShortcut> games = new ArrayList<>();
        for (int i = 0; i < rows.length(); i++) {
            JSONObject row = rows.optJSONObject(i);
            if (row == null) continue;
            int colour = parseColour(row.optString("color"));
            games.add(new GameShortcut(
                row.optString("slug"), row.optString("name"), row.optString("emoji"),
                colour, parseColourTo(row.optString("colorTo"), colour, true),
                row.optLong("plays"), row.optLong("lastPlayed"), i));
        }
        return games;
    }

    @PluginMethod
    public void disable(PluginCall call) {
        String id = call.getString("id", "");
        if (!ShortcutPaths.validChatId(id)) {
            call.reject("Not a chat shortcut");
            return;
        }
        String message = call.getString("message", "This chat is no longer available");
        List<String> ids = Collections.singletonList(id);
        ChatShortcutStore.remove(getContext(), id);
        try {
            ShortcutManagerCompat.disableShortcuts(getContext(), ids, message);
            ShortcutManagerCompat.removeLongLivedShortcuts(getContext(), ids);
            publishDynamicGames(getContext());
        } catch (Exception ignored) {
            // Nothing pinned or published for it.
        }
        call.resolve();
    }

    static boolean validId(String id) {
        return ShortcutPaths.validId(id);
    }

    static boolean validPath(String path) {
        return ShortcutPaths.validPath(path);
    }

    static ShortcutInfoCompat build(Context ctx, String id, String label, String path, int colour,
                                    String monogram, Bitmap picture) {
        return build(ctx, id, label, path, colour, colour, monogram, "", picture, true, 0);
    }

    static ShortcutInfoCompat build(Context ctx, String id, String label, String path, int colour,
                                    String monogram, String emoji, Bitmap picture) {
        return build(ctx, id, label, path, colour, colour, monogram, emoji, picture, true, 0);
    }

    static ShortcutInfoCompat build(Context ctx, String id, String label, String path, int colour,
                                    String monogram, Bitmap picture, boolean conversation) {
        return build(ctx, id, label, path, colour, colour, monogram, "", picture, conversation, 0);
    }

    static ShortcutInfoCompat build(Context ctx, String id, String label, String path, int colour,
                                    String monogram, String emoji, Bitmap picture, boolean conversation) {
        return build(ctx, id, label, path, colour, colour, monogram, emoji, picture, conversation, 0);
    }

    private static ShortcutInfoCompat build(Context ctx, String id, String label, String path,
                                            int colour, int colourTo, String monogram, String emoji,
                                            Bitmap picture, boolean conversation, int rank) {
        IconCompat icon = IconCompat.createWithAdaptiveBitmap(
            iconBitmap(picture, colour, colourTo, monogram, emoji, label));
        Intent intent = new Intent(ctx, MainActivity.class)
            .setAction(Intent.ACTION_VIEW)
            .setData(Uri.parse("jarvis://open" + path))
            .putExtra(PushNotifier.EXTRA_OPEN_PATH, path)
            .addFlags(Intent.FLAG_ACTIVITY_SINGLE_TOP | Intent.FLAG_ACTIVITY_CLEAR_TOP);
        ShortcutInfoCompat.Builder builder = new ShortcutInfoCompat.Builder(ctx, id)
            .setShortLabel(label)
            .setLongLabel(label)
            .setIcon(icon)
            .setIntent(intent)
            .setRank(rank);
        if (conversation) {
            Person person = new Person.Builder().setName(label).setKey(id).setIcon(icon).build();
            builder.setPerson(person).setIsConversation().setLongLived(true);
        }
        return builder.build();
    }

    static ShortcutInfoCompat buildGame(Context ctx, GameShortcut game) {
        return buildGame(ctx, game, 0);
    }

    /** The game's own shelf row, rebuilt with its place in the launcher list. */
    static ShortcutInfoCompat buildGame(Context ctx, GameShortcut game, int rank) {
        return build(ctx, game.id(), game.name, game.path(), game.colour, game.colourTo,
            "", game.emoji, null, false, rank);
    }

    /** The chat the phone kept for the launcher list, rebuilt with its place in it. */
    static ShortcutInfoCompat buildChat(Context ctx, ChatShortcutStore.Entry chat, int rank) {
        return build(ctx, chat.id, chat.label, chat.path, chat.colour, chat.colour,
            chat.monogram, "", ChatShortcutStore.picture(ctx, chat.id), true, rank);
    }

    /** The same chat icon drawn round at `size` px, for the chat picker. */
    static Bitmap roundIcon(Bitmap picture, int colour, String monogram, String label, int size) {
        Bitmap full = iconBitmap(picture, colour, colour, monogram, "", label);
        int inset = (ICON_PX - VISIBLE_PX) / 2;
        Bitmap out = Bitmap.createBitmap(size, size, Bitmap.Config.ARGB_8888);
        Canvas canvas = new Canvas(out);
        Paint paint = new Paint(Paint.ANTI_ALIAS_FLAG | Paint.FILTER_BITMAP_FLAG);
        canvas.drawCircle(size / 2f, size / 2f, size / 2f, paint);
        paint.setXfermode(new android.graphics.PorterDuffXfermode(android.graphics.PorterDuff.Mode.SRC_IN));
        canvas.drawBitmap(full, new Rect(inset, inset, ICON_PX - inset, ICON_PX - inset),
            new Rect(0, 0, size, size), paint);
        return out;
    }

    private static void publishDynamicGames(Context ctx) {
        List<ShortcutInfoCompat> existing = ShortcutManagerCompat.getDynamicShortcuts(ctx);
        List<String> chatIds = new ArrayList<>();
        Map<String, ShortcutInfoCompat> published = new HashMap<>();
        for (ShortcutInfoCompat shortcut : existing) {
            published.put(shortcut.getId(), shortcut);
            if (ShortcutPaths.validChatId(shortcut.getId())) chatIds.add(shortcut.getId());
        }
        // Chats are rebuilt from what the phone kept for the picker, not from
        // the shortcut the launcher holds: copying that one is restricted to
        // AndroidX itself, and this keeps the name, page, icon and rank ours.
        Map<String, ChatShortcutStore.Entry> chats = new HashMap<>();
        for (ChatShortcutStore.Entry chat : ChatShortcutStore.list(ctx)) chats.put(chat.id, chat);
        List<GameShortcut> games = GameShortcutStore.list(ctx);
        Map<String, GameShortcut> byId = new HashMap<>();
        for (GameShortcut game : games) byId.put(game.id(), game);
        int cap = dynamicCap(ctx);
        List<String> ids = GameShortcutPlanner.ids(games, chatIds, cap, System.currentTimeMillis());
        if (ids.isEmpty()) {
            // Notifications keep section shortcuts, so a game list rebuild must not drop them.
            List<ShortcutInfoCompat> keep = new ArrayList<>();
            for (ShortcutInfoCompat shortcut : existing) {
                if (shortcut.getId().startsWith(AppSections.SHORTCUT_PREFIX) && keep.size() < cap) {
                    keep.add(shortcut);
                }
            }
            ShortcutManagerCompat.setDynamicShortcuts(ctx, keep);
            return;
        }
        List<ShortcutInfoCompat> shortcuts = new ArrayList<>();
        for (int rank = 0; rank < ids.size(); rank++) {
            String id = ids.get(rank);
            ShortcutInfoCompat shortcut;
            if (byId.containsKey(id)) {
                shortcut = buildGame(ctx, byId.get(id), rank);
            } else if (chats.containsKey(id)) {
                shortcut = buildChat(ctx, chats.get(id), rank);
            } else {
                // Pinned before it was ever offered: keep what is published.
                shortcut = published.get(id);
            }
            if (shortcut != null) shortcuts.add(shortcut);
        }
        // A section shortcut published for a notification stays, when a slot is left.
        for (ShortcutInfoCompat shortcut : existing) {
            if (shortcuts.size() >= cap) break;
            if (!shortcut.getId().startsWith(AppSections.SHORTCUT_PREFIX)) continue;
            boolean present = false;
            for (ShortcutInfoCompat added : shortcuts) {
                if (added.getId().equals(shortcut.getId())) {
                    present = true;
                    break;
                }
            }
            if (!present) shortcuts.add(shortcut);
        }
        ShortcutManagerCompat.setDynamicShortcuts(ctx, shortcuts);
    }

    private static void updatePinnedGames(Context ctx) {
        Set<String> pinned = new HashSet<>();
        for (ShortcutInfoCompat shortcut : ShortcutManagerCompat.getShortcuts(
                ctx, ShortcutManagerCompat.FLAG_MATCH_PINNED)) {
            pinned.add(shortcut.getId());
        }
        List<ShortcutInfoCompat> updates = new ArrayList<>();
        for (GameShortcut game : GameShortcutStore.list(ctx)) {
            if (pinned.contains(game.id())) updates.add(buildGame(ctx, game));
        }
        if (!updates.isEmpty()) ShortcutManagerCompat.updateShortcuts(ctx, updates);
    }

    private static boolean isPinned(Context ctx, String id) {
        for (ShortcutInfoCompat s : ShortcutManagerCompat.getShortcuts(
                ctx, ShortcutManagerCompat.FLAG_MATCH_PINNED)) {
            if (id.equals(s.getId())) return true;
        }
        return false;
    }

    /** Static Music shortcuts occupy launcher slots but are not in the dynamic list. */
    private static int dynamicCap(Context ctx) {
        int launcherCap = ShortcutManagerCompat.getMaxShortcutCountPerActivity(ctx);
        int manifest = ShortcutManagerCompat.getShortcuts(
            ctx, ShortcutManagerCompat.FLAG_MATCH_MANIFEST).size();
        return GameShortcutPlanner.cap(launcherCap, manifest, MAX_DYNAMIC);
    }

    private static void keepRoomFor(Context ctx, String id) {
        int cap = dynamicCap(ctx);
        List<ShortcutInfoCompat> dynamic = new ArrayList<>(ShortcutManagerCompat.getDynamicShortcuts(ctx));
        for (ShortcutInfoCompat s : dynamic) {
            if (id.equals(s.getId()) && dynamic.size() <= cap) return;
        }
        List<String> drop = new ArrayList<>();
        while (dynamic.size() - drop.size() >= cap && dynamic.size() > drop.size()) {
            ShortcutInfoCompat oldest = null;
            for (ShortcutInfoCompat s : dynamic) {
                if (drop.contains(s.getId())) continue;
                if (oldest == null || s.getLastChangedTimestamp() < oldest.getLastChangedTimestamp()) oldest = s;
            }
            if (oldest == null) break;
            drop.add(oldest.getId());
        }
        if (cap <= 0) {
            drop.clear();
            for (ShortcutInfoCompat shortcut : dynamic) drop.add(shortcut.getId());
        }
        if (!drop.isEmpty()) ShortcutManagerCompat.removeDynamicShortcuts(ctx, drop);
    }

    private static Bitmap decode(String base64) {
        if (base64 == null || base64.isEmpty()) return null;
        try {
            byte[] bytes = Base64.decode(base64, Base64.DEFAULT);
            return BitmapFactory.decodeByteArray(bytes, 0, bytes.length);
        } catch (IllegalArgumentException e) {
            return null;
        }
    }

    static int parseColour(String value) {
        if (validColour(value)) return Color.parseColor(value);
        return 0xFF6D28D9;
    }

    private static int parseColourTo(String value, int colour, boolean game) {
        if (validColour(value)) return Color.parseColor(value);
        return game ? GameIconArt.gradientEnd(colour) : colour;
    }

    private static boolean validColour(String value) {
        return value != null && value.matches("#[0-9a-fA-F]{6}");
    }

    private static Bitmap iconBitmap(Bitmap picture, int colour, int colourTo,
                                     String monogram, String emoji, String label) {
        if (picture == null || picture.getWidth() <= 0 || picture.getHeight() <= 0) {
            return GameIconArt.bitmap(ICON_PX, VISIBLE_PX, colour, colourTo, emoji, monogram, label);
        }
        Bitmap out = Bitmap.createBitmap(ICON_PX, ICON_PX, Bitmap.Config.ARGB_8888);
        Canvas canvas = new Canvas(out);
        canvas.drawColor(colour);
        int side = Math.min(picture.getWidth(), picture.getHeight());
        Rect src = new Rect((picture.getWidth() - side) / 2, (picture.getHeight() - side) / 2,
            (picture.getWidth() + side) / 2, (picture.getHeight() + side) / 2);
        Rect dst = new Rect(0, 0, ICON_PX, ICON_PX);
        canvas.drawBitmap(picture, src, dst, new Paint(Paint.ANTI_ALIAS_FLAG | Paint.FILTER_BITMAP_FLAG));
        return out;
    }
}
