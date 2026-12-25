import { Capacitor, registerPlugin } from '@capacitor/core';

/** Why nothing is sent right now ('' while it may go on). */
export type PhotoBackupWaiting = '' | 'off' | 'paused' | 'no_wifi' | 'not_charging' | 'no_permission' | 'signed_out' | 'other_person';

/** The phone's photo backup to its owner's own Nextcloud (PhotoBackup.java). */
export interface PhotoBackupState {
  enabled: boolean;
  /** Somebody else who uses this device has it on for their own photos. */
  otherPerson: boolean;
  permission: boolean;
  /** Android 14: only the photos picked one by one are visible to Jarvis. */
  onlySelected: boolean;
  /** The place a photo was taken stays in the copy. */
  places: boolean;
  /** The rest is there only while it is on. */
  wifiOnly?: boolean;
  chargingOnly?: boolean;
  videosToo?: boolean;
  olderToo?: boolean;
  albums?: string[];
  running?: boolean;
  waiting?: PhotoBackupWaiting;
  problem?: '' | 'no_account' | 'not_allowed' | 'server';
  left?: number;
  saved?: number;
  /** Files the server will never take (too large, no photo or video). */
  refused?: number;
  lastSavedAt?: number;
  lastSavedName?: string;
}

export interface PhotoBackupChoices {
  wifiOnly?: boolean;
  chargingOnly?: boolean;
  videosToo?: boolean;
  olderToo?: boolean;
  albums?: string[];
}

export interface PhotoBackupPluginInterface {
  getState(): Promise<PhotoBackupState>;
  /** Asks Android for the photos if needed; rejects with a sentence to show. */
  switchOn(options: { olderToo?: boolean }): Promise<PhotoBackupState>;
  switchOff(): Promise<PhotoBackupState>;
  choose(options: PhotoBackupChoices): Promise<PhotoBackupState>;
  listAlbums(): Promise<{ albums: { name: string; count: number }[] }>;
  backUpNow(): Promise<void>;
  /** 0 hours goes on again. */
  pause(options: { hours: number }): Promise<PhotoBackupState>;
}

/** False in a browser and in an app version from before the backup. */
export const photoBackupAvailable = () => Capacitor.getPlatform() === 'android' && Capacitor.isPluginAvailable('PhotoBackup');

const PhotoBackup = registerPlugin<PhotoBackupPluginInterface>('PhotoBackup');

export default PhotoBackup;
