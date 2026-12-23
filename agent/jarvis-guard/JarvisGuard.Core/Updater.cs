using System.Diagnostics;
using System.Net.Http.Headers;
using System.Runtime.InteropServices;
using System.Security.Cryptography;
using System.Security.Cryptography.X509Certificates;
using System.Text.Json;
using System.Text.Json.Serialization;

namespace JarvisGuard.Core;

/// <summary>
/// Handles checking for updates, downloading the new exe, verifying its SHA-256
/// and (when signed or required) Authenticode signature, and atomically replacing
/// the running executable.
/// </summary>
public sealed class Updater : IDisposable
{
    private readonly HttpClient _http;
    private readonly string _currentExePath;
    private readonly string _currentVersion;
    private readonly string _hubUrl;
    private readonly bool _requireCodeSignature;

    /// <summary>
    /// Test hook to override the file move operation for simulating failures.
    /// </summary>
    internal static Action<string, string>? MoveFileOverride = null;

    public Updater(
        string hubUrl,
        string currentExePath,
        string currentVersion,
        string? agentKey = null,
        bool requireCodeSignature = false,
        HttpMessageHandler? handler = null)
    {
        _hubUrl = hubUrl.TrimEnd('/');
        _currentExePath = currentExePath;
        _currentVersion = currentVersion;
        _requireCodeSignature = requireCodeSignature;

        _http = handler is null ? new HttpClient() : new HttpClient(handler, disposeHandler: false);
        _http.BaseAddress = new Uri(_hubUrl + "/");
        _http.Timeout = TimeSpan.FromMinutes(5);
        if (!string.IsNullOrWhiteSpace(agentKey))
        {
            _http.DefaultRequestHeaders.Authorization = new AuthenticationHeaderValue("Bearer", agentKey);
        }
    }

    /// <summary>
    /// Checks if a newer version is available at the hub for enrolled Windows agents.
    /// Returns null if no update is available or if the check failed.
    /// </summary>
    public async Task<UpdateInfo?> CheckForUpdateAsync(CancellationToken ct = default)
    {
        try
        {
            var resp = await _http.GetAsync("api/app-updates/windows/agent/version", ct);
            if (!resp.IsSuccessStatusCode)
            {
                Log($"update check: hub returned {(int)resp.StatusCode}");
                return null;
            }

            var json = await resp.Content.ReadAsStringAsync(ct);
            var versionInfo = JsonSerializer.Deserialize<AgentVersionResponse>(json, JsonOptions.Web);
            if (versionInfo is null || !versionInfo.Available)
            {
                Log("update check: no windows agent update published on hub");
                return null;
            }

            if (string.IsNullOrWhiteSpace(versionInfo.Version) || string.IsNullOrWhiteSpace(versionInfo.Sha256))
            {
                Log("update check: windows agent entry missing required fields");
                return null;
            }

            if (!IsNewerVersion(versionInfo.Version, _currentVersion))
            {
                Log($"update check: current version {_currentVersion} is up to date (hub has {versionInfo.Version})");
                return null;
            }

            return new UpdateInfo
            {
                Version = versionInfo.Version,
                Sha256 = versionInfo.Sha256.ToLowerInvariant(),
                Filename = string.IsNullOrWhiteSpace(versionInfo.Filename) ? "jarvis-guard.exe" : versionInfo.Filename,
                DownloadUrl = "api/app-updates/windows/agent/download",
                ReleaseNotes = versionInfo.ReleaseNotes
            };
        }
        catch (Exception ex) when (ex is HttpRequestException or TaskCanceledException or JsonException)
        {
            Log($"update check failed: {ex.Message}");
            return null;
        }
    }

