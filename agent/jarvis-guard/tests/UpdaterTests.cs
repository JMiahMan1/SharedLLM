using System.Net;
using System.Security.Cryptography;
using System.Text;
using System.Text.Json;
using JarvisGuard.Core;
using Xunit;

namespace JarvisGuard.Tests;

public class UpdaterTests
{
    private sealed class StubHandler : HttpMessageHandler
    {
        private readonly Func<HttpRequestMessage, HttpResponseMessage> _responder;
        public List<HttpRequestMessage> Requests { get; } = new();

        public StubHandler(Func<HttpRequestMessage, HttpResponseMessage> responder)
        {
            _responder = responder;
        }

        protected override Task<HttpResponseMessage> SendAsync(HttpRequestMessage request, CancellationToken cancellationToken)
        {
            Requests.Add(request);
            return Task.FromResult(_responder(request));
        }
    }

    [Fact]
    public void VersionComparison_NewerVersion_ReturnsTrue()
    {
        Assert.True(Updater.IsNewerVersion("1.0.1", "1.0.0"));
        Assert.True(Updater.IsNewerVersion("1.1.0", "1.0.9"));
        Assert.True(Updater.IsNewerVersion("2.0.0", "1.9.9"));
        Assert.True(Updater.IsNewerVersion("0.2.0", "0.1.0"));
    }

    [Fact]
    public void VersionComparison_SameOrOlder_ReturnsFalse()
    {
        Assert.False(Updater.IsNewerVersion("1.0.0", "1.0.0"));
        Assert.False(Updater.IsNewerVersion("1.0.0", "1.0.1"));
        Assert.False(Updater.IsNewerVersion("0.1.0", "0.2.0"));
    }

    [Fact]
    public async Task CheckForUpdate_SendsBearerAuth_AndReturnsNewerUpdateInfo()
    {
        var handler = new StubHandler(req =>
        {
            Assert.Equal("/api/app-updates/windows/agent/version", req.RequestUri!.AbsolutePath);
            Assert.Equal("Bearer", req.Headers.Authorization?.Scheme);
            Assert.Equal("device-secret-key", req.Headers.Authorization?.Parameter);
            return new HttpResponseMessage(HttpStatusCode.OK)
            {
                Content = new StringContent(
                    """{"available":true,"version":"0.3.0","sha256":"ABC123","filename":"jarvis-guard.exe","release_notes":"Fixes updater"}""",
                    Encoding.UTF8,
                    "application/json")
            };
        });

        using var updater = new Updater("https://hub.test", "/tmp/jarvis-guard.exe", "0.2.0", "device-secret-key", requireCodeSignature: false, handler: handler);
        var info = await updater.CheckForUpdateAsync();

        Assert.NotNull(info);
        Assert.Equal("0.3.0", info!.Version);
        Assert.Equal("abc123", info.Sha256);
        Assert.Equal("jarvis-guard.exe", info.Filename);
        Assert.Equal("api/app-updates/windows/agent/download", info.DownloadUrl);
        Assert.Equal("Fixes updater", info.ReleaseNotes);
    }

    [Fact]
    public async Task CheckForUpdate_ReturnsNull_WhenUnavailableOrCurrent()
    {
        var unavailable = new StubHandler(_ => new HttpResponseMessage(HttpStatusCode.OK)
        {
            Content = new StringContent("""{"available":false,"version":null,"sha256":null}""", Encoding.UTF8, "application/json")
        });
        using var u1 = new Updater("https://hub.test", "/tmp/jarvis-guard.exe", "0.2.0", "key", handler: unavailable);
        Assert.Null(await u1.CheckForUpdateAsync());

        var sameVersion = new StubHandler(_ => new HttpResponseMessage(HttpStatusCode.OK)
        {
            Content = new StringContent("""{"available":true,"version":"0.2.0","sha256":"abc123"}""", Encoding.UTF8, "application/json")
        });
        using var u2 = new Updater("https://hub.test", "/tmp/jarvis-guard.exe", "0.2.0", "key", handler: sameVersion);
        Assert.Null(await u2.CheckForUpdateAsync());
    }

    [Fact]
    public async Task ComputeSha256_MatchesKnownHash()
    {
        var tempPath = Path.GetTempFileName();
        try
        {
            await File.WriteAllTextAsync(tempPath, "test content for hashing");
            var hash = await Updater.ComputeSha256Async(tempPath);
            Assert.Equal("e25dd806d495b413931f4eea50b677a7a5c02d00460924661283f211a37f7e7f", hash);
        }
        finally
        {
            if (File.Exists(tempPath)) File.Delete(tempPath);
        }
    }

