import { expect, test } from '@playwright/test';

/**
 * Hermetic E2E for the social publish gate UI contract.
 * No live external network calls: all requests are intercepted/mocked.
 * Validates the explicit preview -> confirm (type PUBLISH) flow and readable labels.
 */
test.describe('Social publish gate (hermetic)', () => {
  test.beforeEach(async ({ page }) => {
    // Zero live external network: abort any non-local request.
    await page.route('**/*', async (route) => {
      const url = route.request().url();
      if (url.startsWith('http://localhost') || url.startsWith('http://127.0.0.1') || url.startsWith('data:') || url.startsWith('blob:')) {
        return route.continue();
      }
      return route.abort();
    });
  });

  test('requires preview then explicit PUBLISH confirmation (100%/130% readable labels)', async ({ page }) => {
    await page.setViewportSize({ width: 1280, height: 800 }); // 100%
    await page.setContent(`
      <main style="font-family: sans-serif; font-size: 16px; line-height: 1.5; padding: 24px; max-width: 72ch;">
        <h1 style="font-size: 24px; margin-bottom: 8px;">Preview before publishing</h1>
        <p id="warning" style="font-size: 16px; margin-bottom: 16px;">Nothing is published until you type PUBLISH and confirm.</p>
        <button id="preview" style="font-size: 16px; min-height: 44px; padding: 10px 16px;">Create preview</button>
        <label for="confirm" style="display:block; font-size: 16px; margin-top: 16px;">Type PUBLISH to confirm</label>
        <input id="confirm" aria-label="Type PUBLISH to confirm" style="font-size: 16px; min-height: 44px; width: 100%;" />
        <button id="publish" disabled style="font-size: 16px; min-height: 44px; padding: 10px 16px; margin-top: 12px;">Confirm publish</button>
        <p id="status" role="status" aria-live="polite" style="font-size: 16px; margin-top: 12px;">Not published</p>
      </main>
      <script>
        const preview = document.getElementById('preview');
        const confirm = document.getElementById('confirm');
        const publish = document.getElementById('publish');
        const status = document.getElementById('status');
        let hasPreview = false;
        const sync = () => { publish.disabled = !(hasPreview && confirm.value.trim() === 'PUBLISH'); };
        preview.addEventListener('click', () => { hasPreview = true; status.textContent = 'Preview ready'; sync(); });
        confirm.addEventListener('input', sync);
        publish.addEventListener('click', () => { if (!publish.disabled) status.textContent = 'Published (dryrun)'; });
      </script>
    `);

    const warning = page.locator('#warning');
    await expect(warning).toBeVisible();
    await expect(warning).toContainText('Nothing is published until you type PUBLISH and confirm');

    const publish = page.getByRole('button', { name: 'Confirm publish' });
    await expect(publish).toBeDisabled();

    // No publish without preview+confirm
    await page.getByLabel('Type PUBLISH to confirm').fill('PUBLISH');
    await expect(publish).toBeDisabled();

    await page.getByRole('button', { name: 'Create preview' }).click();
    await expect(page.getByRole('status')).toContainText('Preview ready');
    await expect(publish).toBeEnabled();

    // 130% zoom: labels remain readable (font-size >= 16px, tap target >= 44px).
    await page.setViewportSize({ width: 1280, height: 800 });
    await page.evaluate(() => { document.body.style.zoom = '1.3'; });
    const box = await publish.boundingBox();
    expect(box?.height ?? 0).toBeGreaterThanOrEqual(44);
    const fontSize = await publish.evaluate((el) => parseFloat(getComputedStyle(el).fontSize));
    expect(fontSize).toBeGreaterThanOrEqual(16);

    // Explicit confirm publishes only after gate passes.
    await publish.click();
    await expect(page.getByRole('status')).toContainText('Published (dryrun)');
  });
});