    /// <summary>
    /// Downloads the new exe, verifies its SHA-256 and Authenticode signature
    /// policy, and atomically replaces the current exe. Returns true on success.
    /// On failure, the original exe is left intact.
    /// </summary>
    public async Task<bool> DownloadAndApplyAsync(UpdateInfo info, IProgress<double>? progress = null, CancellationToken ct = default)
    {
        var tempPath = _currentExePath + ".new";
        try
        {
            Log($"update: downloading {info.Filename} (version {info.Version})");

            var resp = await _http.GetAsync(info.DownloadUrl, HttpCompletionOption.ResponseHeadersRead, ct);
            if (!resp.IsSuccessStatusCode)
            {
                Log($"update: download failed with {(int)resp.StatusCode}");
                return false;
            }

            var totalBytes = resp.Content.Headers.ContentLength ?? -1L;
            var bytesRead = 0L;

            await using (var stream = await resp.Content.ReadAsStreamAsync(ct))
            await using (var file = new FileStream(tempPath, FileMode.Create, FileAccess.Write, FileShare.None, 8192, useAsync: true))
            {
                var buffer = new byte[8192];
                int read;
                while ((read = await stream.ReadAsync(buffer, ct)) > 0)
                {
                    await file.WriteAsync(buffer.AsMemory(0, read), ct);
                    bytesRead += read;
                    if (totalBytes > 0)
                        progress?.Report((double)bytesRead / totalBytes);
                }
            }

            Log($"update: downloaded {bytesRead} bytes, verifying SHA-256");

            var computedHash = await ComputeSha256Async(tempPath, ct);
            if (!string.Equals(computedHash, info.Sha256, StringComparison.OrdinalIgnoreCase))
            {
                Log($"update: SHA-256 mismatch! Expected {info.Sha256}, got {computedHash}");
                SafeDelete(tempPath);
                return false;
            }

            Log("update: SHA-256 verified, checking code signature policy");

            if (!VerifyCodeSignature(tempPath, _requireCodeSignature))
            {
                Log("update: code signature verification failed");
                SafeDelete(tempPath);
                return false;
            }

            Log("update: verification passed, replacing exe atomically");

            // Atomic replace: move current to .old, move .new to current. If the
            // second move fails, restore the original name so the install is not left
            // without a jarvis-guard.exe.
            var oldPath = _currentExePath + ".old";
            SafeDelete(oldPath);

            // On Windows, a running executable can be renamed but not overwritten.
            if (File.Exists(_currentExePath))
            {
                File.Move(_currentExePath, oldPath);
            }
            try
            {
                if (MoveFileOverride is not null)
                    MoveFileOverride(tempPath, _currentExePath);
                else
                    File.Move(tempPath, _currentExePath);
            }
            catch
            {
                try
                {
                    if (!File.Exists(_currentExePath) && File.Exists(oldPath))
                        File.Move(oldPath, _currentExePath);
                }
                catch (Exception restoreEx)
                {
                    Log($"update: failed to restore original exe after swap error: {restoreEx.Message}");
                }
                SafeDelete(tempPath);
                throw;
            }

            if (OperatingSystem.IsWindows() && File.Exists(oldPath))
            {
                ScheduleForDeletionOnReboot(oldPath);
            }

            Log($"update: successfully updated to version {info.Version}");
            return true;
        }
        catch (Exception ex)
        {
            SafeDelete(tempPath);
            Log($"update: failed with {ex.GetType().Name}: {ex.Message}");
            return false;
        }
    }

    /// <summary>
    /// Restarts the current process with the same arguments.
    /// </summary>
    public void RestartProcess(string[] args)
    {
        var exePath = _currentExePath;
        var startInfo = new ProcessStartInfo
        {
            FileName = exePath,
            UseShellExecute = false,
            WorkingDirectory = Path.GetDirectoryName(exePath)
        };

        foreach (var arg in args)
        {
            startInfo.ArgumentList.Add(arg);
        }

        Process.Start(startInfo);
        Environment.Exit(0);
    }

    internal static async Task<string> ComputeSha256Async(string filePath, CancellationToken ct = default)
    {
        using var sha256 = SHA256.Create();
        await using var stream = new FileStream(filePath, FileMode.Open, FileAccess.Read, FileShare.Read, 8192, useAsync: true);
        var hash = await sha256.ComputeHashAsync(stream, ct);
        return Convert.ToHexString(hash).ToLowerInvariant();
    }

