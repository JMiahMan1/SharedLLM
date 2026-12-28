import { registerPlugin } from '@capacitor/core';

/** The mobile form factors a device may be; the server accepts no other. */
export type MobileFormFactor = 'phone' | 'tablet';

export interface DeviceInfoPluginInterface {
  /**
   * "phone" or "tablet" from Android's smallest screen width (600dp and up is
   * a tablet), or null when the platform reported no width. Never guessed.
   */
  getFormFactor(): Promise<{ formFactor: MobileFormFactor | null }>;
  /** Build-time app flavor / default start route (native Android only). */
  getAppInfo(): Promise<{ appFlavor: string; defaultStartRoute: string }>;
  /** Launch an installed companion split APK (beloved/family/bible/kiosk) from the main app. */
  launchCompanionApp(options: { flavor: string; route?: string }): Promise<{ launched: boolean; packageName?: string }>;
}

/* On the web there is no Android configuration to read, so the form factor is
   unknown rather than assumed. */
const webFallback: DeviceInfoPluginInterface = {
  getFormFactor: async () => ({ formFactor: null }),
  getAppInfo: async () => ({ appFlavor: 'full', defaultStartRoute: '' }),
  launchCompanionApp: async () => ({ launched: false }),
};

const DeviceInfo = registerPlugin<DeviceInfoPluginInterface>('JarvisDeviceInfo', {
  web: () => webFallback,
});

export default DeviceInfo;
