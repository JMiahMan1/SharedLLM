/** Reading level vocabulary preset for children/teens, set by parents. */
export interface ReadingLevelOption {
  id: 'child' | 'teen' | 'adult';
  label: string;
  description: string;
}

export const READING_LEVEL_OPTIONS: ReadingLevelOption[] = [
  {
    id: 'child',
    label: 'Child',
    description: 'Simple words, short sentences',
  },
  {
    id: 'teen',
    label: 'Teen',
    description: 'Clear language, everyday vocabulary',
  },
  {
    id: 'adult',
    label: 'Adult',
    description: 'Full vocabulary and complexity',
  },
];