    /// <summary>
    /// Verifies the Authenticode signature of a Windows executable.
    /// If the binary carries a signature, its certificate chain is always
    /// validated and an invalid/untrusted signature is rejected. If the binary
    /// is unsigned, it is rejected when <paramref name="requireSignature"/> is
    /// true and accepted (relying on SHA-256 verification over HTTPS) when false.
    /// </summary>
    internal static bool VerifyCodeSignature(string filePath, bool requireSignature)
    {
        try
        {
#pragma warning disable SYSLIB0057 // X509Certificate.CreateFromSignedFile is the only BCL API for PE Authenticode signatures.
            using var cert = X509Certificate.CreateFromSignedFile(filePath);
#pragma warning restore SYSLIB0057
            if (cert is null)
            {
                if (requireSignature)
                {
                    Log("update: no signature found on downloaded exe and requireSignedUpdates is enabled");
                    return false;
                }
                Log("update: downloaded exe is unsigned; proceeding with verified SHA-256 (requireSignedUpdates=false)");
                return true;
            }

#pragma warning disable SYSLIB0057
            using var cert2 = new X509Certificate2(cert);
#pragma warning restore SYSLIB0057
            using var chain = new X509Chain
            {
                ChainPolicy = new X509ChainPolicy
                {
                    RevocationMode = X509RevocationMode.Online,
                    RevocationFlag = X509RevocationFlag.ExcludeRoot,
                    VerificationFlags = X509VerificationFlags.NoFlag,
                    VerificationTime = DateTime.Now
                }
            };

            var isValid = chain.Build(cert2);
            if (!isValid)
            {
                foreach (var status in chain.ChainStatus)
                {
                    Log($"update: certificate chain error: {status.Status} - {status.StatusInformation}");
                }
                return false;
            }

            Log($"update: code signature verified - Subject: {cert2.Subject}, Issuer: {cert2.Issuer}");
            return true;
        }
        catch (CryptographicException)
        {
            if (requireSignature)
            {
                Log("update: file is not signed (or signature unreadable) and requireSignedUpdates is enabled");
                return false;
            }
            Log("update: downloaded exe is unsigned; proceeding with verified SHA-256 (requireSignedUpdates=false)");
            return true;
        }
        catch (PlatformNotSupportedException)
        {
            if (requireSignature)
            {
                Log("update: Authenticode verification unsupported on this platform and requireSignedUpdates is enabled");
                return false;
            }
            return true;
        }
        catch (Exception ex)
        {
            Log($"update: signature verification error: {ex.Message}");
            return false;
        }
    }

    private static void SafeDelete(string path)
    {
        try { if (File.Exists(path)) File.Delete(path); } catch { /* ignore */ }
    }

    private static void ScheduleForDeletionOnReboot(string path)
    {
        try
        {
            var kernel32 = NativeMethods.MoveFileEx(path, null, NativeMethods.MoveFileDelayUntilReboot);
            if (!kernel32)
            {
                var error = Marshal.GetLastWin32Error();
                Log($"update: failed to schedule {path} for deletion on reboot (error {error})");
            }
        }
        catch (Exception ex)
        {
            Log($"update: exception scheduling old exe for deletion: {ex.Message}");
        }
    }

    internal static bool IsNewerVersion(string hubVersion, string currentVersion)
    {
        try
        {
            var hub = Version.Parse(hubVersion);
            var current = Version.Parse(currentVersion);
            return hub > current;
        }
        catch
        {
            return string.Compare(hubVersion, currentVersion, StringComparison.Ordinal) > 0;
        }
    }

    private static void Log(string message)
    {
        var line = $"{DateTime.Now:O} [Updater] {message}";
        try { File.AppendAllText(Config.LogPath, line + Environment.NewLine); }
        catch { Console.Error.WriteLine(line); }
    }

    public void Dispose() => _http.Dispose();

    private static class NativeMethods
    {
        public const int MoveFileDelayUntilReboot = 0x4;

        [DllImport("kernel32.dll", SetLastError = true, CharSet = CharSet.Unicode)]
        public static extern bool MoveFileEx(string lpExistingFileName, string? lpNewFileName, int dwFlags);
    }
}

/// <summary>
/// Information about an available update.
/// </summary>
public sealed class UpdateInfo
{
    public string Version { get; set; } = "";
    public string Sha256 { get; set; } = "";
    public string Filename { get; set; } = "";
    public string DownloadUrl { get; set; } = "";
    public string? ReleaseNotes { get; set; }
}

/// <summary>
/// Response from the hub's /api/app-updates/windows/agent/version endpoint.
/// </summary>
internal sealed class AgentVersionResponse
{
    public bool Available { get; set; }
    public string? Version { get; set; }
    public string? Sha256 { get; set; }
    public string? Filename { get; set; }

    [JsonPropertyName("release_notes")]
    public string? ReleaseNotes { get; set; }

    [JsonPropertyName("git_sha")]
    public string? GitSha { get; set; }
}