    [Fact]
    public async Task DownloadAndApply_VerifiesSha256_AndSwapsUnsignedWhenAllowed()
    {
        var dir = Path.Combine(Path.GetTempPath(), "jarvis-guard-test-" + Guid.NewGuid().ToString("N"));
        Directory.CreateDirectory(dir);
        try
        {
            var exePath = Path.Combine(dir, "jarvis-guard.exe");
            await File.WriteAllBytesAsync(exePath, Encoding.ASCII.GetBytes("MZ-old-binary"));

            var newBytes = Encoding.ASCII.GetBytes("MZ-new-binary-payload");
            var expectedHash = Convert.ToHexString(SHA256.HashData(newBytes)).ToLowerInvariant();

            var handler = new StubHandler(req =>
            {
                Assert.Equal("/api/app-updates/windows/agent/download", req.RequestUri!.AbsolutePath);
                return new HttpResponseMessage(HttpStatusCode.OK)
                {
                    Content = new ByteArrayContent(newBytes)
                };
            });

            var info = new UpdateInfo
            {
                Version = "0.3.0",
                Sha256 = expectedHash,
                Filename = "jarvis-guard.exe",
                DownloadUrl = "api/app-updates/windows/agent/download",
            };

            // Unsigned binary rejected when RequireSignedUpdates=true
            using (var strictUpdater = new Updater("https://hub.test", exePath, "0.2.0", "key", requireCodeSignature: true, handler: handler))
            {
                Assert.False(await strictUpdater.DownloadAndApplyAsync(info));
                Assert.Equal("MZ-old-binary", await File.ReadAllTextAsync(exePath));
            }

            // Bad SHA-256 rejected even when unsigned is allowed
            var badInfo = new UpdateInfo
            {
                Version = "0.3.0",
                Sha256 = new string('0', 64),
                Filename = "jarvis-guard.exe",
                DownloadUrl = "api/app-updates/windows/agent/download",
            };
            using (var updater = new Updater("https://hub.test", exePath, "0.2.0", "key", requireCodeSignature: false, handler: handler))
            {
                Assert.False(await updater.DownloadAndApplyAsync(badInfo));
                Assert.Equal("MZ-old-binary", await File.ReadAllTextAsync(exePath));

                // Valid SHA-256 + unsigned allowed -> atomic swap
                Assert.True(await updater.DownloadAndApplyAsync(info));
                Assert.Equal("MZ-new-binary-payload", await File.ReadAllTextAsync(exePath));
                Assert.Equal("MZ-old-binary", await File.ReadAllTextAsync(exePath + ".old"));
            }
        }
        finally
        {
            if (Directory.Exists(dir)) Directory.Delete(dir, recursive: true);
        }
    }

    [Fact]
    public async Task DownloadAndApply_RestoresOriginal_WhenSecondMoveFails()
    {
        var dir = Path.Combine(Path.GetTempPath(), "jarvis-guard-test-" + Guid.NewGuid().ToString("N"));
        Directory.CreateDirectory(dir);
        try
        {
            var exePath = Path.Combine(dir, "jarvis-guard.exe");
            var originalBytes = Encoding.ASCII.GetBytes("MZ-original-binary");
            await File.WriteAllBytesAsync(exePath, originalBytes);

            var newBytes = Encoding.ASCII.GetBytes("MZ-new-binary-payload");
            var expectedHash = Convert.ToHexString(SHA256.HashData(newBytes)).ToLowerInvariant();

            var handler = new StubHandler(req =>
            {
                Assert.Equal("/api/app-updates/windows/agent/download", req.RequestUri!.AbsolutePath);
                return new HttpResponseMessage(HttpStatusCode.OK)
                {
                    Content = new ByteArrayContent(newBytes)
                };
            });

            var info = new UpdateInfo
            {
                Version = "0.3.0",
                Sha256 = expectedHash,
                Filename = "jarvis-guard.exe",
                DownloadUrl = "api/app-updates/windows/agent/download",
            };

            // Hook to make the second move fail
            var originalOverride = Updater.MoveFileOverride;
            Updater.MoveFileOverride = (src, dst) => throw new IOException("Simulated move failure");
            try
            {
                using var updater = new Updater("https://hub.test", exePath, "0.2.0", "key", requireCodeSignature: false, handler: handler);
                var ok = await updater.DownloadAndApplyAsync(info);

                Assert.False(ok);
                // Original file should still be there with original content
                Assert.Equal("MZ-original-binary", await File.ReadAllTextAsync(exePath));
                // No .old file should be left behind
                Assert.False(File.Exists(exePath + ".old"));
                // No .new file should be left behind
                Assert.False(File.Exists(exePath + ".new"));
            }
            finally
            {
                Updater.MoveFileOverride = originalOverride;
            }
        }
        finally
        {
            if (Directory.Exists(dir)) Directory.Delete(dir, recursive: true);
        }
    }

    [Fact]
    public void Config_DefaultsAndParsesUpdateOptions()
    {
        var json = """{"hubUrl":"https://hub.test","username":"kid","agentKey":"key","deviceKey":"dev","version":"0.5.0","updateCheckHours":0,"autoUpdate":false,"requireSignedUpdates":true}""";
        var config = Config.ParseConfig(json);
        Assert.NotNull(config);
        Assert.Equal("0.5.0", config!.Version);
        Assert.Equal(0, config.UpdateCheckHours);
        Assert.False(config.AutoUpdate);
        Assert.True(config.RequireSignedUpdates);

        var minimal = """{"hubUrl":"https://hub.test","username":"kid","agentKey":"key","deviceKey":"dev"}""";
        var defaults = Config.ParseConfig(minimal);
        Assert.NotNull(defaults);
        Assert.Equal("0.1.0", defaults!.Version);
        Assert.Equal(4, defaults.UpdateCheckHours);
        Assert.True(defaults.AutoUpdate);
        Assert.False(defaults.RequireSignedUpdates);
    }
}
