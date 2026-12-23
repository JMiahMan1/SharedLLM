using System.Text.Json;

namespace JarvisGuard.Core;

/// <summary>
/// What the hub's GET /api/screen-time/{username}/status returns for this PC.
/// Parsed leniently: every field optional, unknown fields ignored.
/// </summary>
public sealed class HubStatus
{
    public bool Locked { get; set; }
    public string? Reason { get; set; }
    public string? Until { get; set; }
    public int RemainingMinutes { get; set; }
    /// <summary>Today's limit; null when there is none.</summary>
    public int? LimitMinutes { get; set; }
    public int UsedMinutes { get; set; }
    public int BonusMinutes { get; set; }
    public int EarnedMinutes { get; set; }
    public int BankedMinutes { get; set; }
    public string? NextLockAt { get; set; }
    public string? NextLockReason { get; set; }
    public string? ThemeId { get; set; }
    public bool WipeRequested { get; set; }
    /// <summary>The hub's raw rules JSON, for offline clock evaluation when the hub is unreachable.</summary>
    public JsonElement? Rules { get; set; }
    public JsonElement? Notices { get; set; }
    /// <summary>
    /// The parents' offline-code verifiers (salt, iterations, hash; never a
    /// code). The hub sends them to this PC's own agent key on every status
    /// answer, so a code a parent sets, changes or deletes reaches the PC the
    /// next time it is online. Null when the answer has no such list (an older
    /// hub): the PC then keeps the set it has.
    /// </summary>
    public JsonElement? OfflineCodes { get; set; }

    // P4: Web filter - domains the parent allowed (temporarily or permanently)
    public List<string> WebAllow { get; set; } = new();
    // P4: Web filter - domains the parent blocked (explicit + categories)
    public List<string> WebBlock { get; set; } = new();

    // P5: App control - packages/exes the parent blocked outright
    public List<string> BlockedApps { get; set; } = new();
    // P5: App control - minutes left for each app with a per-app limit
    public Dictionary<string, int> AppMinutesLeft { get; set; } = new(StringComparer.OrdinalIgnoreCase);
    // P5: App control - whether new apps need parent approval
    public bool InstallApproval { get; set; } = true;
    // P5: App control - packages queued for uninstall
    public List<string> UninstallApps { get; set; } = new();
    // P5: App control - packages pre-approved for install
    public List<string> InstallApps { get; set; } = new();
    // P5: App control - kiosk (COSU/Assigned Access) mode
    public bool KioskMode { get; set; }
    // P5: App control - packages allowed in kiosk mode
    public List<string> KioskApps { get; set; } = new();

