export type File = {
  name: string;
  type: string;
  size: number;
  uri: string;
};

export function formatBytes(size: string | number | undefined): string {