package com.jarvisos.app;

import static org.junit.Assert.assertEquals;
import static org.junit.Assert.assertFalse;
import static org.junit.Assert.assertNotNull;
import static org.junit.Assert.assertTrue;

import android.app.Notification;
import android.content.Context;
import androidx.core.app.NotificationCompat;
import androidx.core.content.pm.ShortcutInfoCompat;
import androidx.core.content.pm.ShortcutManagerCompat;
import androidx.core.graphics.drawable.IconCompat;
import java.lang.reflect.Field;
import java.util.Arrays;
import java.util.Collections;
import java.util.List;
import org.junit.Test;
import org.junit.runner.RunWith;
import org.robolectric.RobolectricTestRunner;
import org.robolectric.RuntimeEnvironment;

/**
 * Section shortcuts add a launcher badge, but must not turn chat notifications
 * into conversations of the Family section, and must not push chats and games
 * out of the Jarvis icon's long-press menu.
 */
@RunWith(RobolectricTestRunner.class)
public class NotificationShortcutsTest {

    private final Context context = RuntimeEnvironment.getApplication();

    @Test
    public void aSectionShortcutIsNotLongLived() throws Exception {
        ShortcutInfoCompat info = NotificationShortcuts.build(context, "section:bible");

        assertNotNull(info);
        // ShortcutInfoCompat has no public getter; the flag is what Android
        // reads from toShortcutInfo() when it treats a notification as a
        // conversation.
        Field longLived = ShortcutInfoCompat.class.getDeclaredField("mIsLongLived");
        longLived.setAccessible(true);
        assertFalse("a long-lived shortcut would make chats a Family conversation",
                longLived.getBoolean(info));
        assertEquals(NotificationShortcuts.SECTION_RANK, info.getRank());
    }

    @Test
    public void chatsAndGamesRankBeforeAPublishedSection() {
        ShortcutInfoCompat chat = ChatShortcutPlugin.build(context, "chat:sam", "Sam",
                "/family?chat=sam", 0xFF6D28D9, "S", null);
        ShortcutInfoCompat game = ChatShortcutPlugin.buildGame(context,
                new GameShortcut("chess", "Chess", "", 0xFF6D28D9, 0xFF312E81,
                        1, 0, 0), 1);
        ShortcutManagerCompat.setDynamicShortcuts(context, Arrays.asList(chat, game));

        NotificationShortcuts.publish(context, "section:bible");

        List<ShortcutInfoCompat> dynamic = ShortcutManagerCompat.getDynamicShortcuts(context);
        ShortcutInfoCompat section = null;
        for (ShortcutInfoCompat shortcut : dynamic) {
            if ("section:bible".equals(shortcut.getId())) section = shortcut;
        }
        assertNotNull("the notification still publishes its icon", section);
        assertTrue(chat.getRank() < section.getRank());
        assertTrue(game.getRank() < section.getRank());
    }

    @Test
    public void aGameShortcutCarriesThePinnedShortcutIcon() {
        GameShortcut game = new GameShortcut("chess", "Chess", "\u265F",
                0xFF6D28D9, 0xFF312E81, 1, 0, 0);
        GameShortcutStore.put(context, game);

        ShortcutInfoCompat dynamic = NotificationShortcuts.build(context, game.id());
        ShortcutInfoCompat pinned = GameShortcutIntent.shortcut(context, game.slug,
                game.name, game.emoji, game.colour, game.colourTo);

        assertNotNull(dynamic);
        // One code path: both are adaptive bitmaps, so the launcher masks and
        // badges them the same way.
        assertEquals(IconCompat.TYPE_ADAPTIVE_BITMAP, dynamic.getIcon().getType());
        assertEquals(pinned.getIcon().getType(), dynamic.getIcon().getType());
        assertEquals(pinned.getShortLabel(), dynamic.getShortLabel());
    }

    @Test
    public void aPrivateChatStaysAMessagingNotification() {
        PushNotice notice = PushNotice.parse("{\"category\":\"chat\",\"title\":\"Sam\","
                + "\"body\":\"Hi\",\"data\":{\"url\":\"/family?chat=t1\","
                + "\"token\":\"t1\",\"private\":true}}");

        Notification notification = PushNotifier.chat(context, notice, "t1",
                Collections.singletonList(new PushNotifier.Line("Sam", "Hi", 123L)), false)
                .build();

        String template = notification.extras.getString(Notification.EXTRA_TEMPLATE);
        assertTrue("chats must stay MessagingStyle",
                String.valueOf(template).endsWith("MessagingStyle"));
        assertEquals(Notification.VISIBILITY_PRIVATE, notification.visibility);
        assertNotNull("the lock screen still gets the content-free version",
                notification.publicVersion);
        assertEquals("Private chat", notification.publicVersion.extras
                .getCharSequence(Notification.EXTRA_TITLE));
        assertEquals("New private message", notification.publicVersion.extras
                .getCharSequence(Notification.EXTRA_TEXT));
        assertEquals(NotificationCompat.CATEGORY_MESSAGE, notification.category);
    }
}