    public static HubStatus Parse(string json)
    {
        using var doc = JsonDocument.Parse(json);
        var root = doc.RootElement;
        var status = new HubStatus
        {
            Locked = root.TryGetProperty("locked", out var l) && l.ValueKind == JsonValueKind.True,
            Reason = root.TryGetProperty("reason", out var r) && r.ValueKind == JsonValueKind.String ? r.GetString() : null,
            Until = root.TryGetProperty("until", out var u) && u.ValueKind == JsonValueKind.String ? u.GetString() : null,
            RemainingMinutes = root.TryGetProperty("remaining_min", out var rm) && rm.ValueKind == JsonValueKind.Number ? rm.GetInt32() : 0,
            ThemeId = root.TryGetProperty("theme_id", out var t) && t.ValueKind == JsonValueKind.String ? t.GetString() : null,
            WipeRequested = root.TryGetProperty("wipe_requested", out var w) && w.ValueKind == JsonValueKind.True,
            LimitMinutes = root.TryGetProperty("limit_min", out var lm) && lm.ValueKind == JsonValueKind.Number ? lm.GetInt32() : null,
            UsedMinutes = Int(root, "used_min"),
            BonusMinutes = Int(root, "bonus_min"),
            EarnedMinutes = Int(root, "earned_min"),
            BankedMinutes = Int(root, "banked_min"),
            NextLockAt = Str(root, "next_lock_at"),
            NextLockReason = Str(root, "next_lock_reason"),
        };
        if (root.TryGetProperty("rules", out var rules) && rules.ValueKind == JsonValueKind.Object) status.Rules = rules.Clone();
        if (root.TryGetProperty("notices", out var notices) && notices.ValueKind == JsonValueKind.Array) status.Notices = notices.Clone();
        if (root.TryGetProperty("offline_codes", out var codes) && codes.ValueKind == JsonValueKind.Array) status.OfflineCodes = codes.Clone();

        // P4: Web filter
        if (root.TryGetProperty("web_allow", out var webAllow) && webAllow.ValueKind == JsonValueKind.Array)
            status.WebAllow = webAllow.EnumerateArray().Where(x => x.ValueKind == JsonValueKind.String).Select(x => x.GetString() ?? "").Where(s => !string.IsNullOrEmpty(s)).ToList();
        if (root.TryGetProperty("web_block", out var webBlock) && webBlock.ValueKind == JsonValueKind.Array)
            status.WebBlock = webBlock.EnumerateArray().Where(x => x.ValueKind == JsonValueKind.String).Select(x => x.GetString() ?? "").Where(s => !string.IsNullOrEmpty(s)).ToList();

        // P5: App control
        if (root.TryGetProperty("blocked_apps", out var blockedApps) && blockedApps.ValueKind == JsonValueKind.Array)
            status.BlockedApps = blockedApps.EnumerateArray().Where(x => x.ValueKind == JsonValueKind.String).Select(x => x.GetString() ?? "").Where(s => !string.IsNullOrEmpty(s)).ToList();
        if (root.TryGetProperty("app_minutes_left", out var appMinutesLeft) && appMinutesLeft.ValueKind == JsonValueKind.Object)
            status.AppMinutesLeft = appMinutesLeft.EnumerateObject().Where(p => p.Value.ValueKind == JsonValueKind.Number && p.Value.TryGetInt32(out _)).ToDictionary(p => p.Name, p => p.Value.GetInt32(), StringComparer.OrdinalIgnoreCase);
        if (root.TryGetProperty("install_approval", out var installApproval))
        {
            if (installApproval.ValueKind == JsonValueKind.True)
                status.InstallApproval = true;
            else if (installApproval.ValueKind == JsonValueKind.False)
                status.InstallApproval = false;
        }
        if (root.TryGetProperty("uninstall_apps", out var uninstallApps) && uninstallApps.ValueKind == JsonValueKind.Array)
            status.UninstallApps = uninstallApps.EnumerateArray().Where(x => x.ValueKind == JsonValueKind.String).Select(x => x.GetString() ?? "").Where(s => !string.IsNullOrEmpty(s)).ToList();
        if (root.TryGetProperty("install_apps", out var installApps) && installApps.ValueKind == JsonValueKind.Array)
            status.InstallApps = installApps.EnumerateArray().Where(x => x.ValueKind == JsonValueKind.String).Select(x => x.GetString() ?? "").Where(s => !string.IsNullOrEmpty(s)).ToList();
        if (root.TryGetProperty("kiosk_mode", out var kioskMode) && kioskMode.ValueKind == JsonValueKind.True)
            status.KioskMode = true;
        if (root.TryGetProperty("kiosk_apps", out var kioskApps) && kioskApps.ValueKind == JsonValueKind.Array)
            status.KioskApps = kioskApps.EnumerateArray().Where(x => x.ValueKind == JsonValueKind.String).Select(x => x.GetString() ?? "").Where(s => !string.IsNullOrEmpty(s)).ToList();

        return status;
    }

    private static int Int(JsonElement root, string key) =>
        root.TryGetProperty(key, out var v) && v.ValueKind == JsonValueKind.Number ? v.GetInt32() : 0;

    private static string? Str(JsonElement root, string key) =>
        root.TryGetProperty(key, out var v) && v.ValueKind == JsonValueKind.String ? v.GetString() : null;
}
