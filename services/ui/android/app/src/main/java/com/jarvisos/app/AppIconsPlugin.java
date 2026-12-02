package com.jarvisos.app;

import android.content.ComponentName;
import android.content.Context;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.net.Uri;
import androidx.core.content.pm.ShortcutInfoCompat;
import androidx.core.content.pm.ShortcutManagerCompat;
import androidx.core.graphics.drawable.IconCompat;
import com.getcapacitor.JSArray;
import com.getcapacitor.JSObject;
import com.getcapacitor.Plugin;
import com.getcapacitor.PluginCall;
import com.getcapacitor.PluginMethod;
import com.getcapacitor.annotation.CapacitorPlugin;

/**
 * The per-app launcher icons (JS: AppIconsPanel).
 *
 * <p>Each major app is an {@code activity-alias} of MainActivity in the
 * manifest. Android's own component state is the truth for whether it appears
 * in the app drawer, so switching one on or off is a PackageManager call with
 * DONT_KILL_APP and nothing extra is persisted. Pinning is ShortcutManager's
 * home-screen pin, with the section's own icon and a jarvis://open page.
 */
@CapacitorPlugin(name = "JarvisAppIcons")
public class AppIconsPlugin extends Plugin {

    /** The drawer as Android sees it: the alias on, else the manifest default. */
    @PluginMethod
    public void list(PluginCall call) {
        JSArray sections = new JSArray();
        for (AppSections.Section section : AppSections.ALL) {
            JSObject entry = new JSObject();
            entry.put("id", section.id);
            entry.put("label", section.label);
            entry.put("enabled", isEnabled(getContext(), section));
            sections.put(entry);
        }
        JSObject ret = new JSObject();
        ret.put("sections", sections);
        call.resolve(ret);
    }

    /** Show or hide one section's icon in the app drawer. */
    @PluginMethod
    public void setEnabled(PluginCall call) {
        AppSections.Section section = AppSections.byId(call.getString("id", ""));
        Boolean enabled = call.getBoolean("enabled");
        if (section == null || enabled == null) {
            call.reject("An app icon needs a known id and enabled");
            return;
        }
        try {
            getContext().getPackageManager().setComponentEnabledSetting(
                    alias(section),
                    enabled
                            ? PackageManager.COMPONENT_ENABLED_STATE_ENABLED
                            : PackageManager.COMPONENT_ENABLED_STATE_DISABLED,
                    PackageManager.DONT_KILL_APP);
            if (enabled) NotificationShortcuts.publish(getContext(), section.shortcutId());
            JSObject ret = new JSObject();
            ret.put("enabled", enabled);
            call.resolve(ret);
        } catch (Exception e) {
            call.reject("Could not change the app icon: " + e.getMessage());
        }
    }

    /**
     * Ask the launcher to put this section's icon on the home screen. It is a
     * pinned shortcut, not a dynamic one: it must not take the few long-press
     * slots chats rely on.
     */
    @PluginMethod
    public void pin(PluginCall call) {
        AppSections.Section section = AppSections.byId(call.getString("id", ""));
        if (section == null) {
            call.reject("Unknown app icon");
            return;
        }
        Context ctx = getContext();
        int icon = iconResource(ctx, section);
        if (icon == 0) {
            call.reject("This app has no icon for " + section.label);
            return;
        }
        try {
            JSObject ret = new JSObject();
            boolean supported = ShortcutManagerCompat.isRequestPinShortcutSupported(ctx);
            if (supported) {
                ShortcutInfoCompat info = new ShortcutInfoCompat.Builder(ctx, section.shortcutId())
                        .setShortLabel(section.label)
                        .setLongLabel(section.label)
                        .setIcon(IconCompat.createWithResource(ctx, icon))
                        .setIntent(openIntent(ctx, section))
                        .setRank(0)
                        .build();
                ret.put("requested", ShortcutManagerCompat.requestPinShortcut(ctx, info, null));
            } else {
                ret.put("requested", false);
            }
            call.resolve(ret);
        } catch (Exception e) {
            call.reject("Could not add the app icon: " + e.getMessage());
        }
    }

    /** The section's alias component, the thing the drawer lists. */
    private ComponentName alias(AppSections.Section section) {
        return new ComponentName(getContext(), section.aliasName());
    }

    /** Android is the truth; an untouched alias follows the manifest's android:enabled. */
    static boolean isEnabled(Context ctx, AppSections.Section section) {
        int state = ctx.getPackageManager().getComponentEnabledSetting(
                new ComponentName(ctx, section.aliasName()));
        if (state == PackageManager.COMPONENT_ENABLED_STATE_DEFAULT) return section.defaultEnabled;
        return state == PackageManager.COMPONENT_ENABLED_STATE_ENABLED;
    }

    /** The launcher tap's intent: the same jarvis://open page a notification uses. */
    static Intent openIntent(Context ctx, AppSections.Section section) {
        return new Intent(ctx, MainActivity.class)
                .setAction(Intent.ACTION_VIEW)
                .setData(Uri.parse(section.openUri()))
                .putExtra(PushNotifier.EXTRA_OPEN_PATH, section.route)
                .addFlags(Intent.FLAG_ACTIVITY_SINGLE_TOP | Intent.FLAG_ACTIVITY_CLEAR_TOP);
    }

    static int iconResource(Context ctx, AppSections.Section section) {
        return ctx.getResources().getIdentifier(
                section.iconName(), "mipmap", ctx.getPackageName());
    }
}
