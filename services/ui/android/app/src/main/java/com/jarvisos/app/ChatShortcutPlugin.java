package com.jarvisos.app;

import android.content.Context;
import android.content.Intent;
import android.graphics.Bitmap;
import android.graphics.BitmapFactory;
import android.graphics.Canvas;
import android.graphics.Color;
import android.graphics.Paint;
import android.graphics.Rect;
import android.graphics.Typeface;
import android.net.Uri;
import android.util.Base64;
import androidx.core.app.Person;
import androidx.core.content.pm.ShortcutInfoCompat;
import androidx.core.content.pm.ShortcutManagerCompat;
import androidx.core.graphics.drawable.IconCompat;
import com.getcapacitor.JSObject;
import com.getcapacitor.Plugin;
import com.getcapacitor.PluginCall;
import com.getcapacitor.PluginMethod;
import com.getcapacitor.annotation.CapacitorPlugin;
import java.util.ArrayList;
import java.util.Collections;
import java.util.List;

/**
 * Home-screen shortcuts (JS: JarvisChatShortcut).
 *
 * <p>Originally chat conversations only; now also one game on the Family
 * Games shelf and the Music page. A pinned shortcut shows a name and picture
 * (or initials on a colour) and opens MainActivity with the page in
 * {@link PushNotifier#EXTRA_OPEN_PATH}, exactly as a notification tap does.
 *
 * <p>A conversation is also published as a long-lived conversation shortcut,
 * so it is on a long-press of the Jarvis icon. Games and Music are pinned only:
 * they do not take the few long-press slots chat relies on.
 *
 * <p>A shortcut carries a name, a picture and an allow-listed page only: never
 * message text and never an arbitrary URL.
 */
@CapacitorPlugin(name = "JarvisChatShortcut")
public class ChatShortcutPlugin extends Plugin {

