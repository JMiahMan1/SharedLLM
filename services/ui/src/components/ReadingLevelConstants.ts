/** Reading level vocabulary preset for children/teens, set by parents. */
export interface ReadingLevelOption {
  id: 'child' | 'teen' | 'adult';
  label: string;
  description: string;
  /** One line of Jarvis talk at this level, so a level shows how it sounds. */
  sample: string;
}

export const READING_LEVEL_OPTIONS: ReadingLevelOption[] = [
  {
    id: 'child',
    label: 'Child',
    description: 'Simple words, short sentences',
    sample: 'God kept Noah safe in the big boat!',
  },
  {
    id: 'teen',
    label: 'Teen',
    description: 'Clear language, everyday vocabulary',
    sample: 'God protected Noah and his family through the flood.',
  },
  {
    id: 'adult',
    label: 'Adult',
    description: 'Full vocabulary and complexity',
    sample: "God's providence preserved Noah's household through the deluge.",
  },
];