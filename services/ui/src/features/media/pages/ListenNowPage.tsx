import { useMemo, type ReactNode } from 'react';
import { Link } from 'react-router-dom';
import { Library } from 'lucide-react';
import { useMediaHome, useBooksInProgress } from '../api/queries';
import type { MediaItem } from '../types';
import { formatTimeLeft, normalizePlayedAt } from '../format';
import { detailPath, itemKind, itemSubtitle, playRequestFor } from '../items';
import { ActiveOutputCard } from '../components/ActiveOutputCard';
import { MediaCard } from '../components/MediaCard';
import MusicShortcutButton from '../components/MusicShortcutButton';
import { OutputPicker } from '../components/OutputPicker';
import { PlayingInYourHome } from '../components/PlayingInYourHome';
import { SearchEntry } from '../components/SearchEntry';
import { Shelf, ShelfRow } from '../components/Shelf';
import { CardSkeletons, EmptyState, ErrorRetry, PartialNotice } from '../components/StateViews';
import { serviceProblem } from '../copy';
import { secondaryButton } from '../components/ui';
import { useMediaScreen } from './MediaScreen';

/** A shelf card: what it shows and what tapping it does. */
interface CardModel {
  key: string;
  item: MediaItem;
  progress?: number;
  label?: string | null;
}

/**
 * Listen Now (Section 4.2): what is playing here and around the house, then shelves
 * of books in progress, recent listening, playlists, favourites and radio,
 * all from one `/api/media/home` call. Each shelf has its own loading,
 * empty and error state; one service being down leaves the other's shelves
 * up with a notice.
 */
export default function ListenNowPage() {
  const { playback } = useMediaScreen();
  const home = useMediaHome();
  const books = useBooksInProgress();

  const recent = useMemo(() => home.data?.recent ?? [], [home.data]);
  // A shelf list that is missing from the payload is empty, not a crash: the
  // empty check below used to read `.length` off these three directly, and a
  // server that omitted them took the whole app to the error boundary.
  const playlists = home.data?.playlists ?? [];
  const favorites = home.data?.favorites ?? [];
  const radio = home.data?.radio ?? [];
  // Books in progress, with their artwork and length from the home payload.
  const continueCards = useMemo<CardModel[]>(() => {
    const byUri = new Map(recent.map((i) => [i.uri, i]));
    const cards: CardModel[] = [];
    const sorted = [...(books.data?.books ?? [])].sort(
      (a, b) => (normalizePlayedAt(b.last_played) ?? 0) - (normalizePlayedAt(a.last_played) ?? 0),
    );
    for (const book of sorted) {
      // The gateway reports progress as a percentage (older builds: a ratio).
      const raw = Number(book.progress ?? 0);
      const progress = raw > 1 ? raw / 100 : raw;
      if (book.is_complete || progress >= 1) continue;
      const uri = `abs://${book.id}`;
      const known = byUri.get(uri);
      const duration = known?.duration ?? null;
      cards.push({
        key: uri,
        item: known ?? { uri, name: book.title, media_type: 'audiobook', artist: book.author, artist_uri: '', album: '', album_uri: '', image: `/api/items/${book.id}/cover`, duration: null, version: '', favorite: null },
        progress,
        label: duration ? formatTimeLeft(progress * duration, duration) : `${Math.round(progress * 100)}% listened`,
      });
    }
    for (const item of home.data?.continue ?? []) {
      cards.push({ key: item.uri, item, label: null });
    }
    return cards;
  }, [books.data, home.data, recent]);

  const errors = home.data?.errors;
  const maProblem = serviceProblem('Music Assistant', errors?.ma);
  const absProblem = serviceProblem('Audiobookshelf', errors?.abs ?? books.data?.notice ?? (books.isError ? 'Audiobookshelf is unreachable' : null));
  const notConnected = /not connected/.test(maProblem ?? '') && (/not connected/.test(absProblem ?? '') || !absProblem);
  // Books come from their own call: until it answers, "nothing at all" is not known yet.
  const nothingAtAll = home.data && !books.isLoading && continueCards.length === 0 && !recent.length && !playlists.length
    && !favorites.length && !radio.length;

  const card = ({ key, item, progress, label }: CardModel) => {
    const req = playRequestFor(item);
    const busyKey = `play:${item.uri}`;
    return (
      <MediaCard
        key={key}
        title={item.name}
        subtitle={itemSubtitle(item)}
        image={item.image}
        kind={itemKind(item)}
        to={detailPath(item)}
        progress={progress}
        label={label}
        busy={playback.busy === busyKey}
        onPlay={req ? () => void playback.play(req, busyKey) : undefined}
        menuItem={item}
      />
    );
  };
  const items = (list: MediaItem[]) => list.map((item) => card({ key: item.uri, item }));

  const shelf = (title: string, cards: ReactNode[], opts: { seeAll?: string; empty?: ReactNode; loading?: boolean } = {}) => {
    // A shelf keeps its skeleton until everything it shows has answered, so a
    // late answer fills a space already held instead of pushing the page down.
    if (home.isLoading || (opts.loading && !cards.length)) return <Shelf title={title}><CardSkeletons label={`Loading ${title.toLowerCase()}`} /></Shelf>;
    if (!cards.length && !opts.empty) return null;
    return (
      <Shelf title={title} seeAll={cards.length ? opts.seeAll : undefined}>
        {cards.length ? <ShelfRow>{cards}</ShelfRow> : opts.empty}
      </Shelf>
    );
  };

  return (
    <>
      <header className="flex flex-wrap items-center justify-between gap-3">
        <h1 className="text-2xl font-bold text-[var(--site-text)] sm:text-3xl">Listen Now</h1>
        <div className="flex min-w-0 items-center gap-2">
          <SearchEntry />
          <OutputPicker />
        </div>
      </header>

      <ActiveOutputCard />
      <PlayingInYourHome />

      {home.isError ? (
        <ErrorRetry title="Couldn't load your music" detail="The media service did not answer." onRetry={() => void home.refetch()} />
      ) : notConnected ? (
        <EmptyState
          title="Connect your music"
          detail="Add your music server and audiobook library in settings to see your listening here."
          action={{ label: 'Open settings', to: '/identity' }}
        />
      ) : (
        <>
          {maProblem ? <PartialNotice>{maProblem}</PartialNotice> : null}
          {absProblem ? <PartialNotice>{absProblem}</PartialNotice> : null}
          {nothingAtAll && !maProblem && !absProblem ? (
            <EmptyState title="Nothing here yet" detail="Music and books you play show up here." />
          ) : null}
          {shelf('Continue listening', continueCards.map(card), { seeAll: '/media/library/audiobooks', loading: books.isLoading })}
          {shelf('Recently played', items(recent))}
          {shelf('Your playlists', items(playlists), {
            seeAll: '/media/library/playlists',
            empty: maProblem || nothingAtAll ? null : <EmptyState title="No playlists yet" detail="Playlists you make in your music library appear here." />,
          })}
          {shelf('Favorites', items(favorites), { seeAll: '/media/library/favorites' })}
          {shelf('Radio', items(radio), { seeAll: '/media/library/radio' })}
        </>
      )}

      <MusicShortcutButton />

      <Link to="/media/library" className={`${secondaryButton} w-full`}>
        <Library size={18} aria-hidden />
        Your library
      </Link>
    </>
  );
}