    /** Ids are "chat:" plus the conversation's token, so adding again updates rather than duplicates. */
    static final String ID_PREFIX = "chat:";
    /** A conversation in the Family hub (kept for older callers). */
    static final String PATH_PREFIX = "/family?chat=";
    /** Long-press lists stay short; Android also caps them (getMaxShortcutCountPerActivity). */
    static final int MAX_DYNAMIC = 4;
    /** Adaptive icon canvas: 108dp at 4x. The launcher shows the middle 72dp. */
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
        String id = call.getString("id", "");
        String label = call.getString("label", "");
        String path = call.getString("path", "");
        if (!validId(id) || !validPath(path) || label == null || label.trim().isEmpty()) {
            call.reject("A shortcut needs an id, a name and an allowed page");
            return;
        }
        Context ctx = getContext();
        try {
            ShortcutInfoCompat info = build(ctx, id, label.trim(), path,
                    parseColour(call.getString("color", "")),
                    call.getString("monogram", ""),
                    decode(call.getString("icon", "")), true);
            keepRoomFor(ctx, id);
            ShortcutManagerCompat.pushDynamicShortcut(ctx, info);

            JSObject ret = new JSObject();
            if (isPinned(ctx, id)) {
                // On the home screen already (perhaps greyed out after a delete): bring it back up to date.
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

    /**
     * Pin a game or the Music page without publishing it in the long-press
     * list. A game icon is a home-screen app icon of its own; it should not
     * push a conversation out of the few long-press slots.
     */
    @PluginMethod
    public void pinIcon(PluginCall call) {
        String id = call.getString("id", "");
        String label = call.getString("label", "");
        String path = call.getString("path", "");
        if (!validId(id) || !validPath(path) || label == null || label.trim().isEmpty()) {
            call.reject("A shortcut needs an id, a name and an allowed page");
            return;
        }
        Context ctx = getContext();
        try {
            ShortcutInfoCompat info = build(ctx, id, label.trim(), path,
                    parseColour(call.getString("color", "")),
                    call.getString("monogram", ""),
                    decode(call.getString("icon", "")), false);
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

    /**
     * A chat was opened: keep it for the launcher's widget list ("Jarvis chat",
     * ChatShortcutPickerActivity) and the long-press list on the Jarvis icon,
     * without asking to pin anything.
     */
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
            keepRoomFor(ctx, id);
            ShortcutManagerCompat.pushDynamicShortcut(ctx, info);
            if (isPinned(ctx, id)) ShortcutManagerCompat.updateShortcuts(ctx, Collections.singletonList(info));
            call.resolve();
        } catch (Exception e) {
            call.reject("Could not offer the shortcut: " + e.getMessage());
        }
    }

    /** The conversation is gone: the pinned shortcut greys out with the message, and leaves the long-press list. */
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
        return build(ctx, id, label, path, colour, monogram, picture, true);
    }

    static ShortcutInfoCompat build(Context ctx, String id, String label, String path, int colour,
                                            String monogram, Bitmap picture, boolean conversation) {
        IconCompat icon = IconCompat.createWithAdaptiveBitmap(iconBitmap(picture, colour, monogram, label));
        Intent intent = new Intent(ctx, MainActivity.class)
                .setAction(Intent.ACTION_VIEW)
                // One data URI per shortcut, like a notification's, so two are never merged.
                .setData(Uri.parse("jarvis://open" + path))
                .putExtra(PushNotifier.EXTRA_OPEN_PATH, path)
                // MainActivity is singleTask: a running Jarvis gets onNewIntent and opens the page.
                .addFlags(Intent.FLAG_ACTIVITY_SINGLE_TOP | Intent.FLAG_ACTIVITY_CLEAR_TOP);
        ShortcutInfoCompat.Builder builder = new ShortcutInfoCompat.Builder(ctx, id)
                .setShortLabel(label)
                .setLongLabel(label)
                .setIcon(icon)
                .setIntent(intent)
                .setRank(0);
        if (conversation) {
            Person person = new Person.Builder().setName(label).setKey(id).setIcon(icon).build();
            builder.setPerson(person).setIsConversation().setLongLived(true);
        }
        return builder.build();
    }

    /** The same icon drawn round at `size` px, for the picker's list. */
    static Bitmap roundIcon(Bitmap picture, int colour, String monogram, String label, int size) {
        Bitmap full = iconBitmap(picture, colour, monogram, label);
        int inset = (ICON_PX - VISIBLE_PX) / 2;
        Bitmap out = Bitmap.createBitmap(size, size, Bitmap.Config.ARGB_8888);
        Canvas canvas = new Canvas(out);
        Paint paint = new Paint(Paint.ANTI_ALIAS_FLAG | Paint.FILTER_BITMAP_FLAG);
        canvas.drawCircle(size / 2f, size / 2f, size / 2f, paint);
        paint.setXfermode(new android.graphics.PorterDuffXfermode(android.graphics.PorterDuff.Mode.SRC_IN));
        canvas.drawBitmap(full, new Rect(inset, inset, ICON_PX - inset, ICON_PX - inset), new Rect(0, 0, size, size), paint);
        return out;
    }

    /** Whether the launcher already has this shortcut on the home screen. */
    private static boolean isPinned(Context ctx, String id) {
        for (ShortcutInfoCompat s : ShortcutManagerCompat.getShortcuts(ctx, ShortcutManagerCompat.FLAG_MATCH_PINNED)) {
            if (id.equals(s.getId())) return true;
        }
        return false;
    }

    /** Keeps the long-press list within its cap by dropping the conversation added longest ago. */
    private static void keepRoomFor(Context ctx, String id) {
        int cap = Math.max(1, Math.min(MAX_DYNAMIC, ShortcutManagerCompat.getMaxShortcutCountPerActivity(ctx)));
        List<ShortcutInfoCompat> dynamic = new ArrayList<>(ShortcutManagerCompat.getDynamicShortcuts(ctx));
        for (ShortcutInfoCompat s : dynamic) {
            if (id.equals(s.getId())) return;
        }
        List<String> drop = new ArrayList<>();
        while (dynamic.size() - drop.size() >= cap) {
            ShortcutInfoCompat oldest = null;
            for (ShortcutInfoCompat s : dynamic) {
                if (drop.contains(s.getId())) continue;
                if (oldest == null || s.getLastChangedTimestamp() < oldest.getLastChangedTimestamp()) oldest = s;
            }
            if (oldest == null) break;
            drop.add(oldest.getId());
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

    /** #rrggbb from the web app; a calm purple when it is missing or not a colour. */
    static int parseColour(String value) {
        try {
            if (value != null && value.matches("#[0-9a-fA-F]{6}")) return Color.parseColor(value);
        } catch (IllegalArgumentException ignored) {
            // The default below.
        }
        return 0xFF6D28D9;
    }

    /** One or two letters for the monogram: the web app's, else the name's first letters. */
    static String monogramFor(String monogram, String label) {
        String m = monogram == null ? "" : monogram.trim();
        if (m.isEmpty()) {
            String[] parts = label.trim().split("\\s+");
            if (parts.length == 0 || parts[0].isEmpty()) return "?";
            m = parts.length == 1
                    ? parts[0].substring(0, Math.min(2, parts[0].length()))
                    : parts[0].substring(0, 1) + parts[parts.length - 1].substring(0, 1);
        }
        return m.substring(0, Math.min(2, m.length())).toUpperCase();
    }

    /**
     * The adaptive icon: the picture across the whole canvas, so whatever part
     * a launcher shows is the picture with no coloured ring around it (One UI
     * shows more than the 72dp minimum); with no picture, the colour with the
     * initials in white, sized to the part every launcher shows.
     */
    private static Bitmap iconBitmap(Bitmap picture, int colour, String monogram, String label) {
        Bitmap out = Bitmap.createBitmap(ICON_PX, ICON_PX, Bitmap.Config.ARGB_8888);
        Canvas canvas = new Canvas(out);
        canvas.drawColor(colour);
        if (picture != null && picture.getWidth() > 0 && picture.getHeight() > 0) {
            int side = Math.min(picture.getWidth(), picture.getHeight());
            Rect src = new Rect((picture.getWidth() - side) / 2, (picture.getHeight() - side) / 2,
                    (picture.getWidth() + side) / 2, (picture.getHeight() + side) / 2);
            Rect dst = new Rect(0, 0, ICON_PX, ICON_PX);
            canvas.drawBitmap(picture, src, dst, new Paint(Paint.ANTI_ALIAS_FLAG | Paint.FILTER_BITMAP_FLAG));
            return out;
        }
        Paint text = new Paint(Paint.ANTI_ALIAS_FLAG);
        text.setColor(Color.WHITE);
        text.setTypeface(Typeface.create(Typeface.DEFAULT, Typeface.BOLD));
        text.setTextAlign(Paint.Align.CENTER);
        text.setTextSize(VISIBLE_PX * 0.42f);
        Paint.FontMetrics fm = text.getFontMetrics();
        float y = ICON_PX / 2f - (fm.ascent + fm.descent) / 2f;
        canvas.drawText(monogramFor(monogram, label), ICON_PX / 2f, y, text);
        return out;
    }
}
