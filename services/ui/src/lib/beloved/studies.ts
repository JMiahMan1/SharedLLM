/**
 * A couple's Calibre books and the daily study generated from one of them.
 *
 * Only the book's identity and the generated study cross the wire: the excerpt
 * and the Scripture are fetched live on the server, and the couple's answers
 * stay sealed in their private chat records.
 */

/** A book the household's Calibre library knows, as the study picker shows it. */
export interface CalibreBook {
  id: number;
  title: string;
  authors: string;
  tags: string[];
}

/** What the library search says: books, or why it cannot answer right now. */
export interface CalibreBooksResponse {
  available: boolean;
  books: CalibreBook[];
  reason?: string;
}

/** The non-secret half of a chosen book, enough to name it on either phone. */
export interface StudyBook {
  id: number;
  title: string;
  authors: string;
}

/** The couple's stored study choices, kept beside their Beloved preferences. */
export interface BelovedStudySources {
  enabled: boolean;
  books: StudyBook[];
  chapter_index: number;
  updated_at: number;
}

export interface BelovedStudySourcesUpdate {
  enabled?: boolean;
  books?: StudyBook[];
  chapter_index?: number;
}

/** One companion book that shared matching themes for today's study. */
export interface RelatedStudyBook {
  book_id: number;
  book_title: string;
  book_author: string;
  section_label: string;
}

/** One verified companion Scripture verse that informed today's study. */
export interface RelatedStudyScripture {
  ref: string;
  text: string;
}

/** One day's generated study, identical on both spouses' phones. */
export interface BelovedStudy {
  day: string;
  title: string;
  book_id: number;
  book_title: string;
  book_author: string;
  section_label: string;
  scripture_ref: string;
  reflection: string;
  discussion_questions: string[];
  prayer: string;
  related_books?: RelatedStudyBook[];
  related_scriptures?: RelatedStudyScripture[];
  generated_at: number;
}

export interface BelovedTodayStudy {
  study: BelovedStudy | null;
  enabled: boolean;
  books_count: number;
}

export interface BelovedStudyGenerateBody {
  day?: string;
  advance?: boolean;
  force?: boolean;
}

/** The generate answer when the study is queued until the household model is back. */
export interface BelovedStudyQueued {
  queued: true;
  day: string;
  message: string;
}